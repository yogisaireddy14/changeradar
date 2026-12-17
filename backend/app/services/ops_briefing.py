"""AI briefing for the Observability page: the model reads the live health picture, including the traces between
services, and says what is going on, which services are suspect, where errors travel along call paths, and what to do.

Token use is bounded: the briefing is regenerated only when the health picture changes (services changing state, error
rates moving between bands, new deployments, incidents or failing call paths), and at most every
OBSERVABILITY_BRIEFING_MIN_SECONDS. Looking at the page again, or the page refreshing, reuses it.
"""
from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from app.core.config import settings

_last: dict[tuple, dict] = {}
_lock = threading.Lock()

SYSTEM = """You are the on-call SRE reading an application's live telemetry. FACTS hold, for the chosen window: per-service
rate, server-error %, p95 latency and SLO status; the worst routes; call paths between services from distributed traces
(caller -> callee, with error % and latency); anomalies; recent error messages; recent deployments with their verdicts; open
incidents. Decide the overall state and explain it.
- critical: customer-facing failure or several services breaching; degraded: a service clearly failing or breaching SLO;
  watch: early signs (small error rates, latency creeping, budget burning); healthy: nothing meaningful.
- Use the call paths to tell where errors START and where they only propagate (a caller failing because its callee fails).
- Tie problems to recent deployments only when timing and services fit.
- Few requests means weak evidence; say so."""

SCHEMA = """{"status": "healthy" | "watch" | "degraded" | "critical",
 "headline": "<=14 words",
 "points": ["2-6 points: overall state, the main problems, where they start, links to deployments/incidents"],
 "suspects": [{"service": "<service in FACTS>", "why": "<=20 words", "evidence": "<exact quote from FACTS>"}],
 "trace_findings": [{"path": "<caller> -> <callee>", "finding": "<=25 words: origin or propagation of errors / latency", "evidence": "<exact quote from FACTS>"}],
 "actions": ["<=4 short next steps"]}"""


def _band(v, bands):
    v = float(v or 0)
    return next((i for i, b in enumerate(bands) if v < b), len(bands))


ERR_BANDS = (0.1, 0.5, 1, 2, 5, 10, 25)
LAT_BANDS = (50, 100, 200, 400, 800, 1600)


def _facts(ov: dict) -> dict:
    now = datetime.now(timezone.utc)
    rank = {"breaching": 0, "at_risk": 1, "healthy": 2}
    services = sorted(ov["services"], key=lambda s: (rank.get(s["status"], 3), -(s["error_rate"] or 0), -(s["rpm"] or 0)))
    paths = sorted(ov.get("calls") or [], key=lambda c: (-(c["error_rate"] or 0), -(c["requests"] or 0)))
    seen, errors = set(), []
    for e in (ov.get("logs") or {}).get("recent_errors") or []:
        key = (e["service"], e["message"][:120])
        if key not in seen:
            seen.add(key)
            errors.append({"service": e["service"], "message": e["message"][:200]})

    def ago(t):
        try:
            t = t if isinstance(t, datetime) else datetime.fromisoformat(str(t))
            t = t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t
            return round((now - t).total_seconds() / 60)
        except Exception:
            return None
    t = ov["totals"]
    return {"window_minutes": ov["window_minutes"], "slo": ov.get("slo"),
            "totals": {k: t.get(k) for k in ("requests", "rpm", "error_rate", "p95_ms", "availability", "open_incidents")},
            "services": [{"service": s["service"], "status": s["status"], "rpm": s["rpm"], "error_rate": s["error_rate"],
                          "p95_ms": s["p95_ms"], "error_budget_left": s["error_budget_remaining"], "codes": s.get("error_codes")}
                         for s in services[:14]],
            "worst_routes": [{"service": r["service"], "route": r["route"], "requests": r["requests"], "error_rate": r["error_rate"],
                              "p95_ms": r["p95_ms"]} for r in (ov.get("routes") or []) if r["error_rate"] or (r["p95_ms"] or 0) > 300][:8],
            "call_paths": [{"path": f"{c['source']} -> {c['target']}", "requests": c["requests"], "error_rate": c["error_rate"],
                            "p95_ms": c["p95_ms"]} for c in paths[:12]],
            "anomalies": ov.get("anomalies") or [],
            "recent_errors": errors[:8],
            "deployments": [{"version": d["version"], "status": d["status"], "verdict": d["verdict"], "minutes_ago": ago(d["started_at"])}
                            for d in (ov.get("deployments") or [])[:5]],
            "open_incidents": ov["totals"].get("open_incidents", 0),
            "receiving_data": (ov.get("freshness") or {}).get("receiving")}


def _fingerprint(ov: dict) -> tuple:
    return (tuple((s["service"], s["status"], _band(s["error_rate"], ERR_BANDS), _band(s["p95_ms"], LAT_BANDS)) for s in ov["services"]),
            tuple((c["source"], c["target"], _band(c["error_rate"], ERR_BANDS)) for c in (ov.get("calls") or []) if c["error_rate"]),
            tuple((d["id"], d["verdict"]) for d in (ov.get("deployments") or [])[:5]),
            ov["totals"].get("open_incidents"), tuple(a["metric"] for a in ov.get("anomalies") or []))


def _rules(ov: dict) -> dict:
    breaching = [s["service"] for s in ov["services"] if s["status"] == "breaching"]
    at_risk = [s["service"] for s in ov["services"] if s["status"] == "at_risk"]
    status = "degraded" if breaching else ("watch" if at_risk or ov.get("anomalies") else "healthy")
    return {"status": status, "breaching": breaching, "at_risk": at_risk}


def briefing(db, application_id: str, window_minutes: int = 60, refresh: bool = False) -> dict:
    from app.ai import ops_ai
    from app.services.observability import overview
    ov = overview(db, application_id, window_minutes)
    rules = _rules(ov)
    base = {"application_id": application_id, "window_minutes": ov["window_minutes"], "rules": rules}
    if not ov["totals"].get("requests"):
        return {**base, "status": "no_data", "decided_by": "rules", "headline": None, "points": [],
                "note": "No traces in this window yet."}
    fp = _fingerprint(ov)
    key = (application_id, ov["window_minutes"])
    now = time.time()
    with _lock:
        last = _last.get(key)
    if last and last["fp"] == fp and not refresh:
        return {**last["result"], "fresh": True}
    floor = 30 if refresh else settings.observability_briefing_min_seconds
    if last and now - last["at"] < floor:
        return {**last["result"], "fresh": False, "next_update_in": int(floor - (now - last["at"]))}
    if not settings.ops_ai_enabled:
        return {**base, "status": rules["status"], "decided_by": "rules", "points": [], "note": "AI briefing is turned off (OPS_AI_ENABLED=false)."}
    facts = _facts(ov)
    answer, meta = ops_ai.ask(SYSTEM, facts, purpose="observability briefing", schema=SCHEMA, required=("status", "points"))
    if not answer:
        result = {**base, "status": rules["status"], "decided_by": "rules", "points": [], "note": meta.get("reason"), "meta": meta,
                  "generated_at": datetime.now(timezone.utc).isoformat()}
    else:
        text = ops_ai.compact(facts)
        known = {s["service"] for s in ov["services"]}
        suspects, trace, unproven = [], [], []
        for s in (answer.get("suspects") or [])[:5]:
            if isinstance(s, dict):
                item = {"service": s.get("service"), "why": ops_ai.clip_words(s.get("why"), 20), "evidence": str(s.get("evidence") or "")[:200]}
                (suspects if s.get("service") in known and ops_ai.proven(s.get("evidence"), text) else unproven).append(item)
        for f in (answer.get("trace_findings") or [])[:5]:
            if isinstance(f, dict):
                item = {"path": str(f.get("path") or "")[:120], "finding": ops_ai.clip_words(f.get("finding"), 25), "evidence": str(f.get("evidence") or "")[:200]}
                (trace if ops_ai.proven(f.get("evidence"), text) else unproven).append(item)
        status = str(answer.get("status") or "").lower()
        status = status if status in ("healthy", "watch", "degraded", "critical") else rules["status"]
        notes = []
        if rules["breaching"] and status == "healthy":
            notes.append(f"Safety limit: {', '.join(rules['breaching'])} breach the SLO, so the state is at least 'watch'.")
            status = "watch"
        result = {**base, "status": status, "decided_by": "ai", "headline": ops_ai.clip_words(answer.get("headline"), ops_ai.TITLE_WORDS),
                  "points": ops_ai.bullets(answer.get("points"), 6), "suspects": suspects, "trace_findings": trace, "unproven": unproven,
                  "actions": ops_ai.bullets(answer.get("actions"), 4), "safety_notes": notes, "meta": meta,
                  "generated_at": datetime.now(timezone.utc).isoformat()}
    with _lock:
        _last[key] = {"fp": fp, "at": now, "result": result}
    return {**result, "fresh": True}


def reset() -> None:
    with _lock:
        _last.clear()
