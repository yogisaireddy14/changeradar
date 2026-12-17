"""LangChain-powered, evidence-grounded pull/merge request intelligence."""
from __future__ import annotations

import re
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.models.model_factory import get_model_config
from app.schemas.intelligence import ChangeIntelligenceOutput
from app.integrations.factory import build_adapter
from app.models.application import Application, ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.digital_twin import Component
from app.models.integration import IntegrationConnection
from app.services.risk_engine import calculate_change_risk, explain_change_risk
from app.services.code_structure import is_source_file

MAX_CHANGED_SOURCE_FILES = 24
MAX_CHANGED_SOURCE_FILE_CHARS = 12000
MAX_CHANGED_SOURCE_CHARS = 144000
MAX_EXISTING_TEST_FILES = 12
MAX_EXISTING_TEST_FILE_CHARS = 6000
MAX_DEPENDENT_SOURCE_FILE_CHARS = 2400


from app.ai.guardrails import redact_repository_text as _redact_sensitive_text


def _last_resort_limit(value: str, max_chars: int = 6000) -> str:
    return _redact_sensitive_text(value)[:max_chars]


def _dependent_source_prompt_context(files: list[dict]) -> list[dict]:
    return [
        {
            "component": row["component_name"],
            "path": row["path"],
            "source": _last_resort_limit(row["source"], MAX_DEPENDENT_SOURCE_FILE_CHARS),
            "structure": row["structure"],
        }
        for row in files
    ]


def _compact_patch_evidence(changed_files: list[dict]) -> str:
    excerpts = []
    for item in changed_files:
        patch = item.get("patch", "")
        lines = [
            line[1:].strip()
            for line in patch.splitlines()
            if line.startswith(("+", "-"))
            and not line.startswith(("+++", "---"))
            and line[1:].strip()
        ]
        if lines:
            excerpts.append(f"{item['path']}: " + " | ".join(lines[:3]))
        if len(excerpts) == 3:
            break
    return _last_resort_limit("\n".join(excerpts), 1200)


def _collect_changed_file_evidence(adapter, repository: str, snapshot) -> tuple[list[dict], list[str]]:
    """Build bounded diff + PR-head source evidence for the code specialist.

    GitHub may truncate large patches. Fetching the changed file at the source
    branch lets analysis distinguish removed code from code retained in the
    complete PR version. Source content is redacted and bounded before use.
    """
    changed_files = []
    limitations = []
    patch_budget = 48_000
    source_budget = MAX_CHANGED_SOURCE_CHARS
    source_requests = {}
    eligible_sources = [item for item in snapshot.changed_files[:100] if item.status != "removed" and snapshot.source_branch and is_source_file(item.filename)][:MAX_CHANGED_SOURCE_FILES]
    per_source_limit = min(MAX_CHANGED_SOURCE_FILE_CHARS, MAX_CHANGED_SOURCE_CHARS // max(1, len(eligible_sources)))
    patch_count = sum(bool(item.patch) for item in snapshot.changed_files[:100])
    per_patch_limit = min(6000, patch_budget // max(1, patch_count))
    for item in snapshot.changed_files[:100]:
        if (item.status != "removed" and snapshot.source_branch and is_source_file(item.filename)
                and len(source_requests) < MAX_CHANGED_SOURCE_FILES and source_budget > 0):
            limit = min(per_source_limit, source_budget)
            source_requests[item.filename] = limit
            source_budget -= limit
    from app.services.source_fetch import fetch_sources
    source_text, source_errors = fetch_sources(
        adapter, repository, [(path, snapshot.source_branch) for path in source_requests],
        max(source_requests.values(), default=MAX_CHANGED_SOURCE_FILE_CHARS),
    )

    for item in snapshot.changed_files[:100]:
        patch_text = _redact_sensitive_text(item.patch or "Patch not provided by source-control provider.")
        patch_limit = min(per_patch_limit, patch_budget) if item.patch else 0
        patch_excerpt = _last_resort_limit(patch_text, patch_limit) if patch_limit else "Patch omitted (not provided or analysis context budget reached)."
        if item.patch:
            patch_budget = max(0, patch_budget - len(patch_excerpt))

        head_source = None
        if item.filename in source_requests:
            key = (item.filename, snapshot.source_branch)
            if key in source_errors:
                limitations.append(f"Could not retrieve PR-head source for {item.filename}: {source_errors[key]}.")
            else:
                head_source = _last_resort_limit(source_text.get(key, ""), source_requests[item.filename])

        changed_files.append({
            "path": item.filename,
            "status": item.status,
            "additions": item.additions,
            "deletions": item.deletions,
            "patch": patch_excerpt,
            "head_source_excerpt": head_source,
            "head_source_truncated": bool(head_source and len(head_source) >= source_requests[item.filename]),
        })
    omitted = sum(1 for row in changed_files if row["patch"].startswith("Patch omitted") and not row["head_source_excerpt"])
    if omitted:
        limitations.append(f"{omitted} changed file(s) have no patch or source excerpt in the main model prompt; paths and metadata only.")
    if len(snapshot.changed_files) > 100:
        limitations.append(f"The main model prompt includes only the first 100 of {len(snapshot.changed_files)} changed files.")
    return changed_files, limitations


def _collect_component_test_evidence(adapter, repository: str, branch: str,
                                     components: list[Component]) -> tuple[list[dict], list[str]]:
    """Retrieve a few existing tests for changed components from the base branch."""
    if not components or not branch:
        return [], []
    try:
        paths = adapter.list_repository_files(repository, branch, limit=10000)
    except Exception as exc:
        return [], [f"Existing-test discovery failed: {type(exc).__name__}."]

    test_files, limitations, selected = [], [], []
    for component in components:
        prefix = (component.path or ".").strip("/")
        candidates = [
            path for path in paths
            if is_source_file(path)
            and (prefix in ("", ".") or path.startswith(prefix + "/"))
            and any(marker in path.lower() for marker in (
                "/test/", "/tests/", "/__tests__/", ".test.", ".spec/", ".spec.",
            ))
        ]
        for path in sorted(candidates, key=lambda value: (value.count("/"), value.lower()))[:2]:
            if len(selected) >= MAX_EXISTING_TEST_FILES:
                break
            selected.append((component.name, path))
        if len(selected) >= MAX_EXISTING_TEST_FILES:
            break
    from app.services.source_fetch import fetch_sources
    limit = min(MAX_EXISTING_TEST_FILE_CHARS, max(1, 36000 // max(1, len(selected))))
    fetched, errors = fetch_sources(adapter, repository, [(path, branch) for _, path in selected], limit)
    for component_name, path in selected:
        key = (path, branch)
        if key in errors:
            limitations.append(f"Could not retrieve existing test {path}: {errors[key]}.")
            continue
        test_files.append({"component": component_name, "path": path, "branch": branch,
                           "source": _last_resort_limit(fetched.get(key, ""), limit)})
    return test_files, limitations


def _fallback_impact(path: str, component: Component | None, evidence: str) -> dict | None:
    """Return a cautious impact tied to a changed file if the model returns none."""
    lower_path = path.lower()
    if any(token in lower_path for token in ("test", "spec", "readme", ".md")):
        return None
    if any(token in lower_path for token in ("controller", "route", "endpoint", "/api/", "gateway")):
        impact_type = "API behavior"
        explanation = f"Changes in {path} may alter endpoint behavior or responses for callers. Review the API contract and affected client flows."
    elif any(token in lower_path for token in ("entity", "model", "schema", "repository", "migration")):
        impact_type = "Data compatibility"
        explanation = f"Changes in {path} may affect persisted data or reads and writes that depend on this model. Check compatibility and data handling."
    elif any(token in lower_path for token in ("security", "auth", "permission", "config")):
        impact_type = "Security or configuration behavior"
        explanation = f"Changes in {path} may affect access decisions or runtime configuration. Verify authorized and misconfigured cases."
    else:
        impact_type = "Changed-file behavior"
        detail = f" Patch excerpt: {evidence}" if evidence else ""
        explanation = f"The PR modifies {path}; behavior that depends on this file may change. Validate its callers and expected behavior.{detail}"
    return {
        "component_id": component.id if component else None,
        "component_name": component.name if component else path,
        "impact_type": impact_type,
        "explanation": explanation,
    }


def _collect_pr_fact_inputs(adapter, repository: str, snapshot) -> tuple[list[dict], list[str]]:
    """Fetch base-branch and PR-head versions of changed source files (bounded, redacted)."""
    from app.core.config import settings
    items, limitations = [], []
    eligible = []
    base_ref = getattr(snapshot, "base_sha", "") or snapshot.target_branch
    for item in snapshot.changed_files[:100]:
        schema_like = item.filename.endswith(".json") and ("/events/" in f"/{item.filename}" or "schema" in item.filename.lower())
        if (is_source_file(item.filename) or schema_like) and len(eligible) < settings.pr_fact_max_files:
            eligible.append(item)
    requests = []
    for item in eligible:
        if item.status != "added" and base_ref:
            requests.append((item.previous_filename or item.filename, base_ref))
        if item.status != "removed" and snapshot.source_branch:
            requests.append((item.filename, snapshot.source_branch))
    from app.services.source_fetch import fetch_sources
    fetched, errors = fetch_sources(adapter, repository, requests, settings.pr_fact_max_file_chars)
    eligible_paths = {item.filename for item in eligible}
    for item in snapshot.changed_files[:100]:
        row = {"path": item.filename, "status": item.status, "patch": _redact_sensitive_text(item.patch or ""),
               "base_source": None, "head_source": None}
        if item.filename in eligible_paths:
            base_key = (item.previous_filename or item.filename, base_ref)
            head_key = (item.filename, snapshot.source_branch)
            if item.status != "added" and base_ref:
                if base_key in errors:
                    limitations.append(f"Base-branch source unavailable for {item.filename} ({errors[base_key]}); facts use the diff only.")
                else:
                    row["base_source"] = _redact_sensitive_text(fetched.get(base_key, ""))
            if item.status != "removed" and snapshot.source_branch:
                if head_key in errors:
                    limitations.append(f"PR-head source unavailable for {item.filename} ({errors[head_key]}); facts use the diff only.")
                else:
                    row["head_source"] = _redact_sensitive_text(fetched.get(head_key, ""))
        items.append(row)
    return items, limitations


def _route_index(adapter, repository: str, branch: str, components: list[Component]) -> tuple[dict, list[str]]:
    """Index routes declared on the target branch so calls added by the PR can be resolved."""
    from app.core.config import settings
    from app.services.pr_facts import routes_with_handlers
    try:
        paths = adapter.list_repository_files(repository, branch, limit=10000)
    except Exception as exc:
        return {}, [f"Route index unavailable ({type(exc).__name__}); called routes were not resolved against the target branch."]
    candidates = [p for p in paths if is_source_file(p) and re.search(r"(?i)(controller|route|router|endpoint|api|handler|app\.(js|ts|py)$|main\.py$|server\.(js|ts)$)", p)]
    candidates = sorted(candidates, key=lambda p: (p.count("/"), p))[: settings.pr_route_index_max_files]
    index: dict[str, list[dict]] = {}
    limitations = []
    if len([p for p in paths if is_source_file(p)]) and len(candidates) >= settings.pr_route_index_max_files:
        limitations.append(f"Route index limited to {settings.pr_route_index_max_files} candidate files on {branch}.")
    from app.services.source_fetch import fetch_sources
    sources, _ = fetch_sources(adapter, repository, [(path, branch) for path in candidates], settings.pr_fact_max_file_chars)
    for path in candidates:
        source = sources.get((path, branch), "")
        if not source:
            continue
        matches = [c for c in components if c.path not in (".", "") and path.startswith(c.path.rstrip("/") + "/")]
        comp = max(matches, key=lambda c: len(c.path)).name if matches else path.split("/")[0]
        for r in routes_with_handlers(path, source):
            index.setdefault(r["path"], []).append({"component": comp, "file": path, "method": r["method"]})
    return index, limitations


def _cross_pr_facts(adapter, repository: str, snapshot, pr_facts: list[dict]) -> tuple[list[dict], list[str]]:
    """Relate this PR to other open PRs in the same repository.

    * provided_by_open_pr: a route this PR calls (missing on the target branch) is added by another open PR.
    * overlapping_open_pr: another open PR adds the same endpoint this PR adds (merge conflict / duplicate work).
    """
    from app.core.config import settings
    from app.services.pr_facts import file_facts, _route_match
    missing = {f["data"]["route"]: f for f in pr_facts if f["kind"] == "call_target_missing"}
    added = {(f["data"]["method"], f["data"]["path"]): f for f in pr_facts if f["kind"] == "endpoint_added"}
    if not missing and not added:
        return [], []
    try:
        others = [p for p in adapter.list_pull_requests(repository, state="open", limit=settings.pr_cross_check_max_prs + 1) if p.number != snapshot.number]
    except Exception as exc:
        return [], [f"Open-PR cross-check unavailable ({type(exc).__name__})."]
    out, n, limitations = [], len(pr_facts), []
    if len(others) > settings.pr_cross_check_max_prs:
        limitations.append(f"Open-PR cross-check limited to {settings.pr_cross_check_max_prs} PRs; {len(others) - settings.pr_cross_check_max_prs} additional PR(s) were not checked.")
    route_pattern = re.compile(r"Mapping|\.(get|post|put|patch|delete)\s*\(|@app\.|@router\.|HandleFunc|\[Http")
    for other in others[: settings.pr_cross_check_max_prs]:
        try:
            snap = adapter.get_pull_request(repository, other.number, include_diff=True)
        except Exception as exc:
            limitations.append(f"Open PR #{other.number} could not be inspected ({type(exc).__name__}).")
            continue
        for item in [f for f in snap.changed_files if f.patch and route_pattern.search(f.patch) and is_source_file(f.filename)][:3]:
            try:
                head = adapter.get_file_content(repository, item.filename, snap.source_branch, max_bytes=settings.pr_fact_max_file_chars)
            except Exception as exc:
                limitations.append(f"Open PR #{other.number} file {item.filename} could not be read ({type(exc).__name__}).")
                continue
            try:
                base = adapter.get_file_content(repository, item.previous_filename or item.filename, getattr(snap, "base_sha", "") or snap.target_branch, max_bytes=settings.pr_fact_max_file_chars)
            except Exception as exc:
                base = None
                limitations.append(f"Open PR #{other.number} base source for {item.filename} was unavailable ({type(exc).__name__}).")
            for f in file_facts(item.filename, item.status, item.patch, base, head):
                if f.kind != "endpoint_added":
                    continue
                method, path = f.data["method"], f.data["path"]
                for route, call in missing.items():
                    if _route_match(path, route):
                        n += 1
                        out.append({"id": f"F{n}", "kind": "provided_by_open_pr", "file": call["file"], "symbol": call["symbol"], "line": call["line"],
                                    "detail": f"{route} (called by `{call['symbol']}`) is added by open PR #{other.number} '{snap.title}' in {item.filename}; "
                                              f"PR #{other.number} must merge and deploy before PR #{snapshot.number}",
                                    "data": {"route": route, "other_pr": other.number, "other_title": snap.title, "other_file": item.filename, "other_url": snap.url}})
                if (method, path) in added:
                    mine = added[(method, path)]
                    n += 1
                    out.append({"id": f"F{n}", "kind": "overlapping_open_pr", "file": mine["file"], "symbol": mine["symbol"], "line": mine["line"],
                                "detail": f"Open PR #{other.number} '{snap.title}' also adds {method} {path} in {item.filename}; the PRs overlap and will conflict or duplicate the endpoint",
                                "data": {"method": method, "path": path, "other_pr": other.number, "other_title": snap.title, "other_file": item.filename, "other_url": snap.url}})
    return out, limitations


def _caller_contract_facts(adapter, repository: str, snapshot, pr_facts: list[dict], fact_inputs: list[dict]) -> tuple[list[dict], list[str]]:
    """For endpoints whose handler now reads new request fields, check every caller on the target branch.

    * caller_contract_gap: a caller of the route (not updated by this PR) does not send the new field.
    * caller_updated_in_pr: a caller changed in this PR now sends the field (consistent multi-service change).
    """
    from app.core.config import settings
    targets = [f for f in pr_facts if f["kind"] == "endpoint_modified" and f["data"].get("request_fields_added")]
    if not targets:
        return [], []
    try:
        paths = [p for p in adapter.list_repository_files(repository, snapshot.target_branch or "main", limit=20000) if is_source_file(p)]
    except Exception as exc:
        return [], [f"Caller contract check unavailable ({type(exc).__name__})."]
    heads = {row["path"]: row.get("head_source") or "" for row in fact_inputs}
    target_branch = snapshot.target_branch or "main"
    scan_paths = paths[:400]
    read_paths = list(dict.fromkeys(path for target in targets for path in scan_paths
                                    if path != target["file"] and path not in heads))
    from app.services.source_fetch import fetch_sources
    caller_sources, fetch_limitations = fetch_sources(adapter, repository, [(path, target_branch) for path in read_paths],
                                      settings.pr_fact_max_file_chars)
    limitations = [f"Caller source {path} could not be read ({error})." for (path, _ref), error in fetch_limitations.items()]
    if len(paths) > len(scan_paths):
        limitations.append(f"Caller contract scan limited to the first {len(scan_paths)} source files; {len(paths) - len(scan_paths)} additional source files were not checked.")
    out, n = [], len(pr_facts)
    for target in targets:
        route = target["data"]["path"]
        tail = route.rstrip("/").split("/")[-1]
        for path in scan_paths:
            if path == target["file"]:
                continue
            source = heads.get(path) or caller_sources.get((path, target_branch), "")
            if not source:
                continue
            if route not in source and not re.search(rf"['\"`][^'\"`]*/{re.escape(tail)}['\"`]", source):
                continue
            lines = source.splitlines()
            idx = next((i for i, l in enumerate(lines) if route in l or f"/{tail}" in l), 0)
            window = "\n".join(lines[max(0, idx - 15): idx + 15])
            for field in target["data"]["request_fields_added"]:
                n += 1
                updated = path in heads
                sends = re.search(rf"['\"]{re.escape(field)}['\"]|\b{re.escape(field)}\s*[:=]", window) is not None
                if sends:
                    kind, detail = ("caller_updated_in_pr" if updated else "caller_sends_field"), f"`{path}` calls {target['data']['method']} {route} and sends `{field}`" + (" (updated in this PR)" if updated else "")
                else:
                    kind, detail = "caller_contract_gap", (f"`{path}` calls {target['data']['method']} {route} without `{field}`, which this PR's handler now reads"
                                                           + ("" if updated else "; the caller is not changed by this PR"))
                out.append({"id": f"F{n}", "kind": kind, "file": path, "symbol": None, "line": idx + 1, "detail": detail,
                            "data": {"route": route, "field": field, "provider_file": target["file"], "caller_changed_in_pr": updated}})
    return out, limitations


def _resolve_application(db: Session, repository: str, application_id: str | None) -> Application | None:
    repository_slug = repository.lower().replace("/", "-").replace("_", "-")
    repository_application = db.scalar(
        select(Application).where(Application.slug == repository_slug)
    )
    selected_application = db.get(Application, application_id) if application_id else None
    if application_id and not selected_application:
        raise ValueError("Application not found.")
    # A registered repository application owns analyses of that repository.
    # Custom applications remain supported when no repository-specific application exists.
    return repository_application or selected_application


BREAKING_KINDS = {"endpoint_removed", "validation_added", "event_field_removed", "event_field_required", "migration_destructive", "reference_removed"}


def _norm_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value).lower()).removesuffix("service")


def _mark_breaking(facts: list[dict], path_matches: dict, application_id: str | None, catalog: dict) -> None:
    """Mark contract-breaking facts and list who consumes the changed contract, from ChangeRadar's own dependency graph
    (API callers) and the declared event catalog (event consumers). Consumers also changed in this PR count as updated."""
    edges, names = [], {}
    if application_id:
        try:
            from app.services.dependency_graph import get_application_graph
            graph = get_application_graph(application_id)
            names = {n["id"]: (n["path"].rstrip("/").rsplit("/", 1)[-1] if n.get("path") not in (None, "", ".") else n["name"]) for n in graph["nodes"]}
            edges = graph["edges"]
        except Exception:
            edges = []
    changed = {_norm_name(c.path.rstrip("/").rsplit("/", 1)[-1] if c.path not in ("", ".") else c.name) for c in path_matches.values() if c.component_type == "service"}
    for f in facts:
        data = f.setdefault("data", {}) if isinstance(f, dict) else None
        if data is None:
            continue
        kind = f["kind"]
        breaking = kind in BREAKING_KINDS or (kind == "endpoint_modified" and data.get("response_fields_removed"))
        if kind == "validation_added" and not (data.get("required_field") or "not in" in data.get("condition", "") or "req.body" in data.get("condition", "")):
            breaking = False  # a guard that is not a new required input does not break callers by itself
        if not breaking:
            continue
        if kind.startswith("event_"):
            event = data.get("event")
            spec = next((v for k, v in catalog.items() if k == event or _norm_name(k) == _norm_name(event or "")), None)
            consumers = sorted(spec.get("consumers") or []) if spec else []
        elif kind == "reference_removed":
            consumers = sorted(data.get("users") or [])  # found by searching the other services' code
        elif kind == "migration_destructive":
            consumers = []  # database per service: the owner's running code is what breaks (expand/contract)
        else:
            owner = path_matches.get(f.get("file"))
            consumers = sorted({names.get(e["source"], "") for e in edges if owner is not None and e["target"] == owner.id
                                and e.get("label") in ("DEPENDS_ON", None)} - {""})
        updated = [c for c in consumers if _norm_name(c) in changed]
        data.update(breaking=True, consumers=consumers, consumers_updated=updated,
                    consumers_unmitigated=[c for c in consumers if c not in updated])


def analyze_pull_request(db: Session, *, integration_id: str, repository: str, number: int, application_id: str | None = None):
    from app.services.ai_runs import count_inference, progress, progress_detail
    progress("Fetch pull request", f"{repository} #{number}")
    integration = db.get(IntegrationConnection, integration_id)
    if not integration or not integration.enabled:
        raise ValueError("Enabled source-control integration not found.")
    snapshot = build_adapter(integration.provider, integration.base_url).get_pull_request(repository, number, include_diff=True)
    safe_title = _redact_sensitive_text(snapshot.title)
    progress_detail(f"{len(snapshot.changed_files)} changed files, {snapshot.source_branch} → {snapshot.target_branch}")
    progress("Map changed files to services")

    application = _resolve_application(db, repository, application_id)
    prior = db.scalar(
        select(ChangeIntelligenceAnalysis)
        .where(ChangeIntelligenceAnalysis.provider == snapshot.provider,
               ChangeIntelligenceAnalysis.repository == repository,
               ChangeIntelligenceAnalysis.external_number == snapshot.number)
        .order_by(ChangeIntelligenceAnalysis.created_at.desc()).limit(1)
    )
    prior_change = db.get(ChangeRecord, prior.change_record_id) if prior else None
    if prior_change and application and prior_change.application_id != application.id:
        raise ValueError(
            "This PR has an existing analysis under a different application. "
            "Move its linked records before reanalyzing it."
        )

    components = []
    if application:
        components = list(db.scalars(select(Component).where(Component.application_id == application.id)).all())

    known_names = [c.name for c in components]
    from app.services.ownership import CATALOG_NAMES, event_consumers, owner, parse_catalog
    event_catalog: dict = {}
    for name in CATALOG_NAMES:  # declared event producers/consumers, if the repository has a catalog
        try:
            event_catalog = parse_catalog(build_adapter(integration.provider, integration.base_url).get_file_content(repository, name, ref=snapshot.source_branch or snapshot.target_branch))
        except Exception:
            event_catalog = {}
        if event_catalog:
            break
    path_matches: dict[str, Component] = {}
    root_component = next((c for c in components if c.component_type == "application"), None)
    event_changes: list[dict] = []
    for changed in snapshot.changed_files:
        hit = owner(changed.filename, components, event_catalog)
        if hit is not None:
            path_matches[changed.filename] = hit
        elif root_component:
            path_matches[changed.filename] = root_component
        event, consumers = event_consumers(changed.filename, event_catalog)
        if event:
            event_changes.append({"event": event, "file": changed.filename, "producer": event_catalog[event]["producer"], "consumers": consumers})

    graph_context = []
    changed_component_ids = {component.id for component in path_matches.values()}
    if application and changed_component_ids:
        from app.services.dependency_graph import get_application_graph
        graph = get_application_graph(application.id)
        node_names = {node["id"]: node["name"] for node in graph["nodes"]}
        for edge in graph["edges"]:
            if edge["source"] in changed_component_ids or edge["target"] in changed_component_ids:
                graph_context.append({
                    "from": node_names.get(edge["source"], edge["source"]),
                    "to": node_names.get(edge["target"], edge["target"]),
                    "relationship": edge["label"],
                    "confidence": edge["confidence"],
                    "evidence": edge["evidence"][:300],
                    "graph_store": "NetworkX + SQLite",
                })

    for ev in event_changes:  # event consumers are impacted even though no API edge points at the producer
        for consumer in ev["consumers"]:
            graph_context.append({"from": consumer, "to": ev["producer"], "relationship": f"CONSUMES_EVENT {ev['event']}", "confidence": 0.85,
                                  "evidence": f"Declared consumer of {ev['event']} in the event catalog; schema changed in {ev['file']}",
                                  "graph_store": "event catalog"})
    progress_detail(f"{len(set(c.name for c in path_matches.values()))} services touched, {len(graph_context)} dependency edges")
    progress("Read changed code, dependents and existing tests")
    adapter = build_adapter(integration.provider, integration.base_url)
    dependent_context = {"files": [], "components": [], "limitations": []}
    if application and changed_component_ids:
        try:
            from app.services.dependent_file_retrieval import retrieve_dependent_files
            dependent_context = retrieve_dependent_files(
                adapter, repository, snapshot.target_branch or "main",
                application.id, sorted(changed_component_ids), components,
            )
        except Exception as exc:
            dependent_context["limitations"] = [
                f"Dependent-file retrieval failed safely: {type(exc).__name__}."
            ]

    changed_files, changed_source_limitations = _collect_changed_file_evidence(
        adapter, repository, snapshot
    )
    changed_components = list({component.id: component for component in path_matches.values()}.values())
    existing_test_files, test_limitations = _collect_component_test_evidence(
        adapter, repository, snapshot.target_branch or "main", changed_components
    )
    changed_source_limitations.extend(test_limitations)
    if changed_components and not existing_test_files and not test_limitations:
        changed_source_limitations.append("No existing test source files were found for the affected components; this analysis has no repository test evidence and did not execute tests.")
    if not changed_files:
        raise ValueError("The provider returned no changed-file details. Check repository permissions and PR/MR diff access.")

    # PR-specific facts from base vs head sources; every output statement must cite these.
    progress_detail(
        f"{len(changed_files)} changed files, "
        f"{len(dependent_context.get('files', []))} dependent source files, "
        f"{len(existing_test_files)} existing tests"
    )
    progress("Extract PR facts (base vs head)")
    from app.services.pr_facts import collect_pr_facts, resolve_call_targets
    fact_inputs, fact_limitations = _collect_pr_fact_inputs(adapter, repository, snapshot)
    pr_facts = collect_pr_facts(fact_inputs)
    if any(f["kind"] == "outbound_call_added" for f in pr_facts):
        index, index_limitations = _route_index(adapter, repository, snapshot.target_branch or "main", components)
        fact_limitations.extend(index_limitations)
        if index:
            pr_facts.extend(resolve_call_targets(pr_facts, index))
    progress_detail(f"{len(pr_facts)} facts from {len(fact_inputs)} files")
    progress("Check callers and other open PRs")
    caller_targets = [f for f in pr_facts if f["kind"] == "endpoint_modified" and f["data"].get("request_fields_added")]
    callers, caller_limitations = _caller_contract_facts(adapter, repository, snapshot, pr_facts, fact_inputs)
    pr_facts.extend(callers)
    fact_limitations.extend(caller_limitations)
    cross_applicable = any(f["kind"] in ("call_target_missing", "endpoint_added") for f in pr_facts)
    cross, cross_limitations = _cross_pr_facts(adapter, repository, snapshot, pr_facts)
    pr_facts.extend(cross)
    caller_status = (
        f"{len(callers)} finding(s) across {len(caller_targets)} endpoint change(s)"
        if caller_targets else "not applicable: no newly required API fields"
    )
    if caller_limitations:
        caller_status += f"; {caller_limitations[0]}"
    cross_status = (
        f"{len(cross)} finding(s)"
        if cross_applicable else "not applicable: no new endpoints or unresolved calls"
    )
    if cross_limitations:
        cross_status += f"; {cross_limitations[0]}"
    progress_detail(f"Callers: {caller_status}. Other open PRs: {cross_status}.")
    progress("Search other services for renamed or removed names")
    from app.services.usage_scan import scan as usage_scan

    def _svc_name(component):
        return component.path.rstrip("/").rsplit("/", 1)[-1] if component.path not in ("", ".") else component.name

    def _owner_service(path):
        hit = owner(path, components, event_catalog)
        return _svc_name(hit) if hit is not None and hit.component_type == "service" else None

    changed_service_names = {_svc_name(c) for c in path_matches.values() if c.component_type == "service"}
    usage_facts, usage_limitations = usage_scan(adapter, repository, snapshot.source_branch or snapshot.target_branch or "main",
                                                [{"path": i["path"], "patch": i["patch"]} for i in fact_inputs], _owner_service, changed_service_names)
    for i, f in enumerate(usage_facts, len(pr_facts) + 1):
        f["id"] = f"F{i}"
    pr_facts.extend(usage_facts)
    fact_limitations.extend(usage_limitations)
    progress_detail(f"{len(usage_facts)} renamed/removed names still used elsewhere")
    _mark_breaking(pr_facts, path_matches, application.id if application else None, event_catalog)
    # AI review: looks for breakage no rule describes; only findings whose quotes check out are kept.
    # ---- the investigator: one LLM analysis per PR version (decision, risk, blast radius, findings, points) ----------
    from app.core.config import settings as _ai_settings
    investigation_verdict, investigation_meta, known_components_by_key = None, {}, {}
    if _ai_settings.ai_investigator_enabled:
        from app.ai import investigator as _inv
        from app.ai.llm_gateway import llm_status as _llm_status
        node_names = {c.id: _svc_name(c) for c in components if c.component_type == "service"}
        known_components_by_key = {_inv._service_key(_svc_name(c)): c.name for c in components if c.component_type == "service"}
        dependents_by_service: dict[str, list[dict]] = {}
        try:
            from app.services.dependency_graph import get_application_graph
            for e in (get_application_graph(application.id)["edges"] if application else []):
                if e["target"] in node_names and e["source"] in node_names:
                    dependents_by_service.setdefault(node_names[e["target"]], []).append(
                        {"service": node_names[e["source"]], "relationship": e.get("relationship_type", "DEPENDS_ON"), "evidence": str(e.get("evidence") or "")})
        except Exception:
            pass
        for ev_name, spec in event_catalog.items():
            for consumer in spec.get("consumers") or []:
                dependents_by_service.setdefault(spec.get("producer") or "", []).append(
                    {"service": consumer, "relationship": "CONSUMES_EVENT", "evidence": f"consumes {ev_name}"})

        def _history(query: str) -> list[dict]:
            from app.services.knowledge_service import hybrid_search
            rows = hybrid_search(db, query, application_id=application.id if application else None, top_k=6)
            return [{"title": r.get("title"), "text": r.get("text") or r.get("content") or r.get("snippet")} for r in rows
                    ][:4]

        inv_changes = [{"path": i["path"], "patch": i.get("patch"), "head_source": i.get("head_source"), "base_source": i.get("base_source"),
                        "status": i.get("status")} for i in fact_inputs]
        status = _llm_status("coding")
        past_lessons = []
        try:  # approved lessons from past incidents that match this PR (services, paths, events, kinds of change)
            from app.services.lessons import matching as _matching_lessons
            _rows = _matching_lessons(db, application.id if application else None, [r["path"] for r in inv_changes],
                                      set(changed_service_names), {f["kind"] for f in pr_facts},
                                      " ".join(str(f.get("detail", "")) for f in pr_facts) + " " + " ".join(r["path"] for r in inv_changes))
            past_lessons = [{"id": r.id, "rule": r.rule, "check": r.check} for r in _rows]
            for r in _rows:
                r.times_applied = (r.times_applied or 0) + 1
        except Exception:
            past_lessons = []
        key = _inv.cache_key(snapshot, inv_changes, status.get("model"), past_lessons)
        cached = None
        for prev in db.scalars(select(ChangeIntelligenceAnalysis).where(ChangeIntelligenceAnalysis.repository == repository,
                                                                       ChangeIntelligenceAnalysis.external_number == snapshot.number)
                               .order_by(ChangeIntelligenceAnalysis.created_at.desc()).limit(5)):
            cached = next((e for e in (prev.evidence or []) if isinstance(e, dict) and e.get("type") == "ai_verdict" and e.get("cache_key") == key), None)
            if cached:
                break
        if cached:
            progress("Reuse the investigation of this PR version")
            investigation_verdict, investigation_meta = cached["verdict"], {**cached.get("meta", {}), "reused": True, "cache_key": key}
            progress_detail(f"same diff as before: reused verdict by {investigation_meta.get('model')} (0 model calls)")
        elif status.get("available"):
            progress("AI investigation: analyse the PR and decide")
            ws = _inv.Workspace(adapter=adapter, repository=repository, branch=snapshot.source_branch or snapshot.target_branch or "main",
                                owner_service=_owner_service, services=set(node_names.values()), dependents=dependents_by_service, history=_history)
            for row in inv_changes:  # the changed files count as shown (head and base versions)
                ws.shown[row["path"]] = (row.get("head_source") or "") + "\n" + (row.get("base_source") or "")
            try:
                out = _inv.investigate(snapshot=snapshot, changes=inv_changes, facts=pr_facts, ws=ws, changed_services=changed_service_names,
                                       lessons=past_lessons)
                if past_lessons:
                    out["meta"]["lessons"] = past_lessons
                investigation_verdict, investigation_meta = out["verdict"], out["meta"]
            except Exception as exc:
                import logging as _logging; _logging.getLogger(__name__).exception("PR investigation failed")
                investigation_meta = {"reason": f"investigation failed safely ({type(exc).__name__}: {str(exc)[:160]})"}
            if investigation_verdict is not None:
                investigation_meta["cache_key"] = key
                progress_detail(f"{investigation_meta['triage']} investigation by {investigation_meta['model']}: {investigation_meta['calls']} model calls, "
                                f"{investigation_meta['steps']} tool calls, ~{investigation_meta.get('est_tokens', 0)} tokens · "
                                f"decision {investigation_verdict['decision']}, confidence {investigation_verdict['confidence']}")
            else:
                progress_detail(f"{investigation_meta.get('reason', 'no verdict')} — using ChangeRadar's checks")
        if investigation_verdict is not None:
            pr_facts.extend(_inv.findings_to_facts(investigation_verdict, len(pr_facts) + 1, investigation_meta.get("model"), changed_service_names))

    ai_result = {
        "facts": [],
        "unconfirmed": [],
        "rejected": [],
        "limitations": [],
        "model": None,
        "ran": False,
        "consumer_files": [],
        "candidate_files": 0,
        "submitted_files": 0,
        "reviewed_files": 0,
        "failed_batches": 0,
        "model_findings": 0,
        "parse_failures": 0,
        "duplicate_rule_findings": 0,
        "response_status": "not_run",
    }
    if _ai_settings.ai_review_enabled and investigation_verdict is None:  # the investigation already covers this
        progress("AI review: look for breakage the rules do not cover")
        from app.services.ai_review import review as ai_review
        node_ids = {c.id: _svc_name(c) for c in components if c.component_type == "service"}
        dependents = set()
        try:
            from app.services.dependency_graph import get_application_graph
            for e in (get_application_graph(application.id)["edges"] if application else []):
                if e["target"] in changed_component_ids and e["source"] in node_ids:
                    dependents.add(node_ids[e["source"]])
        except Exception:
            pass
        for spec in event_catalog.values():  # services consuming events that a changed service produces
            if spec.get("producer") in changed_service_names:
                dependents.update(spec.get("consumers") or [])
        try:
            ai_result = ai_review(db=db, adapter=adapter, repository=repository, snapshot=snapshot,
                                  application_id=application.id if application else None, fact_inputs=fact_inputs, pr_facts=pr_facts,
                                  owner_service=_owner_service, changed_services=changed_service_names,
                                  known_services=set(node_ids.values()), dependents=dependents)
        except Exception as exc:
            ai_result["limitations"] = [f"AI review failed safely ({type(exc).__name__}); only rule-based checks ran."]
            ai_result["response_status"] = "review_failed"
        pr_facts.extend(ai_result["facts"])
        fact_limitations.extend(ai_result["limitations"])
        progress_detail(
            f"{ai_result['reviewed_files']}/{ai_result['candidate_files']} dependent files reviewed, "
            f"{ai_result['failed_batches']} failed batches, {ai_result.get('model_findings', 0)} model findings, "
            f"{len(ai_result['facts'])} verified, {ai_result.get('duplicate_rule_findings', 0)} already covered by rules, "
            f"{ai_result.get('parse_failures', 0)} parse failures, "
            f"{len(ai_result['unconfirmed'])} unconfirmed, {len(ai_result['rejected'])} rejected"
                        if ai_result["ran"] else "skipped: no model available")
    fact_limitations.extend(cross_limitations)
    changed_source_limitations.extend(fact_limitations)
    progress_detail(f"{len(callers)} caller facts, {len(cross)} cross-PR facts")

    # Source code and PR descriptions are untrusted data. They are passed as evidence only.
    prompt_data = {
        "pr_facts": [{k: v for k, v in f.items() if k != "data"} | {"data": f["data"]} for f in pr_facts[:80]],
        "title": safe_title,
        "description": _last_resort_limit(snapshot.description, 2500),
        "repository": snapshot.repository,
        "provider": snapshot.provider,
        "pull_request_number": snapshot.number,
        "source_branch": snapshot.source_branch,
        "target_branch": snapshot.target_branch,
        "known_components": known_names[:80],
        "changed_files": changed_files,
        "existing_component_tests": existing_test_files,
        "known_dependency_evidence": graph_context[:12],
        "dependent_components": dependent_context.get("components", [])[:30],
        "dependent_source_files": _dependent_source_prompt_context(dependent_context.get("files", [])),
    }
    main_prompt_file_groups = {
        "changed_files": [row.get("path") for row in prompt_data["changed_files"] if row.get("path")],
        "dependent_files": [row.get("path") for row in prompt_data["dependent_source_files"] if row.get("path")],
        "existing_test_files": [row.get("path") for row in prompt_data["existing_component_tests"] if row.get("path")],
    }
    main_prompt_unique_files = set().union(*(set(paths) for paths in main_prompt_file_groups.values()))
    from app.core.config import settings as _settings
    from app.services.pr_analysis_builder import build_fact_based_output, ground_output
    changed_paths = [item.filename for item in snapshot.changed_files[:5]]
    all_changed_paths = [item.filename for item in snapshot.changed_files]
    analysis_mode = "llm"
    progress("Model inference: write analysis from PR facts")
    import time as _time
    _t0 = _time.perf_counter()
    try:
        if investigation_verdict is not None:
            from app.ai.investigator import to_output as _to_output
            result = ChangeIntelligenceOutput(**_to_output(investigation_verdict, known_components_by_key))
            progress_detail(f"written from the investigation by {investigation_meta.get('model')} (no second model call)")
        else:
            from app.ai.agents.code_intelligence_agent import run_code_intelligence_agent
            result: ChangeIntelligenceOutput = run_code_intelligence_agent(prompt_data)
            from app.core.config import settings as _cfg
            progress_detail(f"{_cfg.coding_llm_provider or _cfg.llm_provider}:{_cfg.coding_llm_model or _cfg.llm_model}")
            count_inference(f"{_cfg.coding_llm_provider or _cfg.llm_provider}:{_cfg.coding_llm_model or _cfg.llm_model}", True)
            from app.ai.llm_gateway import record_success
            record_success("coding")
    except Exception as model_error:
        if not _settings.ai_deterministic_fallback:
            raise
        from app.ai.llm_gateway import record_failure
        record_failure(model_error, "coding")
        progress_detail(f"model unavailable ({type(model_error).__name__}) — deterministic analysis from PR facts")
        count_inference(None, False)
        analysis_mode = "deterministic_pr_facts"
        result = build_fact_based_output(
            number=snapshot.number, title=safe_title, facts=pr_facts, changed_paths=all_changed_paths,
            path_components=path_matches, reason=f"LLM unavailable: {type(model_error).__name__}",
        )
    progress("Ground every statement in PR facts")
    if analysis_mode == "llm" and investigation_verdict is None:
        result, grounding_report = ground_output(result, number=snapshot.number, title=safe_title,
                                                 facts=pr_facts, changed_paths=all_changed_paths)
    path_list = ", ".join(f"`{path}`" for path in changed_paths)
    patch_evidence = _compact_patch_evidence(changed_files)
    generated_text = f"{result.summary} {result.semantic_change}".lower()
    generic_markers = (
        "provided code snippets", "microservices architecture",
        "no semantic changes", "no semantic change",
    )
    mentions_changed_path = any(
        path.lower() in generated_text
        or path.rsplit("/", 1)[-1].lower() in generated_text
        for path in changed_paths
    )
    if (any(marker in generated_text for marker in generic_markers) or not mentions_changed_path) and not pr_facts:
        evidence_note = f" Patch evidence: {patch_evidence}" if patch_evidence else " The provider supplied no usable patch text."
        result.summary = (
            f"PR #{snapshot.number} ({safe_title}) changes {path_list}. "
            f"The supplied diff reports {sum(item.additions for item in snapshot.changed_files)} additions "
            f"and {sum(item.deletions for item in snapshot.changed_files)} deletions.{evidence_note}"
        )
        result.semantic_change = (
            f"The available evidence shows edits in {path_list}. Review the cited patch lines to confirm the behavior change; "
            f"the model's description was too generic to rely on.{evidence_note}"
        )

    affected = []
    known_by_lower = {c.name.lower(): c for c in components}
    for finding in result.affected_components:
        component = known_by_lower.get(finding.component_name.lower())
        if component:
            affected.append({"component_id": component.id, "component_name": component.name, "reason": finding.reason, "confidence": finding.confidence, "source": "llm"})
    for path, component in path_matches.items():
        if not any(row["component_id"] == component.id for row in affected):
            affected.append({"component_id": component.id, "component_name": component.name, "reason": f"Changed file {path} is located under discovered component path {component.path}.", "confidence": component.confidence, "source": "path_mapping"})

    impacts = []
    for impact in result.potential_impacts:
        component = known_by_lower.get(impact.component_name.strip().lower())
        impacts.append({
            "component_id": component.id if component else None,
            "component_name": component.name if component else impact.component_name,
            "impact_type": impact.impact_type,
            "explanation": impact.explanation,
        })
    if not impacts and pr_facts:
        for impact in build_fact_based_output(number=snapshot.number, title=safe_title, facts=pr_facts,
                                              changed_paths=all_changed_paths, path_components=path_matches,
                                              reason="impact backfill").potential_impacts:
            component = known_by_lower.get(impact.component_name.strip().lower())
            impacts.append({"component_id": component.id if component else None,
                            "component_name": component.name if component else impact.component_name,
                            "impact_type": impact.impact_type, "explanation": impact.explanation})
    if not impacts:
        for path in changed_paths:
            fallback = _fallback_impact(path, path_matches.get(path), patch_evidence)
            if fallback:
                impacts.append(fallback)
                break

    criticality = application.criticality if application else "Medium"
    change_description = (
        f"{_redact_sensitive_text(snapshot.description)}\n{result.summary}\n{result.semantic_change}\n"
        f"Repository: {repository}\nPR/MR: {snapshot.url}\n"
        f"Changed files: {', '.join(item.filename for item in snapshot.changed_files[:50])}"
    )
    # This is the existing transparent heuristic score, not an LLM-generated probability.
    score, level = calculate_change_risk(
        safe_title, change_description, "Pull Request", criticality,
        changed_files=changed_files,
    )
    heuristic_factors = explain_change_risk(
        safe_title, change_description, "Pull Request", criticality,
        changed_files=changed_files,
    )
    progress_detail(f"{len(result.risk_signals)} risk signals, {len(result.test_recommendations)} tests recommended")
    progress("Score risk and save analysis")
    # Re-analyzing the same PR should refresh its current record, not create a
    # second item in history every time the user clicks Analyze.
    existing = db.scalar(
        select(ChangeIntelligenceAnalysis)
        .where(
            ChangeIntelligenceAnalysis.provider == snapshot.provider,
            ChangeIntelligenceAnalysis.repository == repository,
            ChangeIntelligenceAnalysis.external_number == snapshot.number,
        )
        .order_by(ChangeIntelligenceAnalysis.created_at.desc())
        .limit(1)
    )
    change = db.get(ChangeRecord, existing.change_record_id) if existing else None
    if change is None:
        change = ChangeRecord(
            title=safe_title,
            application_id=application.id if application else None,
            change_type="Pull Request" if snapshot.provider == "github" else "Merge Request",
            description=change_description,
            risk_score=score,
            risk_level=level,
            status="AI analyzed",
        )
        db.add(change)
        db.flush()
    else:
        change.title = safe_title
        change.application_id = application.id if application else None
        change.change_type = "Pull Request" if snapshot.provider == "github" else "Merge Request"
        change.description = change_description
        change.risk_score = score
        change.risk_level = level
        change.status = "AI analyzed"

    cfg = get_model_config("coding")
    evidence = []
    for index, item in enumerate(snapshot.changed_files[:100]):
        excerpt = changed_files[index]["patch"] if index < len(changed_files) else "Patch not included in analysis context."
        evidence.append({
            "file": item.filename,
            "status": item.status,
            "additions": item.additions,
            "deletions": item.deletions,
            "patch_available": bool(item.patch),
            "patch_excerpt": excerpt if item.patch else None,
            "head_source_excerpt": changed_files[index].get("head_source_excerpt"),
            "head_source_truncated": changed_files[index].get("head_source_truncated", False),
        })
    limitations = list(result.limitations) + changed_source_limitations
    limitations.extend(dependent_context.get("limitations", []))
    if not application:
        limitations.append("No matching application was linked; dependency context and component mapping were unavailable.")
    if len(snapshot.changed_files) > 100:
        limitations.append("Only the first 100 changed files were included in the analysis context.")
    if any(not item.patch for item in snapshot.changed_files):
        limitations.append("One or more file patches were unavailable from the source-control provider.")
    limitations = [str(item).strip() for item in limitations if str(item).strip()]

    analysis = existing or ChangeIntelligenceAnalysis(change_record_id=change.id)
    analysis.change_record_id = change.id
    analysis.provider = snapshot.provider
    analysis.repository = repository
    analysis.external_number = snapshot.number
    analysis.external_url = snapshot.url
    analysis.model_provider = ("investigator" if investigation_verdict is not None else cfg.provider) if analysis_mode == "llm" else "deterministic"
    analysis.model_name = (str(investigation_meta.get("model") or cfg.model) if investigation_verdict is not None else cfg.model) if analysis_mode == "llm" else "pr-facts-v1"
    analysis.heuristic_risk_score = score
    progress_detail(f"risk {score}/100 ({level})")
    analysis.heuristic_risk_level = level
    analysis.summary = result.summary
    analysis.semantic_change = result.semantic_change
    analysis.change_categories = result.change_categories
    analysis.affected_components = affected
    analysis.potential_impacts = impacts
    analysis.risk_signals = list(result.risk_signals) + [
        f"Deterministic heuristic risk index: {score}/100 ({level}); not a failure probability."
    ] + heuristic_factors
    test_recommendations = list(result.test_recommendations)
    if not test_recommendations and pr_facts:
        from app.services.pr_analysis_builder import tests_from_facts
        test_recommendations = tests_from_facts(pr_facts)
    if not test_recommendations:
        test_recommendations = [
            f"Add or update tests for the behavior changed in {item.filename}; cover the expected path and relevant failure or boundary cases."
            for item in snapshot.changed_files
            if item.patch
        ][:8]
    analysis.test_recommendations = test_recommendations
    analysis.open_questions = result.open_questions
    evidence.extend([
        {"type": "dependent_source_file", "component_id": row["component_id"],
         "component_name": row["component_name"], "file": row["path"],
         "structure": row["structure"], "retrieved_from_branch": dependent_context.get("target_branch")}
        for row in dependent_context.get("files", [])
    ])
    evidence.extend([{"type": "pr_fact", **fact} for fact in pr_facts])
    if investigation_verdict is not None:
        evidence.append({"type": "ai_verdict", "cache_key": investigation_meta.get("cache_key"), "verdict": investigation_verdict,
                         "meta": {k: v for k, v in investigation_meta.items() if k != "cache_key"}})
    evidence.append({
        "type": "ai_review",
        "ran": ai_result["ran"],
        "model": ai_result["model"],
        "consumer_files": ai_result["consumer_files"],
        "candidate_files": ai_result["candidate_files"],
        "submitted_files": ai_result.get("submitted_files", ai_result["candidate_files"] if ai_result["ran"] else 0),
        "reviewed_files": ai_result["reviewed_files"],
        "failed_batches": ai_result["failed_batches"],
        "response_status": ai_result.get("response_status", "not_run"),
        "model_findings": ai_result.get("model_findings", 0),
        "parse_failures": ai_result.get("parse_failures", 0),
        "duplicate_rule_findings": ai_result.get("duplicate_rule_findings", 0),
        "verified": len(ai_result["facts"]),
        "unconfirmed": ai_result["unconfirmed"][:10],
        "rejected": ai_result["rejected"][:10],
    })
    evidence.append({
        "type": "file_accounting",
        "breakage_files_fetched": len(dependent_context.get("files", [])),
        "breakage_files_considered": dependent_context.get("files_considered", 0),
        "breakage_files_attempted": dependent_context.get("files_attempted", 0),
        "ai_review_files_submitted": ai_result.get("submitted_files", ai_result["candidate_files"] if ai_result["ran"] else 0),
        "ai_review_files_reviewed": ai_result["reviewed_files"],
        "main_prompt_unique_files": len(main_prompt_unique_files),
        "main_prompt_changed_files": len(main_prompt_file_groups["changed_files"]),
        "main_prompt_dependent_files": len(main_prompt_file_groups["dependent_files"]),
        "main_prompt_test_files": len(main_prompt_file_groups["existing_test_files"]),
        "main_prompt_calls": 1,
        "main_llm_call_succeeded": analysis_mode == "llm",
    })
    evidence.extend([
        {"type": "existing_component_test", "component_name": row["component"],
         "file": row["path"], "branch": row["branch"], "source_excerpt": row["source"]}
        for row in existing_test_files
    ])
    analysis.evidence = evidence
    analysis.confidence = result.confidence
    analysis.limitations = limitations
    if existing is None:
        db.add(analysis)
    db.commit()
    db.refresh(analysis)
    return analysis
