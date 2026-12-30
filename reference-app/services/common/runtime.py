"""Shared runtime helpers for the Python reference services (standard library only).

* Outbound HTTP with W3C ``traceparent`` propagation.
* OTLP/HTTP JSON span export to ChangeRadar (``CHANGERADAR_OTLP_URL``) — server and client spans,
  client spans carry ``peer.service`` so ChangeRadar can verify runtime service-to-service edges.
* Controlled fault switches guarded by ``SCENARIO_ADMIN_KEY``.
"""
from __future__ import annotations

import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.request
from contextvars import ContextVar

TOPOLOGY = json.load(open(os.path.join(os.path.dirname(__file__), "..", "topology.json"), encoding="utf-8"))["services"]
_trace: ContextVar[tuple[str, str] | None] = ContextVar("trace", default=None)
FAULTS: dict[str, bool] = {}
ADMIN_KEY = os.getenv("SCENARIO_ADMIN_KEY", "local-dev-only-change-me")


def service_url(name: str) -> str:
    override = os.getenv(name.upper().replace("-", "_") + "_URL")
    return override or f"http://127.0.0.1:{TOPOLOGY[name]['port']}"


def _now_ns() -> int:
    return time.time_ns()


def export_span(service: str, name: str, kind: int, trace_id: str, span_id: str, parent: str | None,
                start: int, end: int, attrs: dict, error: bool) -> None:
    collector_base = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT", "").rstrip("/")
    url = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or (collector_base + "/v1/traces" if collector_base else os.getenv("CHANGERADAR_OTLP_URL"))
    if not url:
        return
    resource = [{"key": "service.name", "value": {"stringValue": service}}]
    for key, value in (("service.namespace", os.getenv("TELEMETRY_NAMESPACE")),
                       ("deployment.environment.name", os.getenv("DEPLOYMENT_ENVIRONMENT"))):
        if value:
            resource.append({"key": key, "value": {"stringValue": value}})
    app_id = os.getenv("CHANGERADAR_APPLICATION_ID")
    if app_id:
        resource.append({"key": "changeradar.application_id", "value": {"stringValue": app_id}})
    span = {"traceId": trace_id, "spanId": span_id, "name": name, "kind": kind, "startTimeUnixNano": str(start), "endTimeUnixNano": str(end),
            "attributes": [{"key": k, "value": {"stringValue": str(v)}} for k, v in attrs.items()],
            "status": {"code": 2 if error else 1}}
    if parent:
        span["parentSpanId"] = parent
    body = json.dumps({"resourceSpans": [{"resource": {"attributes": resource}, "scopeSpans": [{"spans": [span]}]}]}).encode()

    def send():
        try:
            headers = {"Content-Type": "application/json"}
            if not collector_base and not os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") and os.getenv("CHANGERADAR_TOKEN"):
                headers["Authorization"] = "Bearer " + os.environ["CHANGERADAR_TOKEN"]
            req = urllib.request.Request(url, data=body, headers=headers, method="POST")
            urllib.request.urlopen(req, timeout=3).read()
        except Exception:
            pass  # telemetry must never break the business flow

    threading.Thread(target=send, daemon=True).start()


def begin_server_span(traceparent: str | None) -> tuple[str, str, str | None]:
    if traceparent and len(traceparent.split("-")) == 4:
        _, trace_id, parent, _ = traceparent.split("-")
    else:
        trace_id, parent = secrets.token_hex(16), None
    span_id = secrets.token_hex(8)
    _trace.set((trace_id, span_id))
    return trace_id, span_id, parent


def call(source: str, target: str, method: str, path: str, payload: dict | None = None, timeout: float = 3.0) -> tuple[int, dict]:
    """HTTP call to another service with trace propagation and a client span."""
    trace_id, parent = _trace.get() or (secrets.token_hex(16), None)
    span_id = secrets.token_hex(8)
    start = _now_ns()
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(service_url(target) + path, data=data, method=method,
                                 headers={"Content-Type": "application/json", "traceparent": f"00-{trace_id}-{span_id}-01"})
    status, body, error = 0, {}, False
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, body = resp.status, json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        status, error = exc.code, True
        try:
            body = json.loads(exc.read() or b"{}")
        except Exception:
            body = {}
    except Exception as exc:  # timeout / connection refused
        status, body, error = 599, {"error": f"{type(exc).__name__}: {exc}"}, True
    export_span(source, f"{method} {path}", 3, trace_id, span_id, parent, start, _now_ns(),
                {"peer.service": target, "http.method": method, "http.route": path, "http.status_code": status}, error or status >= 500)
    return status, body


_METRICS: dict[tuple, list] = {}
_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)
_LOCK = threading.Lock()


def record_request(method: str, route: str, status: int, seconds: float) -> None:
    key = (method, route, str(status))
    with _LOCK:
        row = _METRICS.setdefault(key, [0, 0.0, [0] * len(_BUCKETS)])
        row[0] += 1
        row[1] += seconds
        for i, b in enumerate(_BUCKETS):
            if seconds <= b:
                row[2][i] += 1


def prometheus_text(service: str) -> str:
    """Prometheus exposition format (http_requests_total, http_request_duration_seconds)."""
    lines = ["# TYPE http_requests_total counter", "# TYPE http_request_duration_seconds histogram"]
    with _LOCK:
        items = list(_METRICS.items())
    for (method, route, status), (count, total, buckets) in items:
        labels = f'service="{service}",method="{method}",route="{route}",status="{status}"'
        lines.append(f"http_requests_total{{{labels}}} {count}")
        for b, c in zip(_BUCKETS, buckets):
            lines.append(f'http_request_duration_seconds_bucket{{{labels},le="{b}"}} {c}')
        lines.append(f'http_request_duration_seconds_bucket{{{labels},le="+Inf"}} {count}')
        lines.append(f"http_request_duration_seconds_sum{{{labels}}} {total:.6f}")
        lines.append(f"http_request_duration_seconds_count{{{labels}}} {count}")
    return "\n".join(lines) + "\n"


def install(app, service: str):
    """Attach tracing middleware, /health and fault-admin endpoints to a FastAPI app."""
    from fastapi import Header, HTTPException, Request

    @app.middleware("http")
    async def tracing(request: Request, call_next):
        trace_id, span_id, parent = begin_server_span(request.headers.get("traceparent"))
        start = _now_ns()
        response = await call_next(request)
        if request.url.path not in ("/health", "/metrics") and not request.url.path.startswith("/admin"):
            record_request(request.method, request.url.path, response.status_code, (_now_ns() - start) / 1e9)
            export_span(service, f"{request.method} {request.url.path}", 2, trace_id, span_id, parent, start, _now_ns(),
                        {"http.method": request.method, "http.route": request.url.path, "http.status_code": response.status_code},
                        response.status_code >= 500)
        return response

    @app.get("/metrics")
    def metrics():
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse(prometheus_text(service), media_type="text/plain; version=0.0.4")

    @app.get("/health")
    def health():
        return {"service": service, "status": "UP", "language": "python", "pid": os.getpid(), "faults": {k: v for k, v in FAULTS.items() if v}}

    @app.post("/admin/faults/{name}")
    def toggle_fault(name: str, enabled: bool = True, x_scenario_key: str | None = Header(default=None)):
        if x_scenario_key != ADMIN_KEY:
            raise HTTPException(401, "Invalid scenario key")
        FAULTS[name] = enabled
        return {"service": service, "fault": name, "enabled": enabled}
