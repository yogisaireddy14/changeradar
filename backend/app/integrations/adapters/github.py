import base64
import io
import tarfile
import threading
import time
from urllib.parse import quote
import httpx

from app.core.config import settings
from app.integrations.adapters.base import SourceControlAdapter
from app.integrations.schemas import (
    ChangedFile,
    PullRequestListItem,
    PullRequestSnapshot,
    RepositorySnapshot,
)


class GitHubAdapter(SourceControlAdapter):
    provider = "github"

    def __init__(
        self,
        token: str,
        base_url: str = "https://api.github.com",
    ):
        if not token:
            raise ValueError("GITHUB_TOKEN is not configured.")

        self.token = token
        self.base_url = (base_url or "https://api.github.com").rstrip("/")

        if not self.base_url.startswith(("https://", "http://")):
            raise ValueError(
                f"Invalid GitHub API base URL: {self.base_url!r}. "
                "Expected an http:// or https:// URL."
            )

    def _client(self) -> httpx.Client:
        # A CA bundle path takes precedence; otherwise use the TLS boolean.
        verify = (
            settings.source_control_ca_bundle
            if settings.source_control_ca_bundle
            else settings.source_control_verify_tls
        )

        return httpx.Client(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=httpx.Timeout(30.0, connect=15.0),
            verify=(
                settings.source_control_ca_bundle
                if settings.source_control_ca_bundle
                else settings.source_control_verify_tls
            ),
            trust_env=True,
            follow_redirects=True,
        )

    @staticmethod
    def _get(
        client: httpx.Client,
        endpoint: str,
        *,
        params: dict | None = None,
        headers: dict | None = None,
    ) -> httpx.Response:
        try:
            response = client.get(
                endpoint,
                params=params,
                headers=headers,
            )
            response.raise_for_status()
            return response
        except httpx.HTTPStatusError as exc:
            from app.core.errors import upstream_message
            raise upstream_message(exc, "GitHub") from exc
        except httpx.ConnectError as exc:
            request_url = (
                str(exc.request.url)
                if exc.request is not None
                else endpoint
            )
            raise httpx.ConnectError(
                f"Could not connect to GitHub API URL {request_url}. "
                f"Underlying connection error: {exc!r}",
                request=exc.request,
            ) from exc
        except httpx.TimeoutException as exc:
            request_url = (
                str(exc.request.url)
                if exc.request is not None
                else endpoint
            )
            raise httpx.TimeoutException(
                f"Timed out connecting to GitHub API URL {request_url}: {exc!r}",
                request=exc.request,
            ) from exc

    def test_connection(self) -> dict:
        with self._client() as client:
            response = self._get(client, "/user")
            user = response.json()

        return {
            "ok": True,
            "account": user.get("login"),
            "provider": self.provider,
        }

    def list_repositories(
        self,
        limit: int = 50,
    ) -> list[RepositorySnapshot]:
        with self._client() as client:
            response = self._get(
                client,
                "/user/repos",
                params={
                    "per_page": min(max(limit, 1), 100),
                    "sort": "updated",
                },
            )
            rows = response.json()

        return [
            RepositorySnapshot(
                provider=self.provider,
                external_id=str(row["id"]),
                name=row["name"],
                full_name=row["full_name"],
                url=row["html_url"],
                default_branch=row.get("default_branch"),
                primary_language=row.get("language"),
                private=row.get("private", False),
            )
            for row in rows
        ]

    def list_pull_requests(
        self,
        repository: str,
        state: str = "open",
        limit: int = 50,
    ) -> list[PullRequestListItem]:
        provider_state = {
            "open": "open",
            "closed": "closed",
            "all": "all",
        }.get(state.lower())

        if not provider_state:
            raise ValueError(
                "GitHub state must be open, closed, or all."
            )

        with self._client() as client:
            response = self._get(
                client,
                f"/repos/{repository}/pulls",
                params={
                    "state": provider_state,
                    "per_page": min(max(limit, 1), 100),
                    "sort": "updated",
                    "direction": "desc",
                },
            )
            rows = response.json()

        return [
            PullRequestListItem(
                provider=self.provider,
                number=row["number"],
                title=row["title"],
                state=row["state"],
                author=(row.get("user") or {}).get("login", "unknown"),
                source_branch=(row.get("head") or {}).get("ref", ""),
                target_branch=(row.get("base") or {}).get("ref", ""),
                url=row["html_url"],
                repository=repository,
                draft=bool(row.get("draft", False)),
                updated_at=row.get("updated_at"),
            )
            for row in rows
        ]

    def get_pull_request(
        self,
        repository: str,
        number: int,
        include_diff: bool = True,
    ) -> PullRequestSnapshot:
        with self._client() as client:
            response = self._get(
                client,
                f"/repos/{repository}/pulls/{number}",
            )
            pr = response.json()
            files: list[ChangedFile] = []

            if include_diff:
                page = 1
                while True:
                    file_response = self._get(
                        client,
                        f"/repos/{repository}/pulls/{number}/files",
                        params={"per_page": 100, "page": page},
                    )
                    rows = file_response.json()

                    files.extend(
                        ChangedFile(
                            filename=item["filename"],
                            status=item.get("status", "modified"),
                            additions=item.get("additions", 0),
                            deletions=item.get("deletions", 0),
                            changes=item.get("changes", 0),
                            patch=item.get("patch"),
                            previous_filename=item.get("previous_filename"),
                        )
                        for item in rows
                    )

                    if len(rows) < 100:
                        break
                    page += 1
            base_sha = ""
            try:  # GitHub diffs against the merge base; read "before" file versions there too
                base_ref, head_sha = (pr.get("base") or {}).get("sha"), (pr.get("head") or {}).get("sha")
                if base_ref and head_sha:
                    base_sha = self._get(client, f"/repos/{repository}/compare/{base_ref}...{head_sha}").json().get("merge_base_commit", {}).get("sha", "")
            except Exception:
                base_sha = (pr.get("base") or {}).get("sha", "")

        return PullRequestSnapshot(
            provider=self.provider,
            external_id=str(pr["id"]),
            number=pr["number"],
            title=pr["title"],
            description=pr.get("body") or "",
            state=pr["state"],
            author=(pr.get("user") or {}).get("login", "unknown"),
            source_branch=(pr.get("head") or {}).get("ref", ""),
            target_branch=(pr.get("base") or {}).get("ref", ""),
            base_sha=base_sha,
            url=pr["html_url"],
            repository=repository,
            created_at=pr.get("created_at"),
            updated_at=pr.get("updated_at"),
            changed_files=files,
            additions=pr.get("additions", 0),
            deletions=pr.get("deletions", 0),
            changed_file_count=pr.get("changed_files", len(files)),
        )


    def list_repository_files(self, repository: str, ref: str, limit: int = 5000) -> list[str]:
        with self._client() as client:
            response = self._get(
                client, f"/repos/{repository}/git/trees/{quote(ref, safe='')}",
                params={"recursive": "1"},
            )
            tree = response.json().get("tree", [])
        return [row["path"] for row in tree if row.get("type") == "blob"][:max(1, min(limit, 10000))]

    def prefetch(self, repository: str, ref: str) -> bool:
        """Download the whole ref once (one API call) so the many file reads of an analysis need no further calls."""
        return _snapshot(self, repository, ref) is not None

    def get_file_content(self, repository: str, path: str, ref: str, max_bytes: int = 20000) -> str:
        snap = _SNAPSHOTS.get((self.base_url, repository, ref))
        if snap and time.time() - snap[0] < SNAPSHOT_TTL:
            if path not in snap[1]:
                raise FileNotFoundError(f"{path} not in {repository}@{ref}")
            return snap[1][path][:max_bytes].decode("utf-8", errors="replace")
        with self._client() as client:
            response = self._get(
                client, f"/repos/{repository}/contents/{quote(path, safe='/')}",
                params={"ref": ref},
            )
            payload = response.json()
        if payload.get("encoding") != "base64":
            raise ValueError(f"Unsupported GitHub content encoding for {path}")
        raw = base64.b64decode(payload.get("content", ""))
        return raw[:max_bytes].decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------- whole-ref snapshots
# Reading files one by one costs one GitHub API call each (5,000/hour limit), and an analysis with the usage scan and
# AI review reads hundreds. One tarball download serves them all; it is kept for a few minutes per (repo, ref).
SNAPSHOT_TTL = 600
SNAPSHOT_MAX_BYTES = 120 * 1024 * 1024
SNAPSHOT_FILE_MAX = 400 * 1024
_SNAPSHOTS: dict[tuple, tuple[float, dict[str, bytes]]] = {}
_SNAPSHOT_LOCK = threading.Lock()


def _snapshot(adapter, repository: str, ref: str):
    key = (adapter.base_url, repository, ref)
    with _SNAPSHOT_LOCK:
        hit = _SNAPSHOTS.get(key)
        if hit and time.time() - hit[0] < SNAPSHOT_TTL:
            return hit[1]
        try:
            with adapter._client() as client:
                response = client.get(f"/repos/{repository}/tarball/{quote(ref, safe='/')}", timeout=120)
                response.raise_for_status()
                data = response.content
        except Exception:
            return None  # fall back to single-file reads
        if len(data) > SNAPSHOT_MAX_BYTES:
            return None
        files: dict[str, bytes] = {}
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
                for member in tar.getmembers():
                    if not member.isfile() or member.size > SNAPSHOT_FILE_MAX:
                        continue
                    name = member.name.split("/", 1)[1] if "/" in member.name else member.name
                    fh = tar.extractfile(member)
                    if fh is not None and name:
                        files[name] = fh.read()
        except (tarfile.TarError, OSError):
            return None
        for old in [k for k, v in _SNAPSHOTS.items() if time.time() - v[0] >= SNAPSHOT_TTL] + list(_SNAPSHOTS)[:-3]:
            _SNAPSHOTS.pop(old, None)
        _SNAPSHOTS[key] = (time.time(), files)
        return files
