"""Cross-service usage scan: catches breakage that no contract rule knows about.

ChangeRadar's contract rules understand API routes and fields, event schemas and migrations. A PR can also break another
service by renaming or removing something that service reads directly: a key in a shared settings file, an environment
variable, a function in a shared library, a table it queries. Those changes have no declared contract, so the rules
would call them safe.

This scan is the safety net. It takes the distinctive names a PR removes (present in removed lines, absent from added
lines), searches the other services' files on the PR head branch for them, and reports every service that still uses
one. Names a file defines itself (its own constant or setting) are not counted as usage.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath

_KEY = re.compile(r"^\s*[\"']?([A-Za-z_][\w.\-]*)[\"']?\s*[:=]")
_DEF = re.compile(r"\b(?:def|function|class|interface|func|const|let|var|public|private|static)\s+(?:[\w<>\[\],]+\s+)*([A-Za-z_]\w*)\s*[(=:{<]")
_ENV = re.compile(r"\b([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+)\b")
_SQL = re.compile(r"(?i)\b(?:drop|rename)\s+(?:table|column|view|function|procedure)\s+(?:if\s+exists\s+)?[`\"]?([A-Za-z_][\w.]*)")
_STOP = {"service", "status", "version", "health", "payload", "result", "accepted", "entity", "server", "string", "number",
         "object", "return", "public", "private", "static", "import", "export", "default", "description", "properties", "required"}
TEXT_SUFFIXES = {".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".go", ".cs", ".rb", ".php", ".scala", ".properties", ".yml",
                 ".yaml", ".json", ".toml", ".ini", ".env", ".example", ".xml", ".sql", ".conf", ".cfg", ".sh", ".tf", ".gradle"}
NOT_USAGE = (".md", ".rst", ".txt", ".adoc")


def _distinctive(name: str) -> bool:
    if len(name) < 6 or name.lower() in _STOP or name.isdigit():
        return False
    return bool(re.search(r"[._\-]", name) or re.search(r"[a-z][A-Z]", name) or name.isupper() or len(name) >= 10)


def _names(line: str) -> set[str]:
    found = set()
    for rx in (_KEY, _DEF, _SQL):
        found.update(m.group(1) for m in rx.finditer(line))
    found.update(_ENV.findall(line))
    return {n.strip(".") for n in found if _distinctive(n.strip("."))}


def removed_names(patch: str | None) -> set[str]:
    """Distinctive names that the diff removes and does not add back anywhere in the same file."""
    removed, added = set(), ""
    for line in (patch or "").splitlines():
        if line.startswith("-") and not line.startswith("---"):
            removed |= _names(line[1:])
        elif line.startswith("+") and not line.startswith("+++"):
            added += line[1:] + "\n"
    return {n for n in removed if not re.search(rf"(?<![\w.]){re.escape(n)}(?![\w])", added)}


def _defines(source: str, name: str) -> bool:
    n = re.escape(name)
    return bool(re.search(rf"(?m)^\s*[\"']?{n}[\"']?\s*[:=]|\b(?:def|function|class|func|const|let|var)\s+{n}\b|\b{n}\s*=\s*", source))


def scan(adapter, repository: str, branch: str, changed_files: list[dict], owner_of, changed_services: set[str],
         max_files: int = 400) -> tuple[list[dict], list[str]]:
    """changed_files: dicts with path and patch. owner_of(path) -> service name or None. Returns (facts, limitations)."""
    wanted: dict[str, str] = {}
    for item in changed_files:
        for name in removed_names(item.get("patch")):
            wanted.setdefault(name, item["path"])
    if not wanted:
        return [], []
    if hasattr(adapter, "prefetch"):  # one download instead of one API call per file (GitHub)
        try:
            adapter.prefetch(repository, branch)
        except Exception:
            pass
    try:
        paths = adapter.list_repository_files(repository, branch, limit=20000)
    except Exception as exc:
        return [], [f"Cross-service usage scan unavailable ({type(exc).__name__}); renamed or removed names were not searched in other services."]
    changed_paths = {i["path"] for i in changed_files}
    candidates = []
    for p in paths:
        suffix = PurePosixPath(p).suffix.lower() or PurePosixPath(p).name.lower()
        if p in changed_paths or p.endswith(NOT_USAGE) or p.startswith("docs/") or not (suffix in TEXT_SUFFIXES or p.endswith(".env.example")):
            continue
        svc = owner_of(p)
        if svc:
            candidates.append((p, svc))
    limitations = []
    if len(candidates) > max_files:
        limitations.append(f"Cross-service usage scan limited to {max_files} of {len(candidates)} files.")
        candidates = candidates[:max_files]
    hits: dict[str, dict[str, list[dict]]] = {}
    from app.services.source_fetch import fetch_sources
    sources, _ = fetch_sources(adapter, repository, [(path, branch) for path, _ in candidates], 200_000)
    for path, svc in candidates:
        source = sources.get((path, branch), "")
        if not source:
            continue
        for name in wanted:
            if name not in source or _defines(source, name):
                continue
            for no, line in enumerate(source.splitlines(), 1):
                if re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", line):
                    hits.setdefault(name, {}).setdefault(svc, []).append({"file": path, "line": no, "text": line.strip()[:160]})
                    break
    facts = []
    for name, users in hits.items():
        services = sorted(users)
        where = "; ".join(f"{s} ({users[s][0]['file']}:{users[s][0]['line']})" for s in services[:5])
        facts.append({"kind": "reference_removed", "file": wanted[name], "symbol": name, "line": None,
                      "detail": f"`{name}` is removed or renamed in {wanted[name]} but is still used by {where}",
                      "data": {"name": name, "users": services, "usages": {s: users[s][:3] for s in services}}})
    return facts, limitations


DOC_HINT = re.compile(r"(?i)(^|/)(docs?|documentation)/|\.(md|rst|txt|adoc)$|(^|/)(tests?|__tests__|spec)/|(_test|\.test|\.spec|Tests?)\.\w+$")


def unverified_files(facts: list[dict], files, components) -> list[dict]:
    """Changed files ChangeRadar could not interpret and so cannot call safe.

    A file is unverified when its only fact is a plain non-source edit and either it sits outside every service (shared
    files: anyone might read them) or the edit removes something that the usage scan could not trace."""
    from app.services.ownership import owner

    by_file: dict[str, set[str]] = {}
    for f in facts:
        by_file.setdefault(f.get("file"), set()).add(f["kind"])
    out = []
    for path in sorted(p for p in files if p):
        kinds = by_file.get(path, set())
        if DOC_HINT.search(path) or (kinds and kinds != {"non_source_change"}):
            continue
        hit = owner(path, components) if components else None
        shared = hit is None or hit.component_type != "service"
        removed = next((f.get("data", {}).get("removed", 0) for f in facts if f.get("file") == path and f["kind"] == "non_source_change"), 0)
        if shared:
            out.append({"file": path, "reason": "shared file outside any service: ChangeRadar cannot tell which services read it"})
        elif removed and kinds == {"non_source_change"} and path.rsplit(".", 1)[-1] not in ("example",):
            out.append({"file": path, "reason": f"{removed} line(s) removed or changed in a file ChangeRadar does not interpret"})
    return out
