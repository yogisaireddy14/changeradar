"""Turn PR facts into PR-specific analysis content and enforce PR grounding.

Two uses:
* ``build_fact_based_output`` – full ChangeIntelligenceOutput derived only from the
  facts of this PR. Used when the LLM is unavailable/fails (clearly labelled), and
  as the source of supplementary items when model output is too generic.
* ``ground_output`` – filters model output so every retained statement cites
  something from this PR (a changed file, symbol, endpoint, route, config key,
  request/response field or exception). Ungrounded items are removed and counted.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import PurePosixPath

from app.schemas.intelligence import AffectedComponentFinding, ChangeIntelligenceOutput, PotentialImpact
from app.services.pr_facts import fact_tokens, ground_items, is_grounded

STATUS_TEXT = {"BAD_REQUEST": "400", "INTERNAL_SERVER_ERROR": "500", "NOT_FOUND": "404", "CONFLICT": "409",
               "UNPROCESSABLE_ENTITY": "422", "UNAUTHORIZED": "401", "FORBIDDEN": "403", "OK": "200"}
RISKY_KINDS = ("call_target_missing", "secret_mismatch", "unhandled_exception", "endpoint_removed", "exception_handler_removed",
               "unguarded_outbound_call", "no_timeout_configured", "hardcoded_secret_removed", "config_read_added",
               "outbound_call_added", "symbol_removed", "config_read_removed")


def _cite(f: dict) -> str:
    loc = f"{PurePosixPath(f['file']).name}" + (f":{f['line']}" if f.get("line") else "")
    return f"[{f['id']} {loc}]"


def _by(facts: list[dict], kind: str) -> list[dict]:
    return [f for f in facts if f["kind"] == kind]


def _status(f: dict) -> str | None:
    s = f["data"].get("http_status") or f["data"].get("status")
    return STATUS_TEXT.get(s, s) if s else None


def summary_from_facts(number: int, title: str, facts: list[dict], changed_paths: list[str]) -> tuple[str, str]:
    parts = []
    for f in _by(facts, "endpoint_added") + _by(facts, "endpoint_modified") + _by(facts, "endpoint_removed"):
        extra = ""
        if f["data"].get("request_fields"):
            extra = f" reading {', '.join(f['data']['request_fields'])}"
        parts.append(f"{f['detail']}{extra} {_cite(f)}")
    for f in _by(facts, "outbound_payload_changed"):
        parts.append(f"{f['detail']} {_cite(f)}")
    for f in _by(facts, "outbound_call_added"):
        verb = f["data"].get("method_hint") or ""
        parts.append(f"`{f['symbol']}` calls {verb + ' ' if verb else ''}{f['data'].get('route') or f['data']['target']} {_cite(f)}")
    for f in (_by(facts, "caller_contract_gap") + _by(facts, "caller_updated_in_pr") + _by(facts, "call_target_resolved") + _by(facts, "call_target_missing") + _by(facts, "provided_by_open_pr")
              + _by(facts, "overlapping_open_pr") + _by(facts, "secret_mismatch")):
        parts.append(f"{f['detail']} {_cite(f)}")
    for f in _by(facts, "config_read_added")[:3]:
        parts.append(f"{f['detail']} {_cite(f)}")
    changed = ", ".join(f"`{p}`" for p in changed_paths[:5])
    summary = f"PR #{number} ({title}) changes {changed}. " + ("; ".join(parts[:6]) + "." if parts else "No API, call or configuration change was detected in the changed source.")
    sem = []
    for f in _by(facts, "validation_added") + _by(facts, "error_path_added"):
        sem.append(f"{f['detail']} {_cite(f)}")
    fmt = _by(facts, "formatting_only")
    if fmt:
        sem.append(f"{fmt[0]['detail']} {_cite(fmt[0])}")
    for f in _by(facts, "symbol_added") + _by(facts, "symbol_removed") + _by(facts, "symbol_modified"):
        sem.append(f"{f['detail']} in `{PurePosixPath(f['file']).name}` {_cite(f)}")
    semantic = ("; ".join(sem[:10]) + ".") if sem else summary
    return summary, semantic


def categories_from_facts(facts: list[dict]) -> list[str]:
    cats = []
    kinds = {f["kind"] for f in facts}
    if kinds & {"endpoint_added", "endpoint_removed", "endpoint_modified"}:
        cats.append("API contract")
    if kinds & {"outbound_call_added", "call_target_resolved", "call_target_missing"}:
        cats.append("Cross-service integration")
    if kinds & {"validation_added", "error_path_added", "status_code_added", "unhandled_exception", "exception_handler_removed"}:
        cats.append("Validation and error handling")
    if kinds & {"config_read_added", "config_read_removed"}:
        cats.append("Configuration")
    if kinds & {"secret_mismatch", "hardcoded_secret_removed"}:
        cats.append("Security")
    if kinds == {"formatting_only"} or kinds <= {"formatting_only", "import_added", "import_removed", "non_source_change"}:
        cats.append("Formatting/non-functional")
    return cats


def tests_from_facts(facts: list[dict]) -> list[str]:
    tests: list[str] = []
    errors_by_symbol = defaultdict(list)
    for f in _by(facts, "error_path_added") + _by(facts, "validation_added") + _by(facts, "status_code_added"):
        errors_by_symbol[f.get("symbol")].append(f)
    for f in _by(facts, "endpoint_added"):
        d = f["data"]
        req = ", ".join(d.get("request_fields") or []) or "no request body"
        resp = ", ".join([x for x in (d.get("response_fields") or []) if x.lower() not in ("error", "errors")][:6])
        tests.append(f"{d['method']} {d['path']}: send a valid request with {req} and assert HTTP 200 with response fields {resp or 'as implemented'} {_cite(f)}.")
    for f in _by(facts, "endpoint_modified"):
        d = f["data"]
        checks = []
        for vc in d.get("value_changes", []):
            checks.append(f"the value '{vc['to']}' (was '{vc['from']}')")
        if d.get("response_fields_added"):
            checks.append("new field(s) " + ", ".join(d["response_fields_added"]))
        if d.get("response_fields_removed"):
            checks.append("that removed field(s) " + ", ".join(d["response_fields_removed"]) + " no longer break consumers")
        if d.get("status_codes_added"):
            checks.append("status code(s) " + ", ".join(d["status_codes_added"]))
        if not checks:
            resp = ", ".join([x for x in (d.get("response_fields") or []) if x.lower() not in ("error", "errors")][:6])
            checks.append(f"response fields {resp}" if resp else "the changed behaviour")
        tests.append(f"{d['method']} {d['path']}: regression test asserting {'; '.join(checks)} {_cite(f)}.")
    error_facts = _by(facts, "error_path_added")
    for f in _by(facts, "validation_added"):
        # The exception thrown inside this guard's block (nearest following error path in the same symbol).
        following = [e for e in error_facts if e.get("symbol") == f.get("symbol") and e.get("line") and f.get("line") and 0 <= e["line"] - f["line"] <= 6]
        status = _status(min(following, key=lambda e: e["line"])) if following else None
        if status is None:
            following_st = [e for e in _by(facts, "status_code_added") if e.get("symbol") == f.get("symbol") and e.get("line") and f.get("line") and 0 <= e["line"] - f["line"] <= 6]
            status = _status(following_st[0]) if following_st else None
        tests.append(f"`{f['symbol']}`: trigger the guard `{f['data']['condition'].strip()[:120]}` and assert it is rejected" + (f" with HTTP {status}" if status else "") + f" {_cite(f)}.")
    for f in _by(facts, "error_path_added"):
        if f["data"].get("message"):
            st = _status(f)
            tests.append(f"`{f['symbol']}`: cover the path that raises {f['data']['exception']} (\"{f['data']['message']}\")" + (f" and assert HTTP {st}" if st else "") + f" {_cite(f)}.")
    for f in _by(facts, "status_code_added"):
        if f["file"].endswith((".js", ".ts", ".jsx", ".tsx", ".py")):
            tests.append(f"`{f['symbol']}`: assert the HTTP {f['data']['status']} branch with an input that reaches it {_cite(f)}.")
    for f in _by(facts, "outbound_call_added"):
        route = f["data"].get("route") or f["data"]["target"]
        tests.append(f"Contract test `{f['symbol']}` → {f['data'].get('method_hint') or ''} {route}: stub the provider with its real response shape and assert the fields `{f['symbol']}` reads {_cite(f)}.".replace("  ", " "))
    for f in _by(facts, "unguarded_outbound_call"):
        tests.append(f"Failure test `{f['symbol']}`: make {f['data']['route']} return 503 and time out; assert the caller's status and message are intentional (currently HTTP 500) {_cite(f)}.")
    for f in _by(facts, "outbound_payload_changed"):
        tests.append(f"Contract test `{f['symbol']}` → {f['data'].get('route') or f['data']['target']}: assert the provider accepts the request with {', '.join(f['data']['keys_added']) or 'the changed payload'} {_cite(f)}.")
    for f in _by(facts, "caller_contract_gap"):
        tests.append(f"Contract test {f['file']} → {f['data']['route']}: the request currently omits `{f['data']['field']}`; assert the provider's response and update the caller {_cite(f)}.")
    for f in _by(facts, "caller_updated_in_pr"):
        tests.append(f"End-to-end test through {f['file']} → {f['data']['route']} with `{f['data']['field']}` set, deploying both changed services together {_cite(f)}.")
    for f in _by(facts, "provided_by_open_pr"):
        tests.append(f"Integration test `{f['symbol']}` → {f['data']['route']} with PR #{f['data']['other_pr']} ({f['data']['other_file']}) deployed together {_cite(f)}.")
    for f in _by(facts, "call_target_missing"):
        tests.append(f"Integration test `{f['symbol']}` against an environment where {f['data']['route']} is deployed; on the current target branch it does not exist {_cite(f)}.")
    for f in _by(facts, "config_read_added"):
        if f["data"].get("default"):
            tests.append(f"Configuration test: with `{f['data']['key']}` unset the code falls back to `{f['data']['default']}`; assert behaviour in an environment where that default is wrong {_cite(f)}.")
        else:
            tests.append(f"Configuration test: run with `{f['data']['key']}` unset and assert a clear failure rather than undefined behaviour {_cite(f)}.")
    for f in _by(facts, "secret_mismatch"):
        tests.append(f"Auth round-trip in `{PurePosixPath(f['file']).name}`: obtain a token from the changed sign path, then call a route protected by jwt.verify and assert it is accepted {_cite(f)}.")
    for f in _by(facts, "endpoint_removed"):
        tests.append(f"Search consumers of {f['data']['method']} {f['data']['path']} and run their integration tests; the route no longer exists {_cite(f)}.")
    return list(dict.fromkeys(tests))


def risk_signals_from_facts(facts: list[dict]) -> list[str]:
    out = []
    for f in facts:
        if f["kind"] in ("caller_contract_gap", "call_target_missing", "provided_by_open_pr", "overlapping_open_pr", "secret_mismatch", "unhandled_exception", "endpoint_removed", "exception_handler_removed",
                         "unguarded_outbound_call", "no_timeout_configured", "symbol_removed"):
            out.append(f"{f['detail']} {_cite(f)}")
        elif f["kind"] == "hardcoded_secret_removed":
            out.append(f"{f['detail']}; every environment must now provide the replacement configuration {_cite(f)}")
        elif f["kind"] == "outbound_call_added":
            out.append(f"New runtime dependency: `{f['symbol']}` → {f['data'].get('route') or f['data']['target']} {_cite(f)}")
        elif f["kind"] == "config_read_added":
            out.append(f"{f['detail']} — must be set correctly per environment {_cite(f)}")
    return out


def open_questions_from_facts(facts: list[dict]) -> list[str]:
    q = []
    for f in _by(facts, "caller_contract_gap"):
        q.append(f"Who updates {f['file']} to send `{f['data']['field']}` to {f['data']['route']}, and must it deploy first? {_cite(f)}")
    for f in _by(facts, "overlapping_open_pr"):
        q.append(f"Which of this PR and PR #{f['data']['other_pr']} should own {f['data']['method']} {f['data']['path']}? {_cite(f)}")
    provided = {f["data"]["route"] for f in _by(facts, "provided_by_open_pr")}
    for f in [x for x in _by(facts, "call_target_missing") if x["data"]["route"] not in provided]:
        q.append(f"Which PR/release provides {f['data']['route']} and will it deploy before `{f['symbol']}`? {_cite(f)}")
    for f in _by(facts, "secret_mismatch"):
        q.append(f"Should jwt.verify read the same secret source as jwt.sign in {PurePosixPath(f['file']).name}? {_cite(f)}")
    for f in _by(facts, "error_path_added"):
        if _status(f) == "500" and "verification" in (f["data"].get("message") or "").lower():
            q.append(f"Is HTTP 500 intended for \"{f['data']['message']}\", or should it be a 4xx/409 the client can act on? {_cite(f)}")
    for f in _by(facts, "unguarded_outbound_call"):
        q.append(f"What should `{f['symbol']}` return when {f['data']['route']} is unavailable? {_cite(f)}")
    return q


def build_fact_based_output(*, number: int, title: str, facts: list[dict], changed_paths: list[str],
                            path_components: dict[str, object], reason: str) -> ChangeIntelligenceOutput:
    summary, semantic = summary_from_facts(number, title, facts, changed_paths)
    affected = []
    seen = set()
    for path, comp in path_components.items():
        if comp is None or comp.name in seen:
            continue
        seen.add(comp.name)
        cited = [f for f in facts if f["file"] == path][:3]
        affected.append(AffectedComponentFinding(component_name=comp.name, confidence=0.9,
                                                 reason=f"Changed file {path} " + ("; ".join(f["detail"] for f in cited) if cited else "is located in this component")))
    for f in _by(facts, "call_target_resolved"):
        name = f["data"]["provider_component"]
        if name not in seen:
            seen.add(name)
            affected.append(AffectedComponentFinding(component_name=name, confidence=0.8,
                                                     reason=f"Provides {f['data']['route']} called by `{f['symbol']}` {_cite(f)}"))
    impacts = []
    for f in _by(facts, "endpoint_added") + _by(facts, "endpoint_modified") + _by(facts, "endpoint_removed"):
        comp = path_components.get(f["file"])
        impacts.append(PotentialImpact(component_name=comp.name if comp else f["file"], impact_type="API behavior",
                                       explanation=f"{f['detail']} {_cite(f)}"))
    for f in _by(facts, "provided_by_open_pr") + _by(facts, "overlapping_open_pr"):
        impacts.append(PotentialImpact(component_name=f"PR #{f['data']['other_pr']}", impact_type="Cross-PR dependency",
                                       explanation=f"{f['detail']} {_cite(f)}"))
    for f in _by(facts, "call_target_resolved") + _by(facts, "call_target_missing"):
        impacts.append(PotentialImpact(component_name=f["data"].get("provider_component") or f["data"]["route"], impact_type="Cross-service dependency",
                                       explanation=f"{f['detail']} {_cite(f)}"))
    for f in _by(facts, "secret_mismatch"):
        comp = path_components.get(f["file"])
        impacts.append(PotentialImpact(component_name=comp.name if comp else f["file"], impact_type="Authentication",
                                       explanation=f"{f['detail']} {_cite(f)}"))
    kinds = {f.get("data", {}).get("analysis_kind") for f in facts}
    confidence = 0.8 if "python_ast" in kinds and "lexical_candidate" not in kinds else 0.7
    if not facts:
        confidence = 0.4
    return ChangeIntelligenceOutput(
        summary=summary, semantic_change=semantic, change_categories=categories_from_facts(facts),
        affected_components=affected, potential_impacts=impacts, risk_signals=risk_signals_from_facts(facts),
        test_recommendations=tests_from_facts(facts), open_questions=open_questions_from_facts(facts),
        confidence=confidence,
        limitations=[f"Deterministic PR-fact analysis ({reason}); every statement is derived from this PR's diff and base/head sources. "
                     "Non-Python facts are lexical candidates, not compiler-verified."],
    )


def ground_output(result: ChangeIntelligenceOutput, *, number: int, title: str, facts: list[dict], changed_paths: list[str]) -> tuple[ChangeIntelligenceOutput, dict]:
    """Remove statements that cite nothing from this PR; backfill from facts."""
    tokens = fact_tokens(facts, changed_paths)
    report = {"dropped": {}, "replaced": []}
    if not is_grounded(result.summary, tokens):
        result.summary = summary_from_facts(number, title, facts, changed_paths)[0]
        report["replaced"].append("summary")
    if not is_grounded(result.semantic_change, tokens):
        result.semantic_change = summary_from_facts(number, title, facts, changed_paths)[1]
        report["replaced"].append("semantic_change")
    for name in ("test_recommendations", "risk_signals", "open_questions"):
        kept, dropped = ground_items(list(getattr(result, name)), tokens)
        if dropped:
            report["dropped"][name] = dropped
        setattr(result, name, kept)
    kept_impacts = [i for i in result.potential_impacts if is_grounded(f"{i.component_name} {i.explanation}", tokens)]
    if len(kept_impacts) != len(result.potential_impacts):
        report["dropped"]["potential_impacts"] = [i.explanation for i in result.potential_impacts if i not in kept_impacts]
    result.potential_impacts = kept_impacts
    # Use fact-derived text only when the model returned no grounded items in a section.
    if not result.test_recommendations:
        result.test_recommendations = tests_from_facts(facts)
        if result.test_recommendations:
            report["replaced"].append("test_recommendations")
    if not result.risk_signals:
        result.risk_signals = risk_signals_from_facts(facts)
        if result.risk_signals:
            report["replaced"].append("risk_signals")
    if not result.potential_impacts:
        result.potential_impacts = build_fact_based_output(number=number, title=title, facts=facts, changed_paths=changed_paths,
                                                           path_components={}, reason="backfill").potential_impacts
    dropped_total = sum(len(v) for v in report["dropped"].values())
    if dropped_total or report["replaced"]:
        result.limitations.append(
            f"PR grounding removed {dropped_total} model statement(s) that did not reference this PR's files, symbols, endpoints or configuration"
            + (f" and replaced: {', '.join(report['replaced'])}" if report["replaced"] else "") + ".")
    return result, report
