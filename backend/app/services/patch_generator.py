"""Patch + regression-test generation and corrective branches (Phase 11 self-healing).

Patches are generated only from a confirmed PR fact, never free-form:
  * ``caller_contract_gap``: add the missing field to the caller's request literal for that route. The value comes from
    the caller's own input if it carries the field (``getattr(req, "currency", None)``) and otherwise from a
    configurable default whose fallback is the provider's first allowed value (e.g. ``SUPPORTED_CURRENCIES[0]``).
  * ``secret_mismatch``: make ``jwt.verify`` read the same environment variable as ``jwt.sign``.

Corrective branches are created only in a local clone under ``LOCAL_GIT_ROOTS`` with ``git worktree``. Nothing is
pushed; opening the PR on GitHub/GitLab stays a human action.
"""
from __future__ import annotations

import difflib
import re
import subprocess
import sys
from pathlib import Path

from app.core.config import settings


class PatchNotPossible(ValueError):
    pass


def _allowed_values(provider_source: str, field: str) -> list[str]:
    stem = field.upper()[:max(4, len(field) - 2)]  # CURRENCY → CURREN… matches SUPPORTED_CURRENCIES
    for m in re.finditer(r"([A-Z_]*" + re.escape(stem) + r"[A-Z_]*)\s*=\s*[\[({]([^\])}]+)[\])}]", provider_source):
        values = re.findall(r"[\"']([^\"']+)[\"']", m.group(2))
        if values:
            return values
    return []


def _enclosing_function(lines: list[str], index: int, python: bool) -> tuple[str | None, str | None, int]:
    pattern = re.compile(r"^\s*(?:async\s+)?def\s+(\w+)\s*\(\s*(\w+)") if python else \
        re.compile(r"(?:async\s+)?function\s+(\w+)\s*\(\s*(\w+)|(\w+)\s*=\s*(?:async\s*)?\(\s*(\w+)")
    for i in range(index, -1, -1):
        m = pattern.search(lines[i])
        if m:
            groups = [g for g in m.groups() if g]
            return groups[0], groups[1] if len(groups) > 1 else None, i
    return None, None, 0


def _literal_span(text: str, start: int) -> tuple[int, int]:
    open_idx = text.find("{", start)
    if open_idx < 0:
        raise PatchNotPossible("No request body literal found next to the route.")
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return open_idx, i
    raise PatchNotPossible("Unbalanced request body literal.")


def contract_gap_patch(caller_path: str, caller_source: str, route: str, field: str, provider_source: str = "") -> dict:
    python = caller_path.endswith(".py")
    if not (python or caller_path.endswith((".js", ".ts", ".mjs", ".cjs"))):
        raise PatchNotPossible(f"Automatic contract patches support Python and JavaScript/TypeScript callers, not {caller_path}.")
    idx = caller_source.find(route)
    if idx < 0:
        raise PatchNotPossible(f"{route} not found in {caller_path}.")
    open_idx, close_idx = _literal_span(caller_source, idx)
    body = caller_source[open_idx:close_idx + 1]
    if re.search(r"[\"']?" + re.escape(field) + r"[\"']?\s*:", body):
        raise PatchNotPossible(f"{caller_path} already sends `{field}` to {route}.")
    lines = caller_source.splitlines(keepends=True)
    line_no = caller_source.count("\n", 0, idx)
    func, param, _ = _enclosing_function(lines, line_no, python)
    allowed = _allowed_values(provider_source, field)
    default_name = f"DEFAULT_{field.upper()}"
    default_value = allowed[0] if allowed else None
    if python:
        expr = (f'getattr({param}, "{field}", None) or {default_name}' if param else default_name)
        insertion = f', "{field}": {expr}'
    else:
        expr = (f'({param} && {param}.{field}) || {default_name}' if param else default_name)
        quoted = bool(re.search(r"[\"']\w+[\"']\s*:", body))
        insertion = f', {chr(34) + field + chr(34) if quoted else field}: {expr}'
    new_source = caller_source[:close_idx] + insertion + caller_source[close_idx:]
    # define the default once, after the imports
    if default_name not in caller_source:
        if default_value is None:
            raise PatchNotPossible(f"No allowed values for `{field}` found in the provider; set {default_name} manually.")
        new_lines = new_source.splitlines(keepends=True)
        last_import = max((i for i, l in enumerate(new_lines) if re.match(r"^(import |from \S+ import |const .*require\()", l)), default=-1)
        if python:
            decl = f'{default_name} = os.getenv("{default_name}", "{default_value}")  # added by ChangeRadar: provider requires `{field}`\n'
            if not re.search(r"^import os\b|^import .*\bos\b", new_source, re.M):
                decl = "import os\n" + decl
        else:
            decl = f'const {default_name} = process.env.{default_name} || "{default_value}"; // added by ChangeRadar: provider requires `{field}`\n'
        new_lines.insert(last_import + 1, decl)
        new_source = "".join(new_lines)
    diff = "".join(difflib.unified_diff(caller_source.splitlines(keepends=True), new_source.splitlines(keepends=True),
                                        fromfile=f"a/{caller_path}", tofile=f"b/{caller_path}"))
    test = _python_contract_test(caller_path, func, param, route, field, new_source) if python else None
    return {"file": caller_path, "new_source": new_source, "diff": diff, "function": func,
            "test_path": f"tests/changeradar/test_{Path(caller_path).parent.name}_{field}_contract.py" if test else None,
            "test_code": test, "default": {default_name: default_value}, "allowed_values": allowed}


def _python_contract_test(path: str, func: str | None, param: str | None, route: str, field: str, source: str) -> str | None:
    if not func:
        return None
    m = re.search(r"def\s+" + re.escape(func) + r"\s*\(.*?\):\n(.*?)(?=\n(?:def |class |@)|\Z)", source, re.S)
    attrs = sorted(set(re.findall(r"\b" + re.escape(param) + r"\.(\w+)", m.group(1)))) if (m and param) else []
    attrs = [a for a in attrs if a != field]
    sample = ", ".join(f'{a}={1 if re.search("qty|quantity|amount|count|price|total", a) else repr("test-" + a)}' for a in attrs)
    helper = re.search(r"(\w+)\([^()]*" + re.escape(route), source)
    helper_name = helper.group(1) if helper else "call"
    return f'''"""Regression test generated by ChangeRadar: {path} must send `{field}` to {route}."""
import importlib.util
import pathlib
import sys
import types

ROOT = pathlib.Path(__file__).resolve().parents[2]
TARGET = ROOT / "{path}"


class _Anything(dict):
    def __missing__(self, key):
        return 1

    def get(self, key, default=None):
        return dict.get(self, key, 1)


def _load():
    for parent in (ROOT, TARGET.parent, TARGET.parent.parent):
        sys.path.insert(0, str(parent))
    spec = importlib.util.spec_from_file_location("changeradar_target", TARGET)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_{field}_is_sent_to_{re.sub(r"[^a-z0-9]+", "_", route.lower()).strip("_")}():
    module = _load()
    sent = []

    def fake_call(*args, **kwargs):
        sent.append(args)
        return 200, _Anything()

    module.{helper_name} = fake_call
    module.{func}(types.SimpleNamespace({sample}))
    bodies = [a[-1] for a in sent if "{route}" in a]
    assert bodies, "no request to {route} was made"
    assert all(b.get("{field}") for b in bodies), bodies
'''


# --------------------------------------------------------------------------- corrective branch
def _git(repo: Path, *args: str, check: bool = True, stdin: str | None = None) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
                            input=stdin)
    if check and result.returncode != 0:
        raise RuntimeError(f"git {' '.join(args[:2])} failed: {result.stderr.strip()[:300]}")
    return result.stdout.strip()


def create_corrective_branch(repository: str, base_ref: str, branch: str, files: dict[str, str], message: str, run_tests: list[str]) -> dict:
    """Create ``branch`` from ``base_ref`` in a local clone, write ``files``, commit, run the tests. Never pushes."""
    from app.integrations.adapters.local_git import LocalGitAdapter
    adapter = LocalGitAdapter(roots=settings.local_git_roots)
    repo = adapter._repo_path(repository)
    if not re.fullmatch(r"[\w./-]{3,200}", branch) or ".." in branch:
        raise ValueError("Invalid branch name.")
    worktrees = repo / ".git" / "changeradar-worktrees"
    worktrees.mkdir(parents=True, exist_ok=True)
    tree = worktrees / branch.replace("/", "_")
    if tree.exists():
        _git(repo, "worktree", "remove", "--force", str(tree), check=False)
    _git(repo, "branch", "-D", branch, check=False)
    _git(repo, "worktree", "add", "-b", branch, str(tree), base_ref)
    for rel, content in files.items():
        target = (tree / rel).resolve()
        if tree.resolve() not in target.parents:
            raise ValueError("Patch path escapes the repository.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        _git(tree, "add", rel)
    # message via stdin as UTF-8: command-line arguments are encoded with the OS locale and fail on non-ASCII text
    _git(tree, "-c", "user.name=ChangeRadar", "-c", "user.email=changeradar@localhost", "-c", "i18n.commitEncoding=utf-8", "commit", "-F", "-", stdin=message)
    sha = _git(tree, "rev-parse", "HEAD")
    tests = []
    for test in run_tests:
        proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", test], cwd=str(tree), capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=settings.self_healing_test_timeout_seconds)
        tests.append({"test": test, "passed": proc.returncode == 0, "output": (proc.stdout + proc.stderr)[-2000:]})
    return {"repository": repository, "branch": branch, "base_ref": base_ref, "commit": sha, "worktree": str(tree),
            "tests": tests, "pushed": False,
            "next_step": f"Review the branch, then push it and open a pull request: git push origin {branch}"}
