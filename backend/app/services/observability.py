"""Observability for the application ChangeRadar analyses (Phase 10).

Free, standard sources only:
  * OpenTelemetry (OTLP/HTTP JSON) pushed by the application or an OpenTelemetry Collector → spans, metrics, logs
  * Prometheus: either a Prometheus server's HTTP API (``prometheus``) or direct scraping of services' ``/metrics``
    endpoints (``scrape``) when no Prometheus server exists
  * MCP: a bound ``observability.query_metrics`` tool (e.g. a Grafana/Prometheus MCP server)

``overview`` turns server spans into RED metrics (rate, errors, duration) per service and route, SLO/error budget,
time series, runtime call map, anomalies and deployment markers. All numbers are computed from stored signals.
"""
from __future__ import annotations

import math
import re
import urllib.parse
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.phase9_10 import DeploymentRecord, IncidentRecord, TelemetrySignal
from app.models.phase10_12 import ObservabilitySource
from app.services.anomaly_detection import robust_anomaly


def _utc(v: datetime) -> datetime:
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * q
    lo, hi = math.floor(k), math.ceil(k)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


def _status(attrs: dict) -> int:
    try:
        return int(float(attrs.get("http.status_code") or attrs.get("http.response.status_code") or 0))
    except (TypeError, ValueError):
        return 0


def _is_server(attrs: dict) -> bool:
    kind = attrs.get("span.kind")
    return str(kind) in ("2", "SPAN_KIND_SERVER") or (kind is None and not attrs.get("peer.service"))


def _route(attrs: dict, message: str) -> str:
    method = attrs.get("http.method") or attrs.get("http.request.method") or ""
    route = attrs.get("http.route") or attrs.get("url.path") or (message.split(" (")[0].replace("Span ", "") if message else "")
    return f"{method} {route}".strip() if method and not route.startswith(method) else route


CONTRACT_CODES = {400, 405, 406, 413, 415, 422}  # request shape rejected: what an API contract break looks like


def red(spans: list[TelemetrySignal], minutes: float) -> dict:
    durations = [float(s.attributes.get("duration_ms")) for s in spans if s.attributes.get("duration_ms") is not None]
    codes = [_status(s.attributes) for s in spans]
    total = len(spans)
    errors = sum(1 for s, c in zip(spans, codes) if c >= 500 or (c == 0 and s.severity in ("error", "critical")))
    client_errors = sum(1 for c in codes if 400 <= c < 500)
    contract_errors = sum(1 for c in codes if c in CONTRACT_CODES)
    by_code: dict[int, int] = defaultdict(int)
    for c in codes:
        if c >= 400:
            by_code[c] += 1
    return {"requests": total, "rpm": round(total / max(minutes, 1), 2), "errors": errors, "client_errors": client_errors,
            "error_rate": round(100 * errors / total, 2) if total else 0.0,
            "client_error_rate": round(100 * client_errors / total, 2) if total else 0.0,
            "contract_errors": contract_errors, "contract_error_rate": round(100 * contract_errors / total, 2) if total else 0.0,
            "error_codes": dict(sorted(by_code.items(), key=lambda kv: -kv[1])[:6]),
            "p50_ms": percentile(durations, 0.5), "p95_ms": percentile(durations, 0.95), "p99_ms": percentile(durations, 0.99)}


def _spans(db: Session, application_id: str, since: datetime, until: datetime | None = None) -> list[TelemetrySignal]:
    stmt = select(TelemetrySignal).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "trace",
                                         TelemetrySignal.observed_at >= since)
    if until:
        stmt = stmt.where(TelemetrySignal.observed_at < until)
    # A row cap silently dropped the newest failures on busy applications.
    # Metrics and SLOs must cover the complete requested time window.
    return list(db.scalars(stmt.order_by(TelemetrySignal.observed_at)))


def service_window(db: Session, application_id: str, start: datetime, end: datetime, services: set[str] | None = None) -> dict:
    spans = [s for s in _spans(db, application_id, start, end) if _is_server(s.attributes)]
    by_service: dict[str, list] = defaultdict(list)
    for s in spans:
        if services is None or s.service in services:
            by_service[s.service].append(s)
    minutes = max((end - start).total_seconds() / 60, 1)
    return {svc: red(rows, minutes) for svc, rows in by_service.items()}


def neighbours(db: Session, application_id: str, start: datetime, end: datetime, services: set[str]) -> dict[str, str]:
    """Services that call, or are called by, `services` in the traces of this window: where a change breaks."""
    out: dict[str, str] = {}
    for s in _spans(db, application_id, start, end):
        peer = s.attributes.get("peer.service")
        if not peer or _is_server(s.attributes):
            continue
        if s.service in services and peer not in services:
            out.setdefault(peer, f"called by {s.service}")
        elif peer in services and s.service not in services:
            out.setdefault(s.service, f"calls {peer}")
    return out


def overview(db: Session, application_id: str, window_minutes: int = 60) -> dict:
    from app.core.cache import cached
    return cached(("observability", application_id, window_minutes), lambda: _overview(db, application_id, window_minutes))


def _overview(db: Session, application_id: str, window_minutes: int = 60) -> dict:
    now = datetime.now(timezone.utc)
    window_minutes = max(5, min(window_minutes, 7 * 24 * 60))
    since = now - timedelta(minutes=window_minutes)
    all_spans = _spans(db, application_id, since)
    server = [s for s in all_spans if _is_server(s.attributes)]
    client = [s for s in all_spans if not _is_server(s.attributes)]
    sources = db.scalars(select(ObservabilitySource).where(ObservabilitySource.application_id == application_id)).all()
    slo_avail = sources[0].slo_availability if sources else 99.5
    slo_latency = sources[0].slo_latency_ms if sources else 500.0

    services = []
    by_service: dict[str, list] = defaultdict(list)
    for s in server:
        by_service[s.service].append(s)
    for svc, rows in sorted(by_service.items()):
        m = red(rows, window_minutes)
        availability = round(100 - m["error_rate"], 3)
        allowed_bad = (1 - slo_avail / 100) * m["requests"]
        budget_left = round(100 * (1 - (m["errors"] / allowed_bad)), 1) if allowed_bad > 0 else (100.0 if m["errors"] == 0 else 0.0)
        status = "healthy"
        if availability < slo_avail or (m["p95_ms"] or 0) > slo_latency:
            status = "breaching"
        elif budget_left < 50:
            status = "at_risk"
        last_seen = max(_utc(r.observed_at) for r in rows)
        if status == "healthy" and now - last_seen > timedelta(minutes=2):
            status = "stale"
        services.append({"service": svc, **m, "availability": availability, "error_budget_remaining": max(budget_left, -100.0),
                         "status": status, "last_seen": last_seen})

    routes: dict[tuple, list] = defaultdict(list)
    for s in server:
        routes[(s.service, _route(s.attributes, s.message))].append(s)
    route_rows = sorted(({"service": k[0], "route": k[1], **red(v, window_minutes)} for k, v in routes.items()),
                        key=lambda r: (-r["error_rate"], -(r["p95_ms"] or 0), -r["requests"]))[:25]

    bucket_minutes = max(1, window_minutes // 30)
    buckets: dict[int, list] = defaultdict(list)
    for s in server:
        idx = int((_utc(s.observed_at) - since).total_seconds() // (bucket_minutes * 60))
        buckets[idx].append(s)
    series = []
    for i in range(int(window_minutes // bucket_minutes) + 1):
        rows = buckets.get(i, [])
        m = red(rows, bucket_minutes)
        series.append({"t": (since + timedelta(minutes=i * bucket_minutes)).isoformat(), "requests": m["requests"],
                       "errors": m["errors"], "error_rate": m["error_rate"], "p95_ms": m["p95_ms"]})

    anomalies = []
    for key in ("error_rate", "p95_ms"):
        values = [p[key] for p in series if p[key] is not None and p["requests"]]
        if len(values) >= 9:
            detail = robust_anomaly(values[:-1], values[-1], threshold=settings.telemetry_anomaly_zscore, min_samples=8)
            if detail["anomalous"] and values[-1] > detail["baseline_median"]:
                anomalies.append({"metric": key, "value": values[-1], "baseline": detail["baseline_median"], "score": detail["score"]})

    calls: dict[tuple, list] = defaultdict(list)
    for s in client:
        if s.attributes.get("peer.service"):
            calls[(s.service, s.attributes["peer.service"])].append(s)
    call_map = [{"source": k[0], "target": k[1], **{x: red(v, window_minutes)[x] for x in ("requests", "error_rate", "p95_ms")}}
                for k, v in sorted(calls.items())]

    metrics = db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "metric",
                                                       TelemetrySignal.observed_at >= since).order_by(TelemetrySignal.observed_at).limit(20000)).all()
    metric_groups: dict[tuple, list] = defaultdict(list)
    for m in metrics:
        metric_groups[(m.service, m.metric_name)].append(m)
    # one row per service + metric name; label sets are summed and broken down by status instead of shown raw
    rows: dict[tuple, dict] = {}
    for (svc, name), v in sorted(metric_groups.items()):
        m = re.match(r"^([^{]+)(?:\{(.*)\})?$", name or "")
        base, labels = (m.group(1), dict(kv.split("=", 1) for kv in (m.group(2) or "").split(",") if "=" in kv)) if m else (name, {})
        row = rows.setdefault((svc, base), {"service": svc, "metric": base, "latest": 0.0, "samples": 0, "series": 0, "by_status": defaultdict(float), "spark": []})
        row["latest"] += v[-1].metric_value or 0.0
        row["samples"] += len(v)
        row["series"] += 1
        status = labels.get("status") or labels.get("code") or labels.get("http_status_code")
        if status:
            row["by_status"][status.strip('"')] += v[-1].metric_value or 0.0
        if row["series"] == 1:
            row["spark"] = [round(x.metric_value, 3) for x in v[-30:]]
        else:
            row["spark"] = []
    metric_rows = [{**r, "latest": round(r["latest"], 3), "by_status": dict(sorted(r["by_status"].items()))} for r in rows.values()][:40]

    logs = db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id, TelemetrySignal.signal_type == "log",
                                                    TelemetrySignal.observed_at >= since).order_by(desc(TelemetrySignal.observed_at)).limit(500)).all()
    log_counts = defaultdict(int)
    for l in logs:
        log_counts[l.severity] += 1
    recent_errors = [{"service": l.service, "severity": l.severity, "message": l.message[:300], "at": l.observed_at}
                     for l in logs if l.severity in ("error", "critical")][:10]
    recent_errors += [{"service": s.service, "severity": "error", "message": f"{_route(s.attributes, s.message)} → HTTP {_status(s.attributes)}",
                       "at": s.observed_at} for s in reversed(server) if _status(s.attributes) >= 500][:10 - len(recent_errors)]

    deployments = db.scalars(select(DeploymentRecord).where(DeploymentRecord.application_id == application_id,
                                                            DeploymentRecord.started_at >= since - timedelta(hours=24))
                             .order_by(desc(DeploymentRecord.started_at)).limit(20)).all()
    open_incidents = db.scalars(select(IncidentRecord).where(IncidentRecord.application_id == application_id,
                                                             IncidentRecord.status.notin_(["resolved", "closed"]))).all()
    total = red(server, window_minutes)
    last_signal = max((_utc(s.observed_at) for s in all_spans), default=None)
    return {
        "window_minutes": window_minutes, "generated_at": now, "bucket_minutes": bucket_minutes,
        "slo": {"availability": slo_avail, "latency_p95_ms": slo_latency},
        "totals": {**total, "services": len(services), "open_incidents": len(open_incidents),
                   "availability": round(100 - total["error_rate"], 3) if total["requests"] else None},
        "services": services, "routes": route_rows, "series": series, "anomalies": anomalies, "calls": call_map,
        "metrics": metric_rows, "logs": {"counts": dict(log_counts), "recent_errors": recent_errors},
        "deployments": [{"id": d.id, "version": d.version, "environment": d.environment, "status": d.status,
                         "verdict": d.verdict, "started_at": d.started_at} for d in deployments],
        "sources": [{"id": s.id, "kind": s.kind, "name": s.name, "status": s.last_status, "error": s.last_error} for s in sources],
        "freshness": {"last_signal_at": last_signal, "receiving": bool(last_signal and now - last_signal < timedelta(minutes=10))},
    }


# --------------------------------------------------------------------------- pull sources
PROM_LINE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(\{([^}]*)\})?\s+([-+0-9.eEinfNa]+)')


def parse_prometheus_text(text: str) -> list[tuple[str, dict, float]]:
    out = []
    for line in text.splitlines():
        if not line or line.startswith("#"):
            continue
        m = PROM_LINE.match(line)
        if not m:
            continue
        labels = dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', m.group(3) or ""))
        try:
            out.append((m.group(1), labels, float(m.group(4))))
        except ValueError:
            continue
    return out


def scrape_targets(db: Session, source: ObservabilitySource) -> dict:
    """``scrape`` source: config {"targets": [{"service": "payment-service", "url": "http://host:8204/metrics"}],
    "metrics": ["http_requests_total", ...]} — stores each sample as a metric signal."""
    from app.services.mcp_service import validate_mcp_url  # same SSRF/scheme policy as MCP URLs
    wanted = set(source.config.get("metrics") or [])
    stored, errors = 0, []
    now = datetime.now(timezone.utc)
    for target in source.config.get("targets", [])[:50]:
        try:
            url = validate_mcp_url(target["url"])
            text = httpx.get(url, timeout=settings.observability_http_timeout_seconds).text
        except Exception as exc:
            errors.append(f"{target.get('service')}: {type(exc).__name__}")
            continue
        for name, labels, value in parse_prometheus_text(text):
            if wanted and name not in wanted and not any(name.startswith(w) for w in wanted):
                continue
            label_text = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
            db.add(TelemetrySignal(application_id=source.application_id, service=target["service"], signal_type="metric",
                                   metric_name=name + (f"{{{label_text}}}" if label_text else ""), metric_value=value,
                                   attributes={"source": "scrape", **labels},
                                   fingerprint=sha256(f"{source.application_id}|{target['service']}|{name}|{label_text}".encode()).hexdigest(),
                                   observed_at=now))
            stored += 1
    source.last_status = "OK" if not errors else ("Partial" if stored else "Failed")
    source.last_error = "; ".join(errors) or None
    db.commit()
    return {"stored": stored, "errors": errors}


def query_prometheus(source: ObservabilitySource, window_minutes: int = 60) -> dict:
    """``prometheus`` source: config {"url": "http://prometheus:9090", "queries": {"rps": "...", ...}} → query_range."""
    from app.services.mcp_service import validate_mcp_url
    base = validate_mcp_url(source.config["url"]).rstrip("/")
    queries = source.config.get("queries") or {
        "requests_per_second": 'sum by (service) (rate(http_requests_total[1m]))',
        "error_ratio": 'sum by (service) (rate(http_requests_total{status=~"5.."}[1m])) / sum by (service) (rate(http_requests_total[1m]))',
        "p95_seconds": 'histogram_quantile(0.95, sum by (le, service) (rate(http_request_duration_seconds_bucket[5m])))',
    }
    end = datetime.now(timezone.utc)
    start = end - timedelta(minutes=window_minutes)
    step = max(15, window_minutes * 60 // 120)
    out = {}
    for name, promql in queries.items():
        params = urllib.parse.urlencode({"query": promql, "start": start.timestamp(), "end": end.timestamp(), "step": step})
        resp = httpx.get(f"{base}/api/v1/query_range?{params}", timeout=settings.observability_http_timeout_seconds)
        resp.raise_for_status()
        out[name] = [{"labels": r["metric"], "values": [[float(t), float(v)] for t, v in r["values"]]} for r in resp.json()["data"]["result"]]
    return out


async def refresh_source(db: Session, source: ObservabilitySource, window_minutes: int = 60) -> dict:
    try:
        if source.kind == "grafana_cloud":
            from app.services.grafana_cloud import sync_source
            from starlette.concurrency import run_in_threadpool
            return await run_in_threadpool(sync_source, db, source, window_minutes)
        if source.kind == "scrape":
            return {"kind": "scrape", **scrape_targets(db, source)}
        if source.kind == "prometheus":
            data = query_prometheus(source, window_minutes)
            source.last_status, source.last_error = "OK", None
            db.commit()
            return {"kind": "prometheus", "series": data}
        if source.kind == "mcp":
            from app.services.mcp_capabilities import invoke_capability
            result = await invoke_capability(db, "observability.query_metrics",
                                             {"application_id": source.application_id, "window_minutes": window_minutes, **source.config.get("arguments", {})})
            source.last_status, source.last_error = ("OK" if not result.get("is_error") else "Failed"), None
            db.commit()
            return {"kind": "mcp", "result": result}
        return {"kind": source.kind, "message": "OTLP sources push data; nothing to pull."}
    except Exception as exc:
        source.last_status, source.last_error = "Failed", f"{type(exc).__name__}: {str(exc)[:300]}"
        db.commit()
        return {"kind": source.kind, "error": source.last_error}
