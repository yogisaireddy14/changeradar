"""Pull scoped Grafana Cloud evidence into the model used by all ChangeRadar views.

No write credentials, arbitrary URLs or tokens are accepted in source configuration.
Limits fail the pull instead of silently presenting a sampled window as complete.
"""
from __future__ import annotations

import base64
import json
import math
import re
import threading
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select

from app.core.config import settings
from app.models.phase9_10 import TelemetrySignal

_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()
LIMIT = 1000


def validate_config(config: dict) -> dict:
    allowed = {"namespace", "environment"}
    if set(config) - allowed:
        raise ValueError("Grafana config accepts only namespace and environment; credentials belong in backend .env.")
    for key in allowed:
        if not isinstance(config.get(key), str) or not re.fullmatch(r"[\w./:-]{1,160}", config[key], re.ASCII):
            raise ValueError(f"Grafana config.{key} is required (letters, numbers, underscore, dot, slash, colon or hyphen).")
    return config


def _base(value: str) -> str:
    url = urlsplit(value)
    if (url.scheme != "https" or not url.hostname or not url.hostname.endswith(".grafana.net")
            or url.username or url.password or url.query or url.fragment or url.port not in (None, 443)
            or "\\" in value):
        raise ValueError("Grafana endpoints must be plain HTTPS grafana.net URLs without credentials or escaped characters.")
    return value.rstrip("/")


def _id(value: str | None, size: int) -> str:
    if not value:
        return ""
    if re.fullmatch(r"[0-9a-fA-F]{1,%d}" % (size * 2), value):
        return value.lower().zfill(size * 2)
    raw = base64.b64decode(value, validate=True)
    if len(raw) != size:
        raise ValueError("Invalid Tempo trace/span identity.")
    return raw.hex()


def _attrs(values: list[dict]) -> dict:
    return {v["key"]: next(iter(v.get("value", {}).values()), None) for v in values if v.get("key")}


def _at(nanos: str | int) -> datetime:
    return datetime.fromtimestamp(int(nanos) / 1e9, timezone.utc)


def _severity(value) -> str:
    text = str(value or "info").lower()
    return "critical" if text in {"fatal", "critical", "panic"} else "error" if text in {"error", "err"} else "warning" if text in {"warn", "warning"} else "info"


def _trace_rows(payload: dict, config: dict, start: datetime, end: datetime) -> list[dict]:
    rows = []
    for batch in payload.get("batches", payload.get("resourceSpans", [])):
        resource = _attrs((batch.get("resource") or {}).get("attributes", []))
        # A trace can cross applications; never attribute foreign spans to this source.
        if resource.get("service.namespace") != config["namespace"]:
            continue
        if (resource.get("deployment.environment.name") or resource.get("deployment.environment")) != config["environment"]:
            continue
        for scope in batch.get("scopeSpans", batch.get("instrumentationLibrarySpans", [])):
            for span in scope.get("spans", []):
                at = _at(span["startTimeUnixNano"])
                if not start <= at <= end:
                    continue
                tid, sid = _id(span["traceId"], 16), _id(span["spanId"], 8)
                attrs = {**resource, **_attrs(span.get("attributes", []))}
                attrs.update(trace_id=tid, span_id=sid, parent_span_id=_id(span.get("parentSpanId"), 8),
                             duration_ms=max(0, (int(span["endTimeUnixNano"]) - int(span["startTimeUnixNano"])) / 1e6))
                attrs["span.kind"] = span.get("kind")
                error = (span.get("status") or {}).get("code") in (2, "STATUS_CODE_ERROR")
                rows.append({"signal_type": "trace", "service": resource.get("service.name", "unknown-service"),
                             "observed_at": at, "severity": "error" if error else "info",
                             "message": f"Span {span.get('name', 'unnamed')} ({tid}/{sid})", "attributes": attrs,
                             "identity": f"trace:{tid}:{sid}"})
    return rows


class CloudReader:
    def __init__(self, client: httpx.Client):
        self.client = client

    def get(self, product: str, path: str, params: dict | None = None) -> dict:
        base = _base(getattr(settings, f"{product}_url"))
        user = getattr(settings, f"{product}_user")
        if not user or not settings.grafana_cloud_read_token:
            raise ValueError("Grafana read credentials are missing from backend .env.")
        response = self.client.get(base + path, params=params,
                                   auth=(user, settings.grafana_cloud_read_token), headers={"Accept": "application/json"})
        response.raise_for_status()
        result = response.json()
        if result.get("status") == "error":
            raise ValueError("Grafana returned a query error.")
        return result

    def traces(self, config: dict, start: datetime, end: datetime) -> list[dict]:
        ns, env = json.dumps(config["namespace"]), json.dumps(config["environment"])
        query = f'{{ resource.service.namespace = {ns} && (resource.deployment.environment.name = {env} || resource.deployment.environment = {env}) }}'
        result = self.get("tempo", "/api/search", {"q": query, "start": int(start.timestamp()), "end": int(end.timestamp()), "limit": LIMIT})
        traces = result.get("traces", [])
        if len(traces) >= LIMIT:
            raise ValueError("Tempo search limit reached; use a shorter pull window.")
        if (result.get("metrics") or {}).get("completedJobs", 0) < (result.get("metrics") or {}).get("totalJobs", 0):
            raise ValueError("Tempo search was incomplete; retry a shorter pull window.")
        rows = []
        for trace in traces:
            tid = trace["traceID"]
            if not re.fullmatch(r"[0-9a-fA-F]{1,32}", tid):
                raise ValueError("Invalid Tempo search trace identity.")
            tid = tid.lower().zfill(32)
            rows.extend(_trace_rows(self.get("tempo", f"/api/traces/{tid}"), config, start, end))
        return rows

    def logs(self, config: dict, start: datetime, end: datetime) -> list[dict]:
        ns, env = json.dumps(config["namespace"]), json.dumps(config["environment"])
        query = f'{{service_namespace={ns}}} | deployment_environment_name={env} or deployment_environment={env}'
        result = self.get("loki", "/loki/api/v1/query_range", {"query": query, "start": int(start.timestamp() * 1e9),
                          "end": int(end.timestamp() * 1e9), "limit": LIMIT, "direction": "forward"})
        streams = result["data"]["result"]
        if sum(len(s["values"]) for s in streams) >= LIMIT:
            raise ValueError("Loki query limit reached; use a shorter pull window.")
        rows = []
        for stream in streams:
            labels = stream["stream"]
            for entry in stream["values"]:
                ns_time, message = entry[:2]
                attrs = {**labels, **(entry[2] if len(entry) > 2 else {})}
                rows.append({"signal_type": "log", "service": attrs.get("service_name", "unknown-service"),
                             "observed_at": _at(ns_time), "message": message, "attributes": attrs,
                             "severity": _severity(attrs.get("severity_text") or attrs.get("detected_level") or attrs.get("level")),
                             "identity": f"log:{ns_time}:{json.dumps(labels, sort_keys=True)}:{message}"})
        return rows

    def metrics(self, config: dict, start: datetime, end: datetime) -> list[dict]:
        # Promote these resource attributes to metric labels in Grafana Cloud OTLP settings.
        selector = f'{{service_namespace={json.dumps(config["namespace"])},deployment_environment_name={json.dumps(config["environment"])}}}'
        result = self.get("prometheus", "/api/v1/query_range", {"query": selector, "start": start.timestamp(),
                          "end": end.timestamp(), "step": 60})
        if result.get("warnings"):
            raise ValueError("Prometheus returned warnings; the query may be incomplete.")
        rows = []
        for series in result["data"]["result"]:
            labels = series["metric"]
            service = labels.get("service_name") or labels.get("service") or labels.get("job", "unknown-service").split("/")[-1]
            label_text = ",".join(f"{k}={v}" for k, v in sorted(labels.items()) if k != "__name__")
            name = labels.get("__name__", "metric")
            samples = [(t, v, name, {}) for t, v in series.get("values", [])]
            # Native histograms are returned separately from scalar values. Preserve their
            # actual count and sum, with the original histogram available as evidence.
            for timestamp, histogram in series.get("histograms", []):
                for key in ("count", "sum"):
                    if key in histogram:
                        samples.append((timestamp, histogram[key], name + "_" + key,
                                        {"native_histogram": histogram, "histogram_field": key}))
            for timestamp, value, sample_name, extra in samples:
                value = float(value)
                if not math.isfinite(value):
                    continue
                metric_name = sample_name + (f"{{{label_text}}}" if label_text else "")
                if len(metric_name) > 200:
                    metric_name = sample_name[:120] + "{series=" + sha256(label_text.encode()).hexdigest()[:32] + "}"
                rows.append({"signal_type": "metric", "service": service, "metric_name": metric_name,
                             "metric_value": value, "observed_at": datetime.fromtimestamp(float(timestamp), timezone.utc),
                             "attributes": {**labels, **extra}, "severity": "info", "message": "",
                             "identity": f"metric:{sample_name + ':' if extra else ''}{json.dumps(labels, sort_keys=True)}:{timestamp}"})
        return rows


def sync_source(db, source, window_minutes: int = 60, *, client: httpx.Client | None = None) -> dict:
    """Idempotent overlapping pulls, serialized per application within this API process."""
    validate_config(source.config)
    window_minutes = max(1, min(window_minutes, 1440))
    with _guard:
        lock = _locks.setdefault(source.application_id, threading.Lock())
    with lock:
        own_client = client is None
        client = client or httpx.Client(timeout=settings.observability_http_timeout_seconds, follow_redirects=False)
        end = datetime.now(timezone.utc)
        # Stable minute boundaries also prevent duplicate evaluated metric samples on repeat pulls.
        end = end.replace(second=0, microsecond=0)
        start = end - timedelta(minutes=window_minutes)
        rows, errors, counts = [], {}, {}
        try:
            reader = CloudReader(client)
            for product in ("traces", "logs", "metrics"):
                try:
                    batch = getattr(reader, product)(source.config, start, end)
                    rows.extend(batch)
                    counts[product] = len(batch)
                except Exception as exc:
                    # Never persist response bodies, headers, credentials or arbitrary exception text.
                    errors[product] = (f"HTTP {exc.response.status_code}" if isinstance(exc, httpx.HTTPStatusError)
                                       else str(exc) if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError)
                                       else type(exc).__name__)
        finally:
            if own_client:
                client.close()
        stored = 0
        existing_by_fp = {s.fingerprint: s for s in db.scalars(select(TelemetrySignal).where(
            TelemetrySignal.application_id == source.application_id, TelemetrySignal.observed_at >= start,
            TelemetrySignal.observed_at <= end))}
        for row in rows:
            identity = row.pop("identity")
            fingerprint = sha256(f"grafana|{source.application_id}|{identity}".encode()).hexdigest()
            existing = existing_by_fp.get(fingerprint)
            attributes = {**row["attributes"], "source": "grafana_cloud"}
            if existing:
                # Tempo may return additional attributes while a trace is still arriving.
                if row["signal_type"] == "trace":
                    existing.attributes, existing.severity = attributes, row["severity"]
                continue
            row["attributes"] = attributes
            signal = TelemetrySignal(application_id=source.application_id, fingerprint=fingerprint, **row)
            db.add(signal)
            existing_by_fp[fingerprint] = signal
            stored += 1
        source.last_status = "Partial" if errors and counts else "Failed" if errors else "OK" if rows else "No data"
        source.last_error = "; ".join(f"{k}: {v}" for k, v in errors.items()) or None
        db.commit()
        from app.core.cache import invalidate
        invalidate(source.application_id)
        return {"kind": "grafana_cloud", "stored": stored, "queried": counts, "errors": errors,
                "status": source.last_status, "message": f"Grafana Cloud: {stored} new samples; status {source.last_status}.",
                "window_start": start.isoformat(), "window_end": end.isoformat()}


def sync_all() -> None:
    """Background worker uses the source's organization, never an unrestricted evidence query."""
    from app.core.tenancy import org_context, system_context
    from app.db.session import SessionLocal
    from app.models.phase10_12 import ObservabilitySource
    with SessionLocal() as db, system_context():
        sources = [(s.id, s.organization_id) for s in db.scalars(select(ObservabilitySource).where(ObservabilitySource.kind == "grafana_cloud"))]
    for source_id, org_id in sources:
        with SessionLocal() as db, org_context(org_id):
            source = db.get(ObservabilitySource, source_id)
            if source:
                try:
                    sync_source(db, source)
                except Exception:
                    db.rollback()
                    source.last_status, source.last_error = "Failed", "Grafana synchronization failed; check backend configuration."
                    db.commit()
