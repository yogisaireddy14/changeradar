"""Impact oracle: expected impact of ANY pull request, derived from repository ground truth.

The golden dataset cannot hold labels for PRs that do not exist yet. The oracle produces the expected labels for any PR
from ground truth that lives in the repository, independently of ChangeRadar's own analysis:

* service ownership and dependencies: ``services/*/service.json`` ("dependencies") — who calls whom;
* integration events: ``contracts/events/catalog.json`` — producer and consumers;
* the diff itself — what kind of change each file is.

Rules (documented so a reviewer can disagree with a label):

=====================================  ===========================================  ========  =========
change                                  impacted (must be checked/updated)           breaking  blocked*
=====================================  ===========================================  ========  =========
API response field removed/renamed      direct callers of the owner                  yes       yes
API route path changed/removed          direct callers                               yes       yes
new required request field / header     direct callers                               yes       yes
API response field added                none                                         no        no
event field removed/renamed/required    event consumers (catalog)                    yes       yes
event optional field added              none                                         no        no
migration: rename/drop/type/NOT NULL    owner only (ADR-001), needs expand/contract  yes       yes
migration: add index/column (nullable)  owner only                                   no        no
config, docs, tests, internal refactor  none                                         no        no
=====================================  ===========================================  ========  =========
\\* blocked unless every impacted service is also updated in the same PR.

Risk band: High = breaking with ≥3 impacted services or a breaking event change; Medium = any other breaking change or a
migration; Low = everything else.
"""
from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

from app.services.ownership import parse_catalog

DOC = re.compile(r"(\.md|\.rst|\.txt|readme[^/]*)$", re.I)
TEST = re.compile(r"(^|/)(tests?|__tests__|spec)/|(_test|\.test|\.spec|Tests?)\.[a-z]+$", re.I)
CONFIG = re.compile(r"(\.properties|\.ya?ml|\.env\.example|\.toml|\.ini|appsettings[^/]*\.json)$", re.I)
CODE = re.compile(r"\.(java|py|js|ts|go|cs|kt|rb)$", re.I)
MIGRATION = re.compile(r"(^|/)migrations?/|\.sql$|\.cypher$", re.I)
DESTRUCTIVE_SQL = re.compile(r"\b(RENAME\s+(COLUMN|TO)|DROP\s+(COLUMN|TABLE)|ALTER\s+COLUMN\s+\w+\s+(TYPE|SET\s+NOT\s+NULL)|"
                             r"ADD\s+COLUMN\s+\w+\s+[\w(),]+\s+NOT\s+NULL(?!\s+DEFAULT))", re.I)
ROUTE = re.compile(r"[\"'](/api/v\d+/[^\"'\s]+)[\"']")
REQUIRED_FIELD = re.compile(r"(containsKey\(\"(\w+)\"\)|not in \w+\.payload|\"(\w+)\" not in|!req\.body\.(\w+)|body\[\"(\w+)\"\];\s*!ok|ContainsKey\(\"(\w+)\"\)|"
                            r"is required|X-User-Id|x-user-id)", re.I)


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def _keys(text: str) -> set[str]:
    """Response keys in a handler line, across Java Map.of, Python dicts, JS objects, Go gin.H and C# anonymous objects."""
    keys = set(re.findall(r"\"(\w+)\"\s*:", text)) | set(re.findall(r"(\w+)\s*:\s*[\w'\"]", text))
    keys |= set(re.findall(r"(\w+)\s*=\s*[\w\"]", text))
    pairs = re.findall(r"Map\.of\(([^)]*)\)", text)
    for args in pairs:
        parts = [p.strip().strip('"') for p in args.split(",")]
        keys |= {parts[i] for i in range(0, len(parts), 2) if parts[i].isidentifier()}
    return {k for k in keys if k not in {"http", "https", "return", "res", "c", "new", "status_code"}}


def _handler_lines(patch_lines: list[str], sign: str) -> list[str]:
    return [l[1:] for l in patch_lines if l.startswith(sign) and not l.startswith(sign * 3)
            and re.search(r"(Get|get|GET|MapGet|@GetMapping|return \{|res\.json|gin\.H|Results\.Ok|Map\.of)", l)]


def _service_of(path: str, services: dict) -> str | None:
    parts = PurePosixPath(path).parts
    stem = PurePosixPath(path).stem
    for seg in [*parts[:-1], stem]:
        if _norm(seg) in services:
            return _norm(seg)
    return None


def load_ground_truth(read_file, list_files) -> dict:
    """``read_file(path) -> str`` and ``list_files() -> list[str]`` at the PR's base."""
    services: dict[str, dict] = {}
    for path in list_files():
        if path.endswith("service.json") and path.count("/") >= 2:
            try:
                meta = json.loads(read_file(path))
            except Exception:
                continue
            name = _norm(str(meta.get("service") or meta.get("name") or PurePosixPath(path).parent.name))
            services[name] = {"dependencies": [_norm(d) for d in meta.get("dependencies", []) if isinstance(d, str)]}
    catalog = {}
    for name in ("contracts/events/catalog.json", "event-catalog.json"):
        try:
            catalog = parse_catalog(read_file(name))
        except Exception:
            catalog = {}
        if catalog:
            break
    for name, spec in services.items():
        spec["callers"] = sorted(other for other, o in services.items() if name in o["dependencies"])
    return {"services": services, "events": {k: {"producer": _norm(v["producer"]), "consumers": [_norm(c) for c in v.get("consumers", [])],
                                                 "schema": v.get("schema", f"contracts/events/{k}.json")} for k, v in catalog.items()}}


def classify(changed_files: list[dict], truth: dict) -> dict:
    """``changed_files``: [{"filename", "patch"}]. Returns the expected labels for the PR."""
    services, events = truth["services"], truth["events"]
    changed, findings = set(), []
    for f in changed_files:
        path, patch = f["filename"], f.get("patch") or ""
        lines = patch.splitlines()
        added = "\n".join(l[1:] for l in lines if l.startswith("+") and not l.startswith("+++"))
        removed = "\n".join(l[1:] for l in lines if l.startswith("-") and not l.startswith("---"))
        event = next((e for e, spec in events.items() if path.endswith(spec["schema"])), None)
        owner = events[event]["producer"] if event else _service_of(path, services)
        if owner:
            changed.add(owner)
        if event:
            try:  # compare the whole schema before and after (diff lines alone miss multi-line "required" changes)
                before, after = json.loads(f.get("base") or "{}"), json.loads(f.get("head") or "{}")
                old_props, new_props = set(before.get("properties", {})), set(after.get("properties", {}))
                req_added = set(after.get("required", [])) - set(before.get("required", []))
            except ValueError:
                old_props = set(re.findall(r"\"(\w+)\"\s*:\s*\{", removed))
                new_props = set(re.findall(r"\"(\w+)\"\s*:\s*\{", added))
                req_added = set()
            if not old_props and not new_props:
                old_props = set(re.findall(r"\"(\w+)\"\s*:\s*\{", removed))
                new_props = set(re.findall(r"\"(\w+)\"\s*:\s*\{", added))
            gone = sorted(old_props - new_props)
            if gone or req_added:
                findings.append({"kind": "event_breaking", "file": path, "event": event, "fields": gone or sorted(req_added or []),
                                 "impacted": events[event]["consumers"]})
            elif new_props - old_props:
                findings.append({"kind": "event_additive", "file": path, "event": event, "fields": sorted(new_props - old_props), "impacted": []})
            continue
        if path.endswith("catalog.json"):
            continue
        if DOC.search(path):
            findings.append({"kind": "docs", "file": path, "impacted": []})
        elif TEST.search(path):
            findings.append({"kind": "tests", "file": path, "impacted": []})
        elif MIGRATION.search(path):
            m = DESTRUCTIVE_SQL.search(added)
            findings.append({"kind": "migration_breaking" if m else "migration_additive", "file": path, "detail": m.group(0) if m else "", "impacted": []})
        elif CONFIG.search(path):
            findings.append({"kind": "config", "file": path, "impacted": []})
        elif CODE.search(path) and owner:
            callers = services.get(owner, {}).get("callers", [])
            old_routes, new_routes = set(ROUTE.findall(removed)), set(ROUTE.findall(added))
            old_keys = set().union(*[_keys(l) for l in _handler_lines(lines, "-")]) if _handler_lines(lines, "-") else set()
            new_keys = set().union(*[_keys(l) for l in _handler_lines(lines, "+")]) if _handler_lines(lines, "+") else set()
            req = REQUIRED_FIELD.search(added) and not REQUIRED_FIELD.search(removed)
            if old_routes - new_routes:
                findings.append({"kind": "api_route_changed", "file": path, "routes": sorted(old_routes - new_routes), "impacted": callers})
            elif old_keys - new_keys:
                findings.append({"kind": "api_response_breaking", "file": path, "fields": sorted(old_keys - new_keys), "impacted": callers})
            elif req:
                field = next((g for g in (req.groups() if hasattr(req, "groups") else []) if g and g.isidentifier()), None)
                findings.append({"kind": "api_request_required", "file": path, "fields": [field] if field else [], "impacted": callers})
            elif new_keys - old_keys:
                findings.append({"kind": "api_response_additive", "file": path, "fields": sorted(new_keys - old_keys), "impacted": []})
            else:
                findings.append({"kind": "internal", "file": path, "impacted": []})
    breaking = [f for f in findings if f["kind"] in ("event_breaking", "api_route_changed", "api_response_breaking", "api_request_required", "migration_breaking")]
    impacted = sorted({s for f in breaking for s in f["impacted"]} - changed)
    updated = sorted({s for f in breaking for s in f["impacted"]} & changed)
    unmitigated = bool(impacted) or any(f["kind"] == "migration_breaking" for f in breaking)
    if breaking and (any(f["kind"] == "event_breaking" for f in breaking) or len(impacted) + len(updated) >= 3):
        band = "High"
    elif breaking or any(f["kind"].startswith("migration") for f in findings):
        band = "Medium"
    else:
        band = "Low"
    mentions = sorted({x for f in breaking for x in (f.get("fields") or []) + (f.get("routes") or []) + ([f["event"]] if f.get("event") else [])})
    return {"changed_services": sorted(changed), "impacted_services": impacted, "updated_consumers": updated, "breaking": bool(breaking),
            "blocked": unmitigated, "risk_band": band, "change_kinds": sorted({f["kind"] for f in findings}), "must_mention": mentions[:6],
            "findings": findings}


def for_pull_request(adapter, repository: str, snapshot) -> dict:
    """Oracle labels for a live PR, reading ground truth at the PR's target branch."""
    base = snapshot.target_branch or "main"
    truth = load_ground_truth(lambda p: adapter.get_file_content(repository, p, ref=base, max_bytes=200000),
                              lambda: adapter.list_repository_files(repository, ref=base))
    files = []
    for f in snapshot.changed_files:
        item = {"filename": f.filename, "patch": f.patch or ""}
        if any(f.filename.endswith(spec["schema"]) for spec in truth["events"].values()):
            for key, ref in (("base", getattr(snapshot, "base_sha", "") or base), ("head", snapshot.source_branch)):
                try:
                    item[key] = adapter.get_file_content(repository, f.filename, ref=ref, max_bytes=200000)
                except Exception:
                    item[key] = ""
        files.append(item)
    return classify(files, truth)
