"""Runtime-verified topology: derive service-to-service calls from ingested trace spans.

Two independent signals are used:
* client spans carrying ``peer.service`` (caller service → callee service),
* parent/child span links across services (parent span's service → child span's service).

Services are mapped to Digital Twin components by normalized name. Observations are stored in
``graph_runtime_observations``; documented/static edges that are observed become ``runtime_verified``,
and observed calls without a static edge are added as ``CALLS_RUNTIME`` edges.
"""
from __future__ import annotations

import re
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.digital_twin import Component
from app.models.phase9_10 import TelemetrySignal


def _norm(name: str) -> str:
    n = re.sub(r"[^a-z0-9]", "", (name or "").lower())
    for suffix in ("service", "svc", "api", "app"):
        if n.endswith(suffix) and len(n) > len(suffix):
            n = n[: -len(suffix)]
    return n


def derive_runtime_topology(db: Session, application_id: str) -> dict:
    from app.services.dependency_graph import get_application_graph, record_runtime_observations

    spans = db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id,
                                                     TelemetrySignal.signal_type == "trace")).all()
    components = db.scalars(select(Component).where(Component.application_id == application_id)).all()
    by_norm = {}
    for c in components:
        by_norm.setdefault(_norm(c.name), c)
    span_service = {(s.attributes or {}).get("span_id"): s.service for s in spans if (s.attributes or {}).get("span_id")}
    calls = defaultdict(lambda: {"count": 0, "errors": 0, "routes": set(), "trace_id": "", "first": None, "last": None})
    for s in spans:
        attrs = s.attributes or {}
        pairs = []
        if attrs.get("peer.service"):
            pairs.append((s.service, attrs["peer.service"]))
        parent_service = span_service.get(attrs.get("parent_span_id"))
        if parent_service and parent_service != s.service and not attrs.get("peer.service"):
            pairs.append((parent_service, s.service))
        for src, dst in pairs:
            if src == dst:
                continue
            row = calls[(src, dst)]
            row["count"] += 1
            row["errors"] += 1 if s.severity == "error" else 0
            if attrs.get("http.route"):
                row["routes"].add(f"{attrs.get('http.method', '')} {attrs['http.route']}".strip())
            row["trace_id"] = attrs.get("trace_id") or row["trace_id"]
            ts = s.observed_at.isoformat() if s.observed_at else ""
            row["first"] = min(filter(None, [row["first"], ts])) if row["first"] else ts
            row["last"] = max(filter(None, [row["last"], ts])) if row["last"] else ts
    observations, unmapped = [], set()
    for (src, dst), row in calls.items():
        a, b = by_norm.get(_norm(src)), by_norm.get(_norm(dst))
        if not a:
            unmapped.add(src)
        if not b:
            unmapped.add(dst)
        if a and b:
            observations.append({"source_component_id": a.id, "target_component_id": b.id, "count": row["count"], "errors": row["errors"],
                                 "routes": sorted(row["routes"]), "trace_id": row["trace_id"], "first_seen": row["first"] or "", "last_seen": row["last"] or "",
                                 "source": a.name, "target": b.name})
    if observations:
        record_runtime_observations(application_id, observations)
    return {**runtime_report(application_id), "spans_analyzed": len(spans), "observed_calls": len(observations), "unmapped_services": sorted(unmapped)}


def runtime_report(application_id: str) -> dict:
    from app.services.dependency_graph import get_application_graph

    graph = get_application_graph(application_id)
    names = {n["id"]: n["name"] for n in graph["nodes"]}
    def row(e):
        return {"source": names.get(e["source"], e["source"]), "target": names.get(e["target"], e["target"]), "label": e["label"],
                "discovery_method": e["discovery_method"], "runtime": e.get("runtime")}
    verified = [row(e) for e in graph["edges"] if e.get("runtime_verified") and e["discovery_method"] != "runtime_trace"]
    runtime_only = [row(e) for e in graph["edges"] if e["discovery_method"] == "runtime_trace"]
    unobserved = [row(e) for e in graph["edges"] if not e.get("runtime_verified")]
    return {"verified_static_edges": verified, "runtime_only_edges": runtime_only, "static_edges_not_observed": unobserved,
            "summary": f"{len(verified)} static edge(s) confirmed at runtime, {len(runtime_only)} runtime-only call(s), "
                       f"{len(unobserved)} static edge(s) not yet observed."}
