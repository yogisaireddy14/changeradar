"""Incident management and self-healing (Phase 11).

Lifecycle: open → acknowledged → investigating → mitigated → resolved (every transition is a timeline event).

* ``detect``      — scans recent server spans per service against the preceding baseline (5xx rate, 4xx surge,
                    p95 latency) and failed downstream calls; opens or updates one incident per service.
* ``classify``    — deployment_regression / api_contract_break / dependency_failure / latency_degradation /
                    error_rate_spike / configuration, from the evidence (not from the title).
* ``investigate`` — collects evidence (failing routes, downstream calls, deployment in the window, the deployed PR's
                    facts, similar incidents in knowledge), builds hypotheses and validates each against the evidence
                    (supported / contradicted / inconclusive).
* ``remediate``   — proposes typed remediations: rollback to the last healthy deployment, code patch + regression
                    test for a confirmed PR fact, configuration fix. Execution (corrective branch + tests) only after
                    a human approves; nothing is pushed or deployed.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.application import ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.phase9_10 import DeploymentRecord, IncidentRecord, RemediationProposal, TelemetrySignal
from app.models.phase10_12 import IncidentEvent
from app.services.observability import CONTRACT_CODES, _is_server, _route, _status, _utc, red

STATUSES = ("open", "acknowledged", "investigating", "mitigated", "resolved")
SEVERITIES = ("SEV1", "SEV2", "SEV3", "SEV4")


def event(db: Session, incident: IncidentRecord, kind: str, message: str, actor: str = "system", data: dict | None = None) -> None:
    db.add(IncidentEvent(incident_id=incident.id, organization_id=incident.organization_id, kind=kind, message=message, actor=actor, data=data or {}))


def _sev(error_rate: float, requests: int, critical_app: bool) -> str:
    if error_rate >= 50 and requests >= 20:
        return "SEV1"
    if error_rate >= 20 or (critical_app and error_rate >= 10):
        return "SEV2"
    if error_rate >= 5:
        return "SEV3"
    return "SEV4"


# --------------------------------------------------------------------------- detection
def detect(db: Session, application_id: str, window_minutes: int = 15) -> dict:
    from app.services.ai_runs import progress
    progress("Compare recent traffic with baseline", f"last {window_minutes} min vs previous {window_minutes * 4} min")
    now = datetime.now(timezone.utc)
    start = now - timedelta(minutes=window_minutes)
    base_start = start - timedelta(minutes=window_minutes * 4)
    spans = db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "trace",
                                                     TelemetrySignal.observed_at >= base_start,
                                                     TelemetrySignal.observed_at <= now)
                              .order_by(TelemetrySignal.observed_at)).all()
    recent, base = defaultdict(list), defaultdict(list)
    downstream = defaultdict(list)
    for s in spans:
        bucket = recent if _utc(s.observed_at) >= start else base
        if _is_server(s.attributes):
            bucket[s.service].append(s)
        elif _utc(s.observed_at) >= start and s.attributes.get("peer.service"):
            downstream[(s.service, s.attributes["peer.service"])].append(s)
    from app.models.application import Application
    app = db.get(Application, application_id)
    critical = bool(app and app.criticality.lower() in ("high", "critical"))
    opened, updated, findings, new_items = [], [], [], []
    open_incidents = list(db.scalars(select(IncidentRecord).where(IncidentRecord.application_id == application_id,
                                                                  IncidentRecord.status.notin_(["resolved", "closed"]))
                                     .order_by(desc(IncidentRecord.created_at))))
    for svc, rows in recent.items():
        m, b = red(rows, window_minutes), red(base.get(svc, []), window_minutes * 4)
        reasons = []
        if m["errors"] >= 3 and m["error_rate"] >= max(b["error_rate"] + 2, b["error_rate"] * 2):
            reasons.append(f"5xx rate {b['error_rate']}% → {m['error_rate']}%")
        if m["contract_errors"] >= 3 and m["contract_error_rate"] >= b["contract_error_rate"] + 10:
            codes = ", ".join(f"{c}×{n}" for c, n in m["error_codes"].items() if int(c) in CONTRACT_CODES)
            reasons.append(f"rejected requests (4xx {codes}) {b['contract_error_rate']}% → {m['contract_error_rate']}%")
        if b["p95_ms"] and m["p95_ms"] and m["requests"] >= 5 and m["p95_ms"] > max(b["p95_ms"] * 2, b["p95_ms"] + 200):
            reasons.append(f"p95 latency {b['p95_ms']} ms → {m['p95_ms']} ms")
        if not reasons:
            continue
        findings.append({"service": svc, "reasons": reasons, "recent": m, "baseline": b})
        failing = defaultdict(int)
        for r in rows:
            if _status(r.attributes) >= 400:
                failing[f"{_route(r.attributes, r.message)} → {_status(r.attributes)}"] += 1
        ev = [{"type": "symptom", "service": svc, "detail": "; ".join(reasons), "recent": m, "baseline": b},
              *[{"type": "failing_route", "service": svc, "detail": k, "count": v} for k, v in sorted(failing.items(), key=lambda x: -x[1])[:5]]]
        for (src, dst), calls in downstream.items():
            if src == svc:
                dm = red(calls, window_minutes)
                bad = sum(1 for c in calls if _status(c.attributes) >= 400 or _status(c.attributes) == 0)
                if bad:
                    codes = defaultdict(int)
                    for c in calls:
                        codes[_status(c.attributes)] += 1
                    ev.append({"type": "downstream_call", "service": svc, "peer": dst, "detail": f"{svc} → {dst}: {bad}/{dm['requests']} calls failed "
                               f"(status {dict(codes)})", "statuses": dict(codes)})
        incident = next((i for i in open_incidents if svc in _impacted(i)), None)
        severity = _sev(max(m["error_rate"], m["contract_error_rate"]), m["requests"], critical)
        if incident:
            last = next((e for e in reversed(incident.evidence or []) if e.get("type") == "symptom" and e.get("service") == svc), None)
            incident.last_seen_at = now
            incident.severity = min(incident.severity, severity) if incident.severity in SEVERITIES else severity
            # continuous detection runs every few minutes: record new evidence only when the symptoms change
            if not last or last.get("detail") != ev[0]["detail"]:
                incident.evidence = (incident.evidence or [])[-40:] + ev
                event(db, incident, "evidence", f"Detection updated: {svc}: {'; '.join(reasons)}")
            updated.append(incident.id)
            continue
        new_items.append({"service": svc, "reasons": reasons, "recent": m, "baseline": b, "evidence": ev, "severity": severity,
                          "rows": rows})
    if new_items:
        progress("Group services that fail together", f"{len(new_items)} newly failing service(s)")
        recent_open = [i for i in open_incidents if now - _utc(i.last_seen_at or i.created_at) <= timedelta(minutes=30)]
        groups = group_findings(db, application_id, new_items, recent_open, downstream, window_minutes)
        by_svc = {x["service"]: x for x in new_items}
        for g in groups:
            items = [by_svc[s_] for s_ in g["services"]]
            ev = [e for x in items for e in x["evidence"]]
            severity = min(x["severity"] for x in items)
            target = next((i for i in recent_open if i.id == g.get("attach_to")), None)
            if target:
                target.impacted_components = (target.impacted_components or []) + [{"component_name": x["service"]} for x in items]
                target.evidence = (target.evidence or [])[-40:] + ev + [{"type": "grouping", "detail": g["reason"], "decided_by": g["decided_by"]}]
                target.severity = min(target.severity, severity) if target.severity in SEVERITIES else severity
                target.last_seen_at = now
                event(db, target, "evidence", f"Also affects {', '.join(g['services'])}: {g['reason']} ({'AI' if g['decided_by'] == 'ai' else 'rules'})")
                updated.append(target.id)
                continue
            first = items[0]
            if len(items) == 1:
                title = f"{first['service']}: {first['reasons'][0]}"
            else:
                title = f"{len(items)} services failing together: {', '.join(x['service'] for x in items[:4])}{'…' if len(items) > 4 else ''}"
            incident = IncidentRecord(application_id=application_id, title=title[:240], severity=severity, status="open",
                                      summary=f"{'; '.join(x['service'] + ': ' + '; '.join(x['reasons']) for x in items)} (last {window_minutes} minutes).",
                                      root_cause_hypothesis="", impacted_components=[{"component_name": x["service"]} for x in items],
                                      evidence=ev + ([{"type": "grouping", "detail": g["reason"], "decided_by": g["decided_by"]}] if len(items) > 1 else []),
                                      source_signal_ids=[r.id for x in items for r in x["rows"][-20:]][-50:],
                                      first_seen_at=min(_utc(r.observed_at) for x in items for r in x["rows"]), last_seen_at=now)
            db.add(incident); db.flush()
            event(db, incident, "status", f"Incident opened automatically ({severity}): {title}"
                  + (f" — grouped: {g['reason']} ({'AI' if g['decided_by'] == 'ai' else 'rules'})" if len(items) > 1 else ""))
            opened.append(incident.id)
    db.commit()
    for iid in opened:
        try:
            investigate(db, iid)
        except Exception as exc:  # investigation is best effort right after detection
            db.rollback()
            inc = db.get(IncidentRecord, iid)
            event(db, inc, "note", f"Automatic investigation failed: {type(exc).__name__}")
            db.commit()
    return {"opened": opened, "updated": updated, "findings": findings}


# --------------------------------------------------------------------------- grouping
GROUP_SYSTEM = """Several services started failing at about the same time. Decide which failures share one cause and belong in
one incident, so on-call gets one incident per problem. FACTS hold each newly failing service with its symptoms, the failing
calls between services from the traces, recent deployments, and incidents already open.
- Group services when the traces connect them (one calls / sends events to the other) or the same recent deployment explains them.
- Attach a group to an open incident when it is the same problem (same deployment, connected services, same time).
- Keep unrelated failures separate. Every newly failing service must appear in exactly one group."""
GROUP_SCHEMA = """{"groups": [{"services": ["<newly failing service>"], "attach_to": "<open incident ref like I1, or null>",
  "reason": "<=20 words", "evidence": "<exact quote from FACTS supporting the grouping>"}]}"""


def _rule_groups(new_items, recent_open, downstream, deployments) -> list[dict]:
    """Without a model: services connected by failing calls, or neighbours of the same recent deployment, form one group."""
    names = [x["service"] for x in new_items]
    parent = {n: n for n in names}

    def find(a):
        while parent[a] != a:
            a = parent[a]
        return a
    edges = [(a, b) for (a, b), calls in downstream.items() if any(_status(c.attributes) >= 500 or _status(c.attributes) == 0 for c in calls)]
    deployed = {s_ for d in deployments for s_ in (d.metadata_json or {}).get("services") or []}
    for a, b in edges:
        if a in parent and b in parent:
            parent[find(a)] = find(b)
    hub = [n for n in names if n in deployed or any((a in deployed and b == n) or (b in deployed and a == n) for a, b in edges)]
    for n in hub[1:]:
        parent[find(n)] = find(hub[0])
    groups: dict[str, list] = defaultdict(list)
    for n in names:
        groups[find(n)].append(n)
    out = []
    for members in groups.values():
        target = next((i for i in recent_open if (_impacted(i) & set(members)) or any(
            (a in members and b in _impacted(i)) or (b in members and a in _impacted(i)) for a, b in edges)), None)
        out.append({"services": members, "attach_to": target.id if target else None, "decided_by": "rules",
                    "reason": "connected by failing calls or the same recent deployment" if len(members) > 1 or target else "single service"})
    return out


def group_findings(db: Session, application_id: str, new_items: list[dict], recent_open: list, downstream: dict, window_minutes: int) -> list[dict]:
    now = datetime.now(timezone.utc)
    deployments = [d for d in db.scalars(select(DeploymentRecord).where(DeploymentRecord.application_id == application_id)
                                         .order_by(desc(DeploymentRecord.started_at)).limit(10)).all()
                   if now - _utc(d.started_at) <= timedelta(hours=2)]
    rules = _rule_groups(new_items, recent_open, downstream, deployments)
    if len(new_items) < 2 and not recent_open:
        return rules
    if not settings.ops_ai_enabled:
        return rules
    from app.ai import ops_ai
    refs = {f"I{i + 1}": inc for i, inc in enumerate(recent_open[:5])}
    names = {x["service"] for x in new_items}
    calls = []
    for (a, b), cs in downstream.items():
        bad = sum(1 for c in cs if _status(c.attributes) >= 500 or _status(c.attributes) == 0)
        if bad and (a in names or b in names):
            calls.append(f"{a} -> {b}: {bad}/{len(cs)} calls failed")
    facts = {"newly_failing": [{"service": x["service"], "symptoms": x["reasons"], "requests": x["recent"]["requests"]} for x in new_items],
             "failing_calls": calls[:15],
             "recent_deployments": [{"version": d.version, "services": (d.metadata_json or {}).get("services") or [],
                                     "minutes_ago": round((now - _utc(d.started_at)).total_seconds() / 60)} for d in deployments[:4]],
             "open_incidents": [{"ref": r, "title": i.title, "services": sorted(_impacted(i))} for r, i in refs.items()]}
    answer, meta = ops_ai.ask(GROUP_SYSTEM, facts, purpose="incident grouping", schema=GROUP_SCHEMA, required=("groups",))
    if not answer:
        return rules
    text = ops_ai.compact(facts)
    seen, out = set(), []
    for g in answer.get("groups") or []:
        if not isinstance(g, dict):
            continue
        members = [s_ for s_ in (g.get("services") or []) if s_ in names and s_ not in seen]
        if not members:
            continue
        if len(members) > 1 or g.get("attach_to"):
            if not ops_ai.proven(g.get("evidence"), text):
                continue  # grouping claim without evidence: those services fall back to the rules below
        seen.update(members)
        target = refs.get(str(g.get("attach_to") or ""))
        out.append({"services": members, "attach_to": target.id if target else None, "decided_by": "ai",
                    "reason": ops_ai.clip_words(g.get("reason"), 20) or "same cause", "evidence": str(g.get("evidence") or "")[:200]})
    rest = [x for x in new_items if x["service"] not in seen]
    if rest:
        out += _rule_groups(rest, recent_open, downstream, deployments)
    return out


# --------------------------------------------------------------------------- investigation
def _deployment_in_window(db: Session, incident: IncidentRecord) -> DeploymentRecord | None:
    first = _utc(incident.first_seen_at)
    rows = db.scalars(select(DeploymentRecord).where(DeploymentRecord.application_id == incident.application_id)
                      .order_by(desc(DeploymentRecord.started_at)).limit(20)).all()
    return next((d for d in rows if first - timedelta(hours=2) <= _utc(d.started_at) <= first + timedelta(minutes=5)), None)


def _facts(analysis: ChangeIntelligenceAnalysis | None) -> list[dict]:
    return [e for e in (analysis.evidence or []) if e.get("type") == "pr_fact"] if analysis else []


def classify(incident: IncidentRecord, deployment, facts: list[dict]) -> str:
    ev = incident.evidence or []
    text = " ".join(str(e.get("detail", "")) for e in ev).lower()
    contract_facts = [f for f in facts if f["kind"] in ("caller_contract_gap", "validation_added", "endpoint_removed", "status_code_added", "outbound_payload_changed")]
    downstream_4xx = any(e["type"] == "downstream_call" and any(400 <= int(k) < 500 for k in e.get("statuses", {})) for e in ev)
    if deployment and contract_facts and (downstream_4xx or "4xx" in text or "→ 400" in text or "→ 422" in text):
        return "api_contract_break"
    if deployment:
        return "deployment_regression"
    if any(e["type"] == "downstream_call" for e in ev):
        return "dependency_failure"
    if "latency" in text:
        return "latency_degradation"
    if any(w in text for w in ("config", "secret", "env", "credential")):
        return "configuration"
    return "error_rate_spike"


def investigate(db: Session, incident_id: str, actor: str = "system") -> dict:
    incident = db.get(IncidentRecord, incident_id)
    if incident is None:
        raise LookupError("Incident not found.")
    from app.services.ai_runs import progress, progress_detail
    progress("Correlate with deployments and PRs")
    deployment = _deployment_in_window(db, incident)
    analysis = None
    if deployment:
        incident.deployment_id = deployment.id
        if deployment.change_analysis_id:
            analysis = db.get(ChangeIntelligenceAnalysis, deployment.change_analysis_id)
    if analysis is None and incident.change_analysis_id:
        analysis = db.get(ChangeIntelligenceAnalysis, incident.change_analysis_id)
    if analysis:
        incident.change_analysis_id = analysis.id
    facts = _facts(analysis)
    progress_detail((f"deployment {deployment.version}" if deployment else "no deployment in window")
                    + (f", PR #{analysis.external_number} ({len(facts)} facts)" if analysis else ""))
    progress("Collect evidence (telemetry, PR facts, similar incidents)")
    ev = [e for e in incident.evidence or [] if e.get("type") not in ("deployment", "pr_fact", "similar_incident")]
    if deployment:
        ev.append({"type": "deployment", "deployment_id": deployment.id, "detail": f"{deployment.version} to {deployment.environment} "
                   f"started {deployment.started_at:%H:%M:%S}, {(_first_error(db, incident) - _utc(deployment.started_at)).total_seconds() / 60:.1f} min before first error"})
    useful = [x for x in facts if not (x["kind"] == "status_code_added" and not str((x.get("data") or {}).get("status", "")).startswith(("4", "5")))]
    for f in useful[:10]:
        ev.append({"type": "pr_fact", "fact": f.get("id"), "kind": f["kind"], "file": f.get("file"), "detail": f.get("detail", "")[:300],
                   "data": f.get("data", {})})
    try:
        from app.services.knowledge_service import hybrid_search
        for hit in hybrid_search(db, incident.summary + " " + " ".join(str(e.get("detail", "")) for e in ev[:5]),
                                 application_id=incident.application_id, top_k=3, source_types=["incident", "runbook"]):
            ev.append({"type": "similar_incident", "document_id": hit["document_id"], "detail": f"{hit.get('title')}: {hit['text'][:220]}"})
    except Exception:
        pass
    incident.evidence = ev
    incident.classification = classify(incident, deployment, facts)
    progress_detail(f"{len(ev)} evidence items; classified as {incident.classification}")
    progress("Form root-cause hypotheses and validate against evidence")

    # ---- hypotheses, each validated against the evidence
    hyps = []
    failing = [e for e in ev if e["type"] == "failing_route"]
    downstream = [e for e in ev if e["type"] == "downstream_call"]
    if deployment:
        pre = [e for e in ev if e["type"] == "symptom" and (e.get("baseline") or {}).get("error_rate", 0) > 1]
        hyps.append({"id": "H-deploy", "statement": f"Deployment {deployment.version} introduced the regression",
                     "supporting": [next(e["detail"] for e in ev if e["type"] == "deployment")],
                     "contradicting": [f"errors already present before the deployment ({pre[0]['baseline']['error_rate']}% baseline)"] if pre else [],
                     "confidence": 0.6 if not pre else 0.3})
    for f in facts:
        data = f.get("data") or {}
        if f["kind"] == "caller_contract_gap":
            route, field = data.get("route", ""), data.get("field", "")
            sup = [d["detail"] for d in downstream if route and any(400 <= int(k) < 500 for k in d.get("statuses", {}))]
            sup += [e["detail"] for e in failing if e["detail"].split(" → ")[-1] in ("400", "422", "502")]
            hyps.append({"id": f"H-{f.get('id') or 'contract'}", "statement": f"{f['file']} calls {route} without `{field}`, which the deployed provider now requires",
                         "supporting": sup[:4] + [f"PR fact: {f.get('detail', '')[:200]}"], "contradicting": [] if sup else ["no failing calls to the route observed"],
                         "confidence": 0.9 if sup else 0.4, "fact": f, "remediation": "patch"})
        elif f["kind"] in ("secret_mismatch", "config_read_added", "hardcoded_secret_removed"):
            hyps.append({"id": f"H-{f.get('id') or f['kind']}", "statement": f"Configuration change in {f['file']}: {f.get('detail', '')[:160]}",
                         "supporting": [f"PR fact: {f.get('detail', '')[:200]}"], "contradicting": [], "confidence": 0.5, "fact": f,
                         "remediation": "patch" if f["kind"] == "secret_mismatch" else "config"})
    for d in downstream:
        if not any(d["peer"] in h["statement"] for h in hyps):
            hyps.append({"id": f"H-dep-{d['peer']}", "statement": f"Downstream dependency {d['peer']} is failing", "supporting": [d["detail"]],
                         "contradicting": [], "confidence": 0.5})
    if not hyps:
        hyps.append({"id": "H-unknown", "statement": "Cause not established from the available evidence", "supporting": [s["detail"] for s in ev[:2]],
                     "contradicting": [], "confidence": 0.2})
    for h in hyps:
        h["status"] = "supported" if h["supporting"] and not h["contradicting"] and h["confidence"] >= 0.6 else (
            "contradicted" if h["contradicting"] and not h["supporting"] else "inconclusive")
    hyps.sort(key=lambda h: -h["confidence"])
    incident.hypotheses = [{k: v for k, v in h.items() if k != "fact"} | ({"fact_id": h["fact"].get("id"), "fact_kind": h["fact"]["kind"]} if h.get("fact") else {}) for h in hyps]
    top = hyps[0]
    incident.root_cause_hypothesis = f"{top['statement']} ({top['status']}, confidence {top['confidence']})"
    if incident.status in ("open", "acknowledged"):
        incident.status = "investigating"
        event(db, incident, "status", "Investigation started", actor)
    event(db, incident, "hypothesis", f"Classified as {incident.classification}; leading hypothesis: {incident.root_cause_hypothesis}", actor)
    progress_detail(f"{len(hyps)} hypotheses; leading: {top['statement'][:120]} ({top['status']})")
    progress("Propose remediations (rollback, patch + regression test)")
    _propose(db, incident, deployment, analysis, hyps)
    db.commit()  # commit before the model call so no database write is held while waiting for it
    done = False
    if settings.ops_ai_enabled:
        progress("AI investigation: read errors, traces, deployments and PR facts; decide the root cause")
        done = ai_investigate(db, incident, hyps, actor)
    if not done:
        explain(db, incident, actor)  # no AI verdict: the model (if any) still explains the rules' hypotheses
    sync_tasks(db, incident)
    return incident_detail(db, incident.id)


# --------------------------------------------------------------------------- AI investigation
CATEGORIES = ("deployment_regression", "api_contract_break", "dependency_failure", "latency_degradation", "configuration",
              "capacity", "error_rate_spike")
AI_SYSTEM = """You investigate a production incident. FACTS hold the symptoms ChangeRadar detected, failing routes, failing
calls between services (from traces), error log messages, the deployments shortly before it (with the PR each shipped and
what that PR's analysis predicted), facts extracted from the PR diff, ChangeRadar's rule-based hypotheses and similar past
incidents. Decide the most likely root cause.
- Prefer the explanation that the error messages and failing calls directly support, and that fits the timing.
- A deployment is the culprit only if it came before the first errors and its services or the PR's changes plausibly explain
  the failing services (they are deployed, or call / are called by a deployed service, or the error message names what the PR changed).
- If several deployments are candidates, pick the one the evidence points at, not simply the latest.
- If the evidence is not enough, say the cause is unknown and what to check."""
AI_SCHEMA = """{"root_cause": "<=30 words",
 "category": "deployment_regression" | "api_contract_break" | "dependency_failure" | "latency_degradation" | "configuration" | "capacity" | "error_rate_spike",
 "culprit": {"kind": "deployment" | "dependency" | "configuration" | "capacity" | "unknown",
             "deployment_version": "<version from FACTS or null>", "service": "<service or null>", "pr": <number or null>},
 "points": ["3-6 points for the on-call engineer: what is happening, why, how sure, what to do"],
 "evidence": [{"claim": "<=20 words", "quote": "<exact quote from FACTS>"}],
 "actions": [{"action": "rollback" | "revert_pr" | "fix_forward" | "config" | "scale" | "monitor" | "investigate", "target": "<service or version>", "why": "<=20 words"}],
 "matches_rule_hypothesis": "<hypothesis id from FACTS or none>"}"""


def _impacted(incident: IncidentRecord) -> set[str]:
    names = [c.get("component_name") or c.get("name") if isinstance(c, dict) else c for c in (incident.impacted_components or [])]
    return {n for n in names if isinstance(n, str)} | {e.get("service") for e in (incident.evidence or []) if isinstance(e.get("service"), str)}


def _first_error(db: Session, incident: IncidentRecord) -> datetime:
    """The incident's window starts before the first failure: the first real error of the impacted services."""
    first, last = _utc(incident.first_seen_at), _utc(incident.last_seen_at or incident.first_seen_at)
    errs = db.scalars(select(TelemetrySignal.observed_at).where(TelemetrySignal.application_id == incident.application_id,
                                                                 TelemetrySignal.service.in_(_impacted(incident) or {"-"}),
                                                                 TelemetrySignal.severity.in_(["error", "critical"]),
                                                                 TelemetrySignal.observed_at >= first - timedelta(minutes=2),
                                                                 TelemetrySignal.observed_at <= last + timedelta(minutes=1))
                      .order_by(TelemetrySignal.observed_at).limit(1)).all()
    return _utc(errs[0]) if errs else first


def _evidence_pack(db: Session, incident: IncidentRecord, hyps: list[dict]) -> tuple[dict, dict]:
    from collections import Counter
    first, last = _utc(incident.first_seen_at), _utc(incident.last_seen_at or incident.first_seen_at)
    ev = incident.evidence or []
    impacted = _impacted(incident)
    first = _first_error(db, incident)
    deps = db.scalars(select(DeploymentRecord).where(DeploymentRecord.application_id == incident.application_id)
                      .order_by(desc(DeploymentRecord.started_at)).limit(30)).all()
    candidates = [d for d in deps if first - timedelta(minutes=90) <= _utc(d.started_at) <= first + timedelta(minutes=5)][:3]
    by_version = {}
    dep_facts = []
    for d in candidates:
        a = db.get(ChangeIntelligenceAnalysis, d.change_analysis_id) if d.change_analysis_id else None
        verdict = next((e.get("verdict") for e in (a.evidence or []) if e.get("type") == "ai_verdict"), None) if a else None
        change = db.get(ChangeRecord, a.change_record_id) if a and getattr(a, "change_record_id", None) else None
        by_version[d.version] = d
        dep_facts.append({"version": d.version, "services": sorted((d.metadata_json or {}).get("services") or []),
                          "minutes_before_first_error": round((first - _utc(d.started_at)).total_seconds() / 60, 1),
                          "status": d.status, "release_verdict": d.verdict,
                          "rollback_of": (d.metadata_json or {}).get("rollback_of"),
                          "pr": a.external_number if a else None, "pr_title": (change.title[:140] if change else None),
                          "pr_predicted_impact": [f"{b.get('service')}: {b.get('impact')}" for b in ((verdict or {}).get("blast_radius") or [])
                                                  if isinstance(b, dict) and b.get("impact") in ("breaks", "degraded")][:8],
                          "pr_facts": [f"{f.get('kind')}: {str(f.get('detail', ''))[:160]}" for f in _facts(a)[:6]]})
    logs = db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == incident.application_id, TelemetrySignal.signal_type == "log",
                                                    TelemetrySignal.severity.in_(["error", "critical"]),
                                                    TelemetrySignal.observed_at >= first - timedelta(minutes=10),
                                                    TelemetrySignal.observed_at <= last + timedelta(minutes=1)).limit(2000)).all()
    import re as _re
    counts = Counter((l.service, _re.sub(r"\b\d{3,}\b", "N", l.message[:220])) for l in logs if not impacted or l.service in impacted)
    pack = {"incident": {"title": incident.title, "severity": incident.severity, "first_error_at": first.isoformat(timespec="seconds"),
                         "impacted": sorted(x for x in impacted if x)},
            "symptoms": [e.get("detail") for e in ev if e.get("type") == "symptom"][-4:],
            "failing_routes": [e.get("detail") for e in ev if e.get("type") == "failing_route"][:6],
            "failing_calls": [e.get("detail") for e in ev if e.get("type") == "downstream_call"][:6],
            "error_logs": [{"service": s_, "message": m, "count": n} for (s_, m), n in counts.most_common(8)],
            "deployments_before": dep_facts,
            "rule_hypotheses": [{"id": h.get("id"), "statement": h.get("statement"), "status": h.get("status"), "confidence": h.get("confidence")} for h in hyps[:5]],
            "similar_incidents": [str(e.get("detail", ""))[:150] for e in ev if e.get("type") == "similar_incident"][:3]}
    return pack, by_version


def ai_investigate(db: Session, incident: IncidentRecord, hyps: list[dict], actor: str = "system") -> bool:
    """One model investigation per evidence pack; proof-checked; decides the root cause when its evidence holds up."""
    from app.ai import ops_ai
    from app.services.ai_runs import progress_detail
    pack, by_version = _evidence_pack(db, incident, hyps)
    answer, meta = ops_ai.ask(AI_SYSTEM, pack, purpose="incident investigation", schema=AI_SCHEMA,
                              required=("root_cause", "points", "evidence"))
    if not answer:
        progress_detail(f"AI investigation unavailable: {meta.get('reason')}")
        incident.evidence = [e for e in (incident.evidence or []) if e.get("type") != "ai_investigation"] + [
            {"type": "ai_investigation", "decided": False, "reason": meta.get("reason"), "meta": meta}]
        db.commit()
        return False
    text = ops_ai.compact(pack)
    claims = [c for c in (answer.get("evidence") or []) if isinstance(c, dict)][:5]
    proven = [{"claim": ops_ai.clip_words(c.get("claim"), 20), "quote": str(c.get("quote", ""))[:200]} for c in claims if ops_ai.proven(c.get("quote"), text)]
    unproven = [{"claim": ops_ai.clip_words(c.get("claim"), 20), "quote": str(c.get("quote", ""))[:200]} for c in claims if not ops_ai.proven(c.get("quote"), text)]
    culprit = answer.get("culprit") if isinstance(answer.get("culprit"), dict) else {}
    known = set(pack["incident"]["impacted"]) | {s_ for d in pack["deployments_before"] for s_ in d["services"]} | {l["service"] for l in pack["error_logs"]}
    version_ok = culprit.get("kind") != "deployment" or culprit.get("deployment_version") in by_version
    service_ok = not culprit.get("service") or culprit.get("service") in known
    ratio = len(proven) / len(claims) if claims else 0.0
    top = hyps[0] if hyps else {}
    agrees = answer.get("matches_rule_hypothesis") not in (None, "", "none") and answer.get("matches_rule_hypothesis") in {h.get("id") for h in hyps}
    confidence = round(min(0.95, 0.2 + 0.5 * ratio + (0.15 if version_ok and service_ok and culprit.get("kind") not in (None, "unknown") else 0)
                           + (0.1 if agrees else 0)), 2)
    decided = ratio >= 0.5 and version_ok and service_ok
    points = ops_ai.bullets(answer.get("points"), 6)
    actions = [{"action": a.get("action"), "target": str(a.get("target") or "")[:80], "why": ops_ai.clip_words(a.get("why"), 20)}
               for a in (answer.get("actions") or [])[:4] if isinstance(a, dict)]
    item = {"type": "ai_investigation", "decided": decided, "root_cause": ops_ai.clip_words(answer.get("root_cause"), 30),
            "category": answer.get("category") if answer.get("category") in CATEGORIES else None, "culprit": culprit,
            "points": points, "evidence": proven, "unproven": unproven, "actions": actions, "confidence": confidence,
            "agrees_with_rules": agrees, "rules_top": top.get("statement"), "meta": meta,
            "note": None if decided else "The AI's evidence did not hold up against the telemetry, so ChangeRadar's checks keep the root cause."}
    incident.evidence = [e for e in (incident.evidence or []) if e.get("type") not in ("ai_investigation", "ai_explanation")] + [item]
    incident.summary = ops_ai.as_text(points)
    if decided:
        incident.root_cause_hypothesis = f"{item['root_cause']} (AI investigation, confidence {confidence})"
        if item["category"]:
            incident.classification = item["category"]
        d = by_version.get(culprit.get("deployment_version"))
        if d and d.id != incident.deployment_id:  # the AI picked a different deployment than the time-window rule, with evidence
            incident.deployment_id = d.id
            incident.change_analysis_id = d.change_analysis_id or incident.change_analysis_id
    event(db, incident, "hypothesis", f"AI investigation ({meta.get('model')}): {item['root_cause']}"
          + ("" if decided else " - not proven, rules keep the root cause"), actor)
    progress_detail(f"{'decided' if decided else 'not proven'}: {item['root_cause'][:140]} (confidence {confidence})")
    db.commit()
    return True


def explain(db: Session, incident: IncidentRecord, actor: str = "system") -> dict:
    """Model-written explanation of the investigation for people (rules rank the hypotheses; the model explains them)."""
    from app.services.ai_runs import progress, progress_detail
    from app.services.ai_writer import byline, write
    progress("Explain the investigation in plain words")
    data = {"title": incident.title, "severity": incident.severity, "classification": incident.classification, "status": incident.status,
            "impacted_components": incident.impacted_components, "detection_summary": incident.summary,
            "hypotheses": [{k: h.get(k) for k in ("statement", "status", "confidence", "supporting", "contradicting", "remediation")} for h in (incident.hypotheses or [])[:5]],
            "evidence": [{k: e.get(k) for k in ("type", "service", "metric", "value", "baseline", "detail", "text") if k in e} for e in (incident.evidence or [])[:20] if isinstance(e, dict)]}
    result = write("incident investigation", data, {
        "explanation": "For the on-call engineer, 3-6 short points: what is happening, which service and change most likely caused it (the leading "
                       "hypothesis and how strong the evidence is), and what to do next."}, purpose="explain incident")
    note = byline(result, "explanation")
    progress_detail(note)
    text = result["sections"].get("explanation")
    if text:
        incident.evidence = [e for e in (incident.evidence or []) if not (isinstance(e, dict) and e.get("type") == "ai_explanation")] + [
            {"type": "ai_explanation", "text": text, "model": result["model"], "note": note}]
        incident.summary = text
        event(db, incident, "note", f"Explanation written by {result['model']}", actor)
        db.commit()
    return {"text": text, "model": result["model"], "note": note}


def sync_tasks(db: Session, incident: IncidentRecord) -> None:
    """Keep the incident's tasks (resolve, review remediations, deploy fix) in step with its state."""
    from app.services.task_service import sync_incident
    rems = db.scalars(select(RemediationProposal).where(RemediationProposal.incident_id == incident.id)).all()
    sync_incident(db, incident, list(rems))
    try:
        from app.services.release_outcome import refresh_pending
        refresh_pending(db, incident.change_analysis_id)
    except Exception:
        db.rollback()


def _last_healthy(db: Session, incident: IncidentRecord, bad: DeploymentRecord | None) -> DeploymentRecord | None:
    rows = db.scalars(select(DeploymentRecord).where(DeploymentRecord.application_id == incident.application_id)
                      .order_by(desc(DeploymentRecord.started_at)).limit(30)).all()
    return next((d for d in rows if (not bad or (d.id != bad.id and _utc(d.started_at) < _utc(bad.started_at)))
                 and d.status.lower() in ("succeeded", "success") and d.verdict not in ("degraded", "failed")), None)


def _propose(db: Session, incident, deployment, analysis, hyps) -> None:
    existing = {r.kind for r in db.scalars(select(RemediationProposal).where(RemediationProposal.incident_id == incident.id))}
    if deployment and "rollback" not in existing:
        good = _last_healthy(db, incident, deployment)
        target = good.version if good else "the previous release"
        db.add(RemediationProposal(incident_id=incident.id, organization_id=incident.organization_id, kind="rollback",
                                   proposal=f"Roll back {deployment.version} to {target} in {deployment.environment}",
                                   rationale=f"Errors started after {deployment.version}; rollback is the fastest mitigation.",
                                   target={"deployment_id": deployment.id, "rollback_to": good.id if good else None, "version": target}))
        event(db, incident, "remediation", f"Proposed rollback to {target}")
    for h in hyps:
        fact = h.get("fact")
        if not fact or h["status"] == "contradicted" or f"patch:{fact.get('id')}" in existing:
            continue
        if h.get("remediation") == "patch" and analysis and fact["kind"] == "caller_contract_gap":
            data = fact.get("data") or {}
            try:
                patch = _contract_patch(db, analysis, fact)
            except Exception as exc:
                event(db, incident, "note", f"Patch for {fact['file']} not generated: {exc}")
                continue
            db.add(RemediationProposal(incident_id=incident.id, organization_id=incident.organization_id, kind="patch",
                                       proposal=f"Fix {fact['file']}: send `{data.get('field')}` to {data.get('route')}\n\n```diff\n{patch['diff']}```",
                                       rationale=h["statement"] + " — " + "; ".join(h["supporting"][:2]),
                                       target={"fact_id": fact.get("id"), "repository": analysis.repository, "pr": analysis.external_number,
                                               "file": fact["file"], "test_path": patch["test_path"], "marker": f"patch:{fact.get('id')}"},
                                       patch_diff=patch["diff"], test_code=patch["test_code"]))
            event(db, incident, "remediation", f"Generated patch and regression test for {fact['file']}")
        elif h.get("remediation") == "config" and "config" not in existing:
            db.add(RemediationProposal(incident_id=incident.id, organization_id=incident.organization_id, kind="config",
                                       proposal=f"Set the configuration the deployed code now reads: {fact.get('detail', '')[:200]}",
                                       rationale=h["statement"], target={"fact_id": fact.get("id")}))


def _contract_patch(db: Session, analysis: ChangeIntelligenceAnalysis, fact: dict) -> dict:
    from app.integrations.adapters.local_git import LocalGitAdapter
    from app.services.patch_generator import contract_gap_patch
    data = fact.get("data") or {}
    adapter = LocalGitAdapter(roots=settings.local_git_roots)
    snap = adapter.get_pull_request(analysis.repository, analysis.external_number, include_diff=False)
    ref = snap.source_branch
    caller = adapter.get_file_content(analysis.repository, fact["file"], ref, max_bytes=200000)
    provider = adapter.get_file_content(analysis.repository, data["provider_file"], ref, max_bytes=200000) if data.get("provider_file") else ""
    return contract_gap_patch(fact["file"], caller, data["route"], data["field"], provider)


# --------------------------------------------------------------------------- lifecycle / execution
def transition(db: Session, incident_id: str, status: str, actor: str, note: str | None = None) -> dict:
    incident = db.get(IncidentRecord, incident_id)
    if incident is None:
        raise LookupError("Incident not found.")
    if status not in STATUSES:
        raise ValueError("Unknown status.")
    current = incident.status if incident.status in STATUSES else "open"
    now = datetime.now(timezone.utc)
    if status == "acknowledged" and current in ("investigating", "mitigated"):
        # automatic investigation can start before a human acknowledges: record the acknowledgement, keep the status
        incident.acknowledged_at, incident.owner = incident.acknowledged_at or now, incident.owner or actor
        event(db, incident, "status", "Acknowledged" + (f": {note}" if note else ""), actor)
        db.commit()
        sync_tasks(db, incident)
        return incident_detail(db, incident.id)
    if STATUSES.index(status) < STATUSES.index(current) and not (status == "investigating" and current == "mitigated"):
        raise ValueError(f"Cannot move an incident from {incident.status} back to {status}.")
    incident.status = status
    if status == "acknowledged" and not incident.acknowledged_at:
        incident.acknowledged_at, incident.owner = now, incident.owner or actor
    if status == "mitigated":
        incident.mitigated_at = now
    if status == "resolved":
        incident.resolved_at = now
        incident.acknowledged_at = incident.acknowledged_at or now
        for r in db.scalars(select(RemediationProposal).where(RemediationProposal.incident_id == incident.id,
                                                              RemediationProposal.status == "pending_approval")):
            r.status = "not_needed"  # the incident is resolved; an undecided rollback/patch must not stay actionable
            event(db, incident, "remediation", f"{r.kind} remediation no longer needed (incident resolved)", actor)
    event(db, incident, "status", f"Status → {status}" + (f": {note}" if note else ""), actor)
    db.commit()
    sync_tasks(db, incident)
    if status == "resolved" and settings.ops_ai_enabled and incident.change_analysis_id:
        _lessons_in_background(incident.id, incident.organization_id)
    return incident_detail(db, incident.id)


def _lessons_in_background(incident_id: str, organization_id: str | None) -> None:
    """After resolution the model proposes lessons for future PRs (once, in the background; people approve them)."""
    from app.ai.llm_gateway import llm_status
    from app.models.phase10_12 import LearnedLesson
    if not llm_status("reasoning").get("available"):
        return
    import threading

    def work():
        from app.core.tenancy import org_context
        from app.db.session import SessionLocal
        from app.services.lessons import extract
        with SessionLocal() as db2, org_context(organization_id):
            try:
                if not db2.scalar(select(LearnedLesson.id).where(LearnedLesson.incident_id == incident_id).limit(1)):
                    extract(db2, incident_id, "ChangeRadar (on resolve)")
            except Exception:
                db2.rollback()
    threading.Thread(target=work, daemon=True).start()


def execute_remediation(db: Session, proposal_id: str, actor: str) -> dict:
    row = db.get(RemediationProposal, proposal_id)
    if row is None:
        raise LookupError("Remediation not found.")
    if row.status != "approved":
        raise PermissionError("A human must approve this remediation before it is executed.")
    incident = db.get(IncidentRecord, row.incident_id)
    if row.kind == "patch":
        from app.integrations.adapters.local_git import LocalGitAdapter
        from app.services.patch_generator import contract_gap_patch, create_corrective_branch
        analysis = db.get(ChangeIntelligenceAnalysis, incident.change_analysis_id)
        fact = next(f for f in _facts(analysis) if f.get("id") == row.target.get("fact_id"))
        patch = _contract_patch(db, analysis, fact)
        snap = LocalGitAdapter(roots=settings.local_git_roots).get_pull_request(analysis.repository, analysis.external_number, include_diff=False)
        branch = f"{settings.self_healing_branch_prefix}/incident-{incident.id[:8]}"
        files = {patch["file"]: patch["new_source"]}
        tests = []
        if patch["test_code"]:
            files[patch["test_path"]] = patch["test_code"]
            tests.append(patch["test_path"])
        result = create_corrective_branch(analysis.repository, snap.source_branch, branch, files,
                                          f"Fix {fact['file']}: send {fact['data'].get('field')} to {fact['data'].get('route')}\n\nIncident {incident.id} · generated by ChangeRadar",
                                          tests)
        row.branch_name, row.execution_result, row.status = branch, result, "executed" if all(t["passed"] for t in result["tests"]) else "tests_failed"
        event(db, incident, "remediation", f"Corrective branch {branch} created at {result['commit'][:10]}; tests "
              + ("passed" if row.status == "executed" else "FAILED") + " (not pushed)", actor, {"branch": branch, "commit": result["commit"]})
    elif row.kind == "ai_patch":
        from app.services import ai_fix
        ai_fix.execute(db, row, incident, actor)
    elif row.kind == "rollback":
        dep = db.get(DeploymentRecord, row.target.get("deployment_id"))
        row.execution_result = {"action": "recorded", "message": f"Roll back {dep.version if dep else ''} to {row.target.get('version')} using your "
                                "deployment tool; the deployment webhook will record it. ChangeRadar does not deploy."}
        row.status = "executed"
        event(db, incident, "remediation", f"Rollback to {row.target.get('version')} approved — execute it in your deployment pipeline", actor)
    else:
        row.status = "executed"
        row.execution_result = {"action": "manual"}
        event(db, incident, "remediation", f"{row.kind} remediation marked as executed", actor)
    db.commit()
    incident = db.get(IncidentRecord, row.incident_id)
    if incident is not None:
        sync_tasks(db, incident)
    return remediation_out(row)


def remediation_out(r: RemediationProposal) -> dict:
    return {"id": r.id, "kind": r.kind, "proposal": r.proposal, "rationale": r.rationale, "status": r.status, "approved_by": r.approved_by,
            "approved_at": r.approved_at, "patch_diff": r.patch_diff, "test_code": r.test_code, "branch_name": r.branch_name,
            "target": r.target, "execution_result": r.execution_result, "created_at": r.created_at}


def incident_out(i: IncidentRecord) -> dict:
    return {"id": i.id, "application_id": i.application_id, "title": i.title, "severity": i.severity, "status": i.status,
            "classification": i.classification, "summary": i.summary, "root_cause_hypothesis": i.root_cause_hypothesis,
            "owner": i.owner, "impacted_components": i.impacted_components, "deployment_id": i.deployment_id,
            "change_analysis_id": i.change_analysis_id, "ticket_ref": i.ticket_ref, "first_seen_at": i.first_seen_at,
            "last_seen_at": i.last_seen_at, "acknowledged_at": i.acknowledged_at, "mitigated_at": i.mitigated_at, "resolved_at": i.resolved_at}


def incident_detail(db: Session, incident_id: str) -> dict:
    i = db.get(IncidentRecord, incident_id)
    events = db.scalars(select(IncidentEvent).where(IncidentEvent.incident_id == i.id).order_by(IncidentEvent.created_at)).all()
    rems = db.scalars(select(RemediationProposal).where(RemediationProposal.incident_id == i.id).order_by(RemediationProposal.created_at)).all()
    from app.models.phase10_12 import GeneratedDocument
    docs = db.scalars(select(GeneratedDocument).where(GeneratedDocument.incident_id == i.id)).all()
    return {**incident_out(i), "evidence": i.evidence, "hypotheses": i.hypotheses,
            "timeline": [{"id": e.id, "kind": e.kind, "message": e.message, "actor": e.actor, "at": e.created_at} for e in events],
            "remediations": [remediation_out(r) for r in rems],
            "documents": [{"id": d.id, "title": d.title, "doc_type": d.doc_type} for d in docs]}


def stats(db: Session, application_id: str | None) -> dict:
    stmt = select(IncidentRecord)
    if application_id:
        stmt = stmt.where(IncidentRecord.application_id == application_id)
    rows = db.scalars(stmt).all()
    open_rows = [r for r in rows if r.status != "resolved"]
    by_sev = defaultdict(int)
    by_class = defaultdict(int)
    for r in open_rows:
        by_sev[r.severity] += 1
    for r in rows:
        by_class[r.classification or "unclassified"] += 1
    resolved = [r for r in rows if r.resolved_at]
    acked = [r for r in rows if r.acknowledged_at]
    mttr = sum((_utc(r.resolved_at) - _utc(r.first_seen_at)).total_seconds() for r in resolved) / len(resolved) / 60 if resolved else None
    mtta = sum((_utc(r.acknowledged_at) - _utc(r.first_seen_at)).total_seconds() for r in acked) / len(acked) / 60 if acked else None
    return {"open": len(open_rows), "total": len(rows), "by_severity": dict(by_sev), "by_classification": dict(by_class),
            "mttr_minutes": round(mttr, 1) if mttr is not None else None, "mtta_minutes": round(mtta, 1) if mtta is not None else None}


# --------------------------------------------------------------------------- continuous detection
def auto_detect_all(window_minutes: int = 15) -> dict:
    """Run detection for every application that sent traces recently (called by the background loop)."""
    from app.core.tenancy import org_context, system_context
    from app.db.session import SessionLocal
    from app.models.application import Application
    since = datetime.now(timezone.utc) - timedelta(minutes=window_minutes)
    results = {}
    with SessionLocal() as db, system_context():
        apps = db.scalars(select(TelemetrySignal.application_id).where(TelemetrySignal.signal_type == "trace",
                                                                         TelemetrySignal.observed_at >= since).distinct()).all()
        orgs = {a.id: a.organization_id for a in db.scalars(select(Application).where(Application.id.in_(apps)))}
    for app_id in apps:
        # run as the application's organization, so incidents belong to it (and are visible to its users)
        with SessionLocal() as db, org_context(orgs.get(app_id)):
            try:
                out = detect(db, app_id, window_minutes)
                results[app_id] = {"opened": len(out["opened"]), "updated": len(out["updated"])}
            except Exception as exc:  # one application's failure must not stop the others; retried next tick
                db.rollback()
                results[app_id] = {"error": f"{type(exc).__name__}: {str(exc)[:200]}"}
    return results
