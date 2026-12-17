"""Traces and error signatures, explained by the model.

* Traces: recent slow and failing traces from the stored spans; "explain" sends one trace's hops (service, route, status,
  duration, timing, parent) to the model, which says where the time went and where an error started, citing span refs.
* Error signatures: error logs and failing routes are grouped into patterns by the checks (numbers and ids removed);
  patterns new since the latest release are flagged; the model labels the top patterns and suggests a likely cause.
  It is asked again only when the set of patterns changes.
"""
from __future__ import annotations

import re
import threading
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.phase9_10 import DeploymentRecord, TelemetrySignal
from app.services.observability import _is_server, _route, _status, _utc

_sig_cache: dict[tuple, dict] = {}
_lock = threading.Lock()


# --------------------------------------------------------------------------- traces
def list_traces(db: Session, application_id: str, window_minutes: int = 60, limit: int = 12) -> list[dict]:
    since = datetime.now(timezone.utc) - timedelta(minutes=max(5, min(window_minutes, 1440)))
    spans = db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "trace",
                                                     TelemetrySignal.observed_at >= since).order_by(desc(TelemetrySignal.observed_at)).limit(20000)).all()
    by: dict[str, list] = defaultdict(list)
    for s in spans:
        tid = s.attributes.get("trace_id")
        if tid:
            by[tid].append(s)
    rows = []
    for tid, ss in by.items():
        ids = {s.attributes.get("span_id") for s in ss}
        roots = [s for s in ss if not s.attributes.get("parent_span_id") or s.attributes.get("parent_span_id") not in ids]
        root = max(roots or ss, key=lambda s: float(s.attributes.get("duration_ms") or 0))
        errors = sum(1 for s in ss if _status(s.attributes) >= 500)
        rows.append({"trace_id": tid, "root": f"{root.service} {_route(root.attributes, root.message)}", "spans": len(ss),
                     "services": len({s.service for s in ss}), "duration_ms": float(root.attributes.get("duration_ms") or 0),
                     "errors": errors, "status": _status(root.attributes), "at": min(_utc(s.observed_at) for s in ss)})
    slow = sorted(rows, key=lambda r: -r["duration_ms"])[:limit // 2]
    failing = sorted((r for r in rows if r["errors"]), key=lambda r: (-r["errors"], -r["spans"]))[:limit // 2]
    seen, out = set(), []
    for r in failing + slow:
        if r["trace_id"] not in seen:
            seen.add(r["trace_id"])
            out.append({**r, "kind": "failing" if r["errors"] else "slow"})
    return out


def trace_spans(db: Session, application_id: str, trace_id: str) -> list[dict]:
    if not re.fullmatch(r"[0-9a-fA-F]{8,64}", trace_id or ""):
        raise ValueError("Invalid trace id.")
    rows = db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "trace",
                                                    TelemetrySignal.message.like(f"%({trace_id}/%")).order_by(TelemetrySignal.observed_at).limit(300)).all()
    if not rows:
        raise LookupError("Trace not found (it may be older than the stored telemetry).")
    t0 = min(_utc(r.observed_at) for r in rows)
    ref = {r.attributes.get("span_id"): f"P{i + 1}" for i, r in enumerate(rows)}
    out = []
    for i, r in enumerate(rows):
        a = r.attributes
        out.append({"ref": f"P{i + 1}", "parent": ref.get(a.get("parent_span_id")), "service": r.service,
                    "kind": "server" if _is_server(a) else "client", "name": _route(a, r.message), "peer": a.get("peer.service"),
                    "status": _status(a), "duration_ms": a.get("duration_ms"),
                    "start_ms": round((_utc(r.observed_at) - t0).total_seconds() * 1000, 1)})
    return out


TRACE_SYSTEM = """Explain one distributed trace to an engineer. FACTS hold its spans (ref, parent ref, service, server/client,
route or call, peer service, HTTP status, duration ms, start offset ms). Say where the time went (the span that dominates the
duration, excluding time spent waiting on its children) and, if anything failed, where the error STARTED versus where it
only propagated to callers. Cite span refs like P3."""
TRACE_SCHEMA = """{"headline": "<=14 words",
 "points": ["2-5 points, hop by hop where it matters, citing span refs"],
 "bottleneck": {"span": "<ref>", "service": "<service>", "why": "<=20 words"} | null,
 "error_origin": {"span": "<ref>", "service": "<service>", "why": "<=20 words"} | null}"""


def explain_trace(db: Session, application_id: str, trace_id: str) -> dict:
    from app.ai import ops_ai
    from app.services.ai_runs import progress
    spans = trace_spans(db, application_id, trace_id)
    progress("AI explains the trace", f"{len(spans)} spans")
    facts = {"trace_id": trace_id, "spans": spans[:120]}
    answer, meta = ops_ai.ask(TRACE_SYSTEM, facts, purpose="explain trace", schema=TRACE_SCHEMA, required=("points",))
    out = {"trace_id": trace_id, "spans": spans, "decided_by": "rules", "meta": meta}
    # checks' own reading, always available: slowest self time and deepest failing span
    child_time = defaultdict(float)
    for s in spans:
        if s["parent"]:
            child_time[s["parent"]] += float(s["duration_ms"] or 0)
    selfs = sorted(spans, key=lambda s: -(float(s["duration_ms"] or 0) - child_time[s["ref"]]))
    failing = [s for s in spans if s["status"] >= 500]
    parents_failing = {s["parent"] for s in failing}
    origin = next((s for s in reversed(failing) if s["ref"] not in parents_failing), None)
    out["rules"] = {"bottleneck": selfs[0]["ref"] if selfs else None, "error_origin": origin["ref"] if origin else None}
    if not answer:
        out["note"] = meta.get("reason")
        return out
    refs = {s["ref"]: s for s in spans}

    def checked(item):
        if not isinstance(item, dict) or item.get("span") not in refs:
            return None
        return {"span": item["span"], "service": refs[item["span"]]["service"], "why": ops_ai.clip_words(item.get("why"), 20)}
    points = [p for p in ops_ai.bullets(answer.get("points"), 5) if not re.findall(r"\bP\d+\b", p) or set(re.findall(r"\bP\d+\b", p)) <= set(refs)]
    out.update({"decided_by": "ai", "headline": ops_ai.clip_words(answer.get("headline"), ops_ai.TITLE_WORDS), "points": points,
                "bottleneck": checked(answer.get("bottleneck")), "error_origin": checked(answer.get("error_origin"))})
    if failing and not out["error_origin"]:
        out["error_origin"] = {"span": origin["ref"], "service": origin["service"], "why": "deepest failing span (ChangeRadar's checks)"} if origin else None
    return out


# --------------------------------------------------------------------------- error signatures
def signature(text: str) -> str:
    t = re.sub(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", "<uuid>", text or "", flags=re.I)
    t = re.sub(r"\b[0-9a-f]{12,}\b", "<id>", t, flags=re.I)
    t = re.sub(r"\b\d+(\.\d+)?\b", "N", t)
    t = re.sub(r"'[^']{0,80}'|\"[^\"]{0,80}\"", "<v>", t)
    return re.sub(r"\s+", " ", t).strip()[:220]


SIG_SYSTEM = """Label error patterns from production logs and traces. FACTS hold patterns (with counts, services, first/last
seen, whether they are new since the latest release) and recent releases. For each pattern give a short label, what it means
in plain words, and the likely cause; name a release only if the pattern started after it and fits the services it shipped."""
SIG_SCHEMA = """{"patterns": [{"id": "<E1...>", "label": "<=8 words", "meaning": "<=20 words", "likely_cause": "<=20 words",
  "related_release": "<version from FACTS or null>"}]}"""


def error_signatures(db: Session, application_id: str, window_minutes: int = 60) -> dict:
    from app.ai import ops_ai
    from app.core.config import settings
    now = datetime.now(timezone.utc)
    since = now - timedelta(minutes=max(5, min(window_minutes, 1440)))
    release = db.scalar(select(DeploymentRecord).where(DeploymentRecord.application_id == application_id,
                                                       DeploymentRecord.started_at >= now - timedelta(hours=24))
                        .order_by(desc(DeploymentRecord.started_at)).limit(1))
    groups: dict[str, dict] = {}

    def add(svc, text, at):
        key = signature(text)
        g = groups.setdefault(key, {"signature": key, "count": 0, "services": set(), "first_seen": at, "last_seen": at, "sample": text[:240]})
        g["count"] += 1; g["services"].add(svc)
        g["first_seen"], g["last_seen"] = min(g["first_seen"], at), max(g["last_seen"], at)
    for l in db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "log",
                                                      TelemetrySignal.severity.in_(["error", "critical"]), TelemetrySignal.observed_at >= since).limit(5000)):
        add(l.service, l.message, _utc(l.observed_at))
    for s in db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "trace",
                                                      TelemetrySignal.severity.in_(["error", "critical"]), TelemetrySignal.observed_at >= since).limit(5000)):
        if _is_server(s.attributes) and _status(s.attributes) >= 500:
            add(s.service, f"{_route(s.attributes, s.message)} -> HTTP {_status(s.attributes)}", _utc(s.observed_at))
    before = set()
    if release:
        start = _utc(release.started_at)
        for l in db.scalars(select(TelemetrySignal.message).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "log",
                                                                  TelemetrySignal.severity.in_(["error", "critical"]),
                                                                  TelemetrySignal.observed_at >= start - timedelta(hours=6),
                                                                  TelemetrySignal.observed_at < start).limit(5000)):
            before.add(signature(l))
    rows = sorted(groups.values(), key=lambda g: -g["count"])[:25]
    for i, g in enumerate(rows):
        g["id"] = f"E{i + 1}"
        g["services"] = sorted(g["services"])
        g["new_since_release"] = bool(release and g["first_seen"] >= _utc(release.started_at) and g["signature"] not in before)
    base = {"window_minutes": window_minutes, "release": {"version": release.version, "started_at": release.started_at} if release else None,
            "patterns": rows, "decided_by": "rules"}
    if not rows or not settings.ops_ai_enabled:
        return base
    top = sorted(rows, key=lambda g: (not g["new_since_release"], -g["count"]))[:10]
    key = (application_id, tuple(sorted(g["signature"] for g in top)))
    with _lock:
        hit = _sig_cache.get(key)
    if hit is None:
        facts = {"patterns": [{"id": g["id"], "pattern": g["signature"], "count": g["count"], "services": g["services"],
                               "new_since_release": g["new_since_release"], "first_seen_minutes_ago": round((now - g["first_seen"]).total_seconds() / 60)} for g in top],
                 "releases": [{"version": d.version, "services": (d.metadata_json or {}).get("services") or [],
                               "minutes_ago": round((now - _utc(d.started_at)).total_seconds() / 60)}
                              for d in db.scalars(select(DeploymentRecord).where(DeploymentRecord.application_id == application_id)
                                                  .order_by(desc(DeploymentRecord.started_at)).limit(3))]}
        answer, meta = ops_ai.ask(SIG_SYSTEM, facts, purpose="error signatures", schema=SIG_SCHEMA, required=("patterns",))
        versions = {r["version"] for r in facts["releases"]}
        labels = {}
        for p in (answer or {}).get("patterns") or []:
            if isinstance(p, dict) and p.get("id"):
                labels[p["id"]] = {"label": ops_ai.clip_words(p.get("label"), 8), "meaning": ops_ai.clip_words(p.get("meaning"), 20),
                                   "likely_cause": ops_ai.clip_words(p.get("likely_cause"), 20),
                                   "related_release": p.get("related_release") if p.get("related_release") in versions else None}
        hit = {"labels": {g["signature"]: labels[g["id"]] for g in top if g["id"] in labels}, "meta": meta}
        if answer:
            with _lock:
                if len(_sig_cache) > 200:
                    _sig_cache.clear()
                _sig_cache[key] = hit
    for g in rows:
        if g["signature"] in hit["labels"]:
            g["ai"] = hit["labels"][g["signature"]]
    return {**base, "decided_by": "ai" if hit["labels"] else "rules", "meta": hit["meta"]}
