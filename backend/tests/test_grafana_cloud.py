"""Grafana query mapping, evidence isolation, idempotency and failure reporting."""
import base64
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy import select

from app.core.config import settings
from app.models.application import Application
from app.models.phase10_12 import ObservabilitySource
from app.models.phase9_10 import TelemetrySignal
from app.services import grafana_cloud as cloud
from app.services.observability import _overview, service_window
from tests.test_ops_ai import db  # noqa: F401


@pytest.fixture
def source(db, monkeypatch):
    for product in ("prometheus", "loki", "tempo"):
        monkeypatch.setattr(settings, f"{product}_url", f"https://{product}.grafana.net")
        monkeypatch.setattr(settings, f"{product}_user", "123")
    monkeypatch.setattr(settings, "grafana_cloud_read_token", "test-secret")
    app = Application(name="Grafana shop", slug="grafana-shop")
    db.add(app)
    db.flush()
    src = ObservabilitySource(application_id=app.id, kind="grafana_cloud", name="Cloud",
                              config={"namespace": "shop", "environment": "local"})
    db.add(src)
    db.commit()
    return src


def attr(key, value):
    return {"key": key, "value": {"stringValue": value}}


def transport(*, error=None, saturated=False):
    at = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)
    ns = int(at.timestamp() * 1e9)
    tid, sid = "ab" * 16, "cd" * 8
    requests = []

    def handle(req):
        requests.append(req)
        assert req.headers["authorization"] == "Basic " + base64.b64encode(b"123:test-secret").decode()
        if error and error in req.url.host:
            return httpx.Response(403, text="sensitive body must not escape")
        if req.url.path == "/api/search":
            assert 'resource.service.namespace = "shop"' in req.url.params["q"]
            return httpx.Response(200, json={"traces": [{"traceID": tid}] * (cloud.LIMIT if saturated else 1)})
        if req.url.path.startswith("/api/traces/"):
            def batch(namespace):
                return {"resource": {"attributes": [attr("service.name", "order-service"), attr("service.namespace", namespace),
                        attr("deployment.environment.name", "local")]}, "scopeSpans": [{"spans": [{
                        "traceId": base64.b64encode(bytes.fromhex(tid)).decode(), "spanId": sid,
                        "name": "GET /orders", "kind": "SPAN_KIND_SERVER", "startTimeUnixNano": str(ns),
                        "endTimeUnixNano": str(ns + 10_000_000), "status": {"code": "STATUS_CODE_ERROR"},
                        "attributes": [attr("http.response.status_code", "503"), attr("http.route", "/orders")]}]}]}
            return httpx.Response(200, json={"batches": [batch("shop"), batch("foreign-app")]})
        if req.url.path == "/loki/api/v1/query_range":
            return httpx.Response(200, json={"status": "success", "data": {"result": [{"stream": {
                "service_name": "order-service", "service_namespace": "shop"}, "values": [[str(ns), "request failed", {"severity_text": "ERROR"}]]}]}})
        if req.url.path == "/api/v1/query_range":
            assert 'service_namespace="shop"' in req.url.params["query"]
            return httpx.Response(200, json={"status": "success", "data": {"result": [{
                "metric": {"__name__": "process_cpu_seconds", "service_name": "order-service", "service_namespace": "shop"},
                "values": [[at.timestamp(), "1.25"], [at.timestamp() + 60, "NaN"]]}]}})
        raise AssertionError(str(req.url))
    return httpx.MockTransport(handle), requests


def test_import_populates_dashboard_and_deployment_evidence_without_duplicates(db, source):
    mock, requests = transport()
    with httpx.Client(transport=mock) as client:
        first = cloud.sync_source(db, source, client=client)
        second = cloud.sync_source(db, source, client=client)
    assert first["stored"] == 3
    assert second["stored"] == 0
    assert first["status"] == "OK"
    assert len(db.scalars(select(TelemetrySignal)).all()) == 3
    view = _overview(db, source.application_id)
    assert view["totals"]["requests"] == 1
    assert view["totals"]["errors"] == 1
    assert view["services"][0]["p95_ms"] == 10
    assert view["logs"]["counts"]["error"] == 1
    assert view["metrics"][0]["latest"] == 1.25
    assert view["freshness"]["receiving"]
    now = datetime.now(timezone.utc)
    assert service_window(db, source.application_id, now - timedelta(hours=1), now)["order-service"]["errors"] == 1
    from app.services.ops_traces import trace_spans
    assert trace_spans(db, source.application_id, "ab" * 16)[0]["status"] == 503


def test_read_failure_is_partial_and_does_not_leak_response_body(db, source):
    mock, _ = transport(error="loki")
    with httpx.Client(transport=mock) as client:
        out = cloud.sync_source(db, source, client=client)
    assert out["stored"] == 2
    assert out["status"] == "Partial"
    assert out["errors"] == {"logs": "HTTP 403"}
    assert "sensitive" not in source.last_error
    assert "test-secret" not in str(out)


def test_query_limit_is_not_treated_as_complete(db, source):
    mock, _ = transport(saturated=True)
    with httpx.Client(transport=mock) as client:
        out = cloud.sync_source(db, source, client=client)
    assert out["status"] == "Partial"
    assert "limit reached" in out["errors"]["traces"]
    assert "traces" not in out["queried"]


def test_empty_success_reports_no_data(db, source):
    def handler(req):
        return httpx.Response(200, json={"traces": [], "data": {"result": []}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        out = cloud.sync_source(db, source, client=client)
    assert out["status"] == "No data"
    assert out["stored"] == 0


def test_native_histogram_count_and_sum_are_imported_without_scalar_values(db, source):
    at = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)
    def handler(req):
        return httpx.Response(200, json={"status": "success", "data": {"result": [{
            "metric": {"__name__": "request_duration", "service_name": "order-service"},
            "histograms": [[at.timestamp(), {"count": "4", "sum": "0.12", "buckets": []}]]}]}})
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        rows = cloud.CloudReader(client).metrics(source.config, at - timedelta(minutes=1), at)
    assert {r["metric_name"].split("{")[0]: r["metric_value"] for r in rows} == {
        "request_duration_count": 4, "request_duration_sum": 0.12}
    assert all("native_histogram" in r["attributes"] for r in rows)


def test_tempo_search_can_omit_leading_trace_id_zeroes(db, source):
    requested = []
    def handler(req):
        requested.append(req.url.path)
        return httpx.Response(200, json={"traces": [{"traceID": "abc"}]} if req.url.path == "/api/search" else {"batches": []})
    now = datetime.now(timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        cloud.CloudReader(client).traces(source.config, now - timedelta(minutes=1), now)
    assert requested[-1] == "/api/traces/" + "abc".zfill(32)
    assert cloud._id("abc", 16) == "abc".zfill(32)


@pytest.mark.parametrize("config", [{}, {"namespace": "x", "environment": "local", "token": "secret"},
                                    {"namespace": 'x" || true', "environment": "local"}])
def test_rejects_unscoped_queries_and_secrets(config):
    with pytest.raises(ValueError):
        cloud.validate_config(config)


@pytest.mark.parametrize("url", ["http://tempo.grafana.net", "https://evil.example", "https://user:secret@tempo.grafana.net",
                                 "https\\://tempo.grafana.net", "https://tempo.grafana.net?token=secret"])
def test_rejects_invalid_endpoint_urls(url):
    with pytest.raises(ValueError):
        cloud._base(url)


def test_source_api_validation_and_refresh(db, source, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import app
    from app.db.session import get_db
    from app.services import observability

    def override():
        yield db
    app.dependency_overrides[get_db] = override
    try:
        client = TestClient(app)
        endpoint = f"/api/v1/observability/applications/{source.application_id}/sources"
        bad = client.post(endpoint, json={"kind": "grafana_cloud", "name": "Bad", "config": {"token": "secret"}})
        assert bad.status_code == 422
        duplicate = client.post(endpoint, json={"kind": "grafana_cloud", "name": "Duplicate", "config": source.config})
        assert duplicate.status_code == 409
        patch = client.patch(f"/api/v1/observability/sources/{source.id}", json={"kind": "grafana_cloud", "name": "Bad", "config": {}})
        assert patch.status_code == 422
        mock, _ = transport()
        original = cloud.sync_source
        def sync(db, row, minutes):
            with httpx.Client(transport=mock) as http:
                return original(db, row, minutes, client=http)
        monkeypatch.setattr(cloud, "sync_source", sync)
        result = client.post(f"/api/v1/observability/sources/{source.id}/refresh")
        assert result.status_code == 200
        assert result.json()["stored"] == 3
        response = client.get(f"/api/v1/observability/applications/{source.application_id}/overview")
        assert response.json()["totals"]["errors"] == 1
    finally:
        app.dependency_overrides.clear()
