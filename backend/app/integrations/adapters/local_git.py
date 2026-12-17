"""Read-only local Git source-control adapter.

Repositories are directories under configured LOCAL_GIT_ROOTS (or below an explicit
base_url root). A "pull request" is any of:
  * refs/pull/<N>/head            (GitHub PR refs fetched with
                                   git fetch origin '+refs/pull/*/head:refs/remotes/pr/*')
  * refs/remotes/pr/<N>           (same, mapped locally)
  * a local branch named pr/<N> or pr/<N>-<slug>
The target branch is the repository's default branch (origin/HEAD, main or master).
The adapter only runs read-only git plumbing commands; it never fetches, pushes or writes.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from app.core.config import settings
from app.integrations.adapters.base import SourceControlAdapter
from app.integrations.schemas import ChangedFile, PullRequestListItem, PullRequestSnapshot, RepositorySnapshot

_STATUS = {"A": "added", "M": "modified", "D": "removed", "R": "renamed", "C": "copied", "T": "modified"}


class LocalGitAdapter(SourceControlAdapter):
    provider = "local_git"

    def __init__(self, roots: str | None = None):
        if not shutil.which("git"):
            raise ValueError("The local_git provider requires the git executable on PATH.")
        raw = roots if roots is not None else settings.local_git_roots
        self.roots = [Path(r).expanduser().resolve() for r in (raw or "").split(",") if r.strip()]
        if not self.roots:
            raise ValueError("LOCAL_GIT_ROOTS is not configured (comma-separated directories containing repositories).")

    # ------------------------------------------------------------------ helpers
    def _repo_path(self, repository: str) -> Path:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*", repository or "") or ".." in repository.split("/"):
            raise ValueError("Repository must be a relative path such as owner/name.")
        for root in self.roots:
            candidate = (root / repository).resolve()
            if root in candidate.parents or candidate == root:
                if (candidate / ".git").exists():
                    return candidate
        raise ValueError(f"Repository '{repository}' was not found under LOCAL_GIT_ROOTS.")

    @staticmethod
    def _git(repo: Path, *args: str, check: bool = True) -> str:
        proc = subprocess.run(["git", "-C", str(repo), "-c", "core.quotepath=off", *args],
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if check and proc.returncode != 0:
            raise ValueError(proc.stderr.strip() or f"git {' '.join(args)} failed")
        return proc.stdout

    def _default_branch(self, repo: Path) -> str:
        head = self._git(repo, "symbolic-ref", "--quiet", "--short", "refs/remotes/origin/HEAD", check=False).strip()
        if head:
            return head.split("/", 1)[-1] if head.startswith("origin/") else head
        for name in ("main", "master"):
            if self._git(repo, "rev-parse", "--verify", "--quiet", name, check=False).strip():
                return name
        return self._git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip()

    def _base_ref(self, repo: Path, branch: str) -> str:
        for ref in (branch, f"origin/{branch}"):
            if self._git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).strip():
                return ref
        raise ValueError(f"Target branch '{branch}' not found.")

    def _pr_refs(self, repo: Path) -> dict[int, str]:
        refs = {}
        out = self._git(repo, "for-each-ref", "--format=%(refname)", "refs/pull", "refs/remotes/pr", "refs/heads/pr")
        for ref in out.splitlines():
            m = re.match(r"refs/pull/(\d+)/head$", ref) or re.match(r"refs/remotes/pr/(\d+)$", ref) or re.match(r"refs/heads/pr/(\d+)(?:-[\w.-]+)?$", ref)
            if m:
                refs.setdefault(int(m.group(1)), ref)
        return refs

    def _url(self, repo: Path, number: int | None = None) -> str:
        origin = self._git(repo, "remote", "get-url", "origin", check=False).strip()
        if origin.startswith("https://github.com/") and number:
            return origin.removesuffix(".git") + f"/pull/{number}"
        return origin or repo.as_uri()

    # ------------------------------------------------------------------ contract
    def test_connection(self) -> dict:
        repos = self.list_repositories(limit=200)
        return {"ok": True, "provider": self.provider, "roots": [str(r) for r in self.roots], "repositories": len(repos)}

    def list_repositories(self, limit: int = 50) -> list[RepositorySnapshot]:
        found = []
        for root in self.roots:
            for git_dir in sorted(root.glob("**/.git"))[: limit * 4]:
                repo = git_dir.parent
                if len(repo.relative_to(root).parts) > 3:
                    continue
                name = repo.relative_to(root).as_posix()
                found.append(RepositorySnapshot(provider=self.provider, external_id=name, name=repo.name, full_name=name,
                                                url=self._url(repo), default_branch=self._default_branch(repo)))
                if len(found) >= limit:
                    return found
        return found

    def list_pull_requests(self, repository: str, state: str = "open", limit: int = 50) -> list[PullRequestListItem]:
        repo = self._repo_path(repository)
        target = self._default_branch(repo)
        out = []
        for number, ref in sorted(self._pr_refs(repo).items())[:limit]:
            subject, author, date = (self._git(repo, "log", "-1", "--format=%s%x1f%an%x1f%cI", ref).strip().split("\x1f") + ["", "", ""])[:3]
            out.append(PullRequestListItem(provider=self.provider, number=number, title=subject, state="open", author=author,
                                           source_branch=ref, target_branch=target, url=self._url(repo, number),
                                           repository=repository, updated_at=date))
        return out

    def get_pull_request(self, repository: str, number: int, include_diff: bool = True) -> PullRequestSnapshot:
        repo = self._repo_path(repository)
        refs = self._pr_refs(repo)
        if number not in refs:
            raise ValueError(f"PR #{number} not found as refs/pull/{number}/head, refs/remotes/pr/{number} or branch pr/{number}.")
        head = refs[number]
        target = self._default_branch(repo)
        base = self._git(repo, "merge-base", self._base_ref(repo, target), head).strip()
        log = self._git(repo, "log", "--format=%s%x1f%b%x1f%an%x1f%cI%x1e", f"{base}..{head}")
        commits = [c.strip("\n").split("\x1f") for c in log.split("\x1e") if c.strip()]
        title = commits[-1][0] if commits else f"PR {number}"
        description = "\n".join(f"- {c[0]}" + (f"\n  {c[1].strip()}" if len(c) > 1 and c[1].strip() else "") for c in reversed(commits))
        author = commits[0][2] if commits and len(commits[0]) > 2 else "unknown"
        created = commits[-1][3] if commits and len(commits[-1]) > 3 else None
        updated = commits[0][3] if commits and len(commits[0]) > 3 else None
        files: list[ChangedFile] = []
        name_status = self._git(repo, "diff", "--name-status", "-M", base, head)
        numstat = {}
        for line in self._git(repo, "diff", "--numstat", "-M", base, head).splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                path = parts[2].split(" => ")[-1].rstrip("}")
                numstat[path] = (int(parts[0]) if parts[0].isdigit() else 0, int(parts[1]) if parts[1].isdigit() else 0)
        for line in name_status.splitlines():
            parts = line.split("\t")
            code = parts[0][0]
            path = parts[-1]
            prev = parts[1] if code in "RC" and len(parts) == 3 else None
            add, dele = numstat.get(path, (0, 0))
            patch = None
            if include_diff:
                patch = self._git(repo, "diff", "-M", "--unified=3", base, head, "--", *(p for p in (prev, path) if p))
                patch = re.sub(r"(?s)^diff --git.*?(?=^@@)", "", patch, count=1, flags=re.M) or patch
            files.append(ChangedFile(filename=path, status=_STATUS.get(code, "modified"), additions=add, deletions=dele,
                                     changes=add + dele, patch=patch, previous_filename=prev))
        return PullRequestSnapshot(
            provider=self.provider, external_id=f"{repository}#{number}", number=number, title=title, description=description,
            state="open", author=author, source_branch=head, target_branch=target, base_sha=base, url=self._url(repo, number),
            repository=repository, created_at=created, updated_at=updated, changed_files=files,
            additions=sum(f.additions for f in files), deletions=sum(f.deletions for f in files), changed_file_count=len(files),
        )

    def list_repository_files(self, repository: str, ref: str, limit: int = 5000) -> list[str]:
        repo = self._repo_path(repository)
        if not ref.startswith("refs/") and not self._git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).strip():
            ref = self._base_ref(repo, ref)
        return self._git(repo, "ls-tree", "-r", "--name-only", ref).splitlines()[:limit]

    def get_file_content(self, repository: str, path: str, ref: str, max_bytes: int = 20000) -> str:
        repo = self._repo_path(repository)
        if ".." in path.split("/"):
            raise ValueError("Invalid path.")
        if not ref.startswith("refs/") and not self._git(repo, "rev-parse", "--verify", "--quiet", ref, check=False).strip():
            ref = self._base_ref(repo, ref)
        proc = subprocess.run(["git", "-C", str(repo), "show", f"{ref}:{path}"], capture_output=True, timeout=60)
        if proc.returncode != 0:
            raise FileNotFoundError(f"{path} not found at {ref}")
        return proc.stdout[:max_bytes].decode("utf-8", errors="replace")
