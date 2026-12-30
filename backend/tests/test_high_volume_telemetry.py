"""Busy applications must retain recent failures in health and incident scans."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import insert

from app.models.application import Application
from app.models.phase9_10 import TelemetrySignal
from app.services import incident_service
from app.services.observability import _overview, _spans
from tests.test_ops_ai import db, span  # noqa: F401


def test_recent_outage_survives_more_than_50000_older_spans(db, monkeypatch):
    now = datetime.now(timezone.utc)
    app = Application(name="Busy Shop", slug="busy-shop", technology="x", environment="test",
                      criticality="High", owner="test")
    db.add(app)
    db.commit()
    # This background volume used to consume the entire query limit before
    # any of the new Product Service failures could reach the detector or UI.
    db.execute(insert(TelemetrySignal), [dict(
        application_id=app.id, organization_id="org-a", service="background", signal_type="trace",
        severity="info", message="GET /", fingerprint=f"old-{i}",
        attributes={"span.kind": 2, "http.response.status_code": 200, "duration_ms": 1},
        observed_at=now - timedelta(minutes=20),
    ) for i in range(50001)])
    db.add_all([span(app.id, "product-service", now - timedelta(minutes=20)) for _ in range(10)])
    db.add_all([span(app.id, "product-service", now - timedelta(seconds=10), 503) for _ in range(20)])
    db.commit()
    monkeypatch.setattr(incident_service, "investigate", lambda *args: None)

    rows = _spans(db, app.id, now - timedelta(hours=1))
    assert len(rows) == 50031
    overview = _overview(db, app.id, 60)
    product = next(s for s in overview["services"] if s["service"] == "product-service")
    assert overview["freshness"]["receiving"] is True
    assert product["errors"] == 20
    assert product["status"] == "breaching"
    assert next(s for s in overview["services"] if s["service"] == "background")["status"] == "stale"

    detected = incident_service.detect(db, app.id, 15)
    assert len(detected["opened"]) == 1
    assert detected["findings"][0]["service"] == "product-service"
    assert detected["findings"][0]["recent"]["errors"] == 20
    assert detected["findings"][0]["baseline"]["errors"] == 0


def test_health_recovers_when_failure_is_outside_selected_window(db):
    now = datetime.now(timezone.utc)
    app = Application(name="Recovered", slug="recovered", technology="x", environment="test",
                      criticality="High", owner="test")
    db.add(app)
    db.commit()
    db.add(span(app.id, "product-service", now - timedelta(minutes=10), 503))
    db.add(span(app.id, "product-service", now - timedelta(seconds=10), 200))
    db.commit()
    product = _overview(db, app.id, 5)["services"][0]
    assert product["status"] == "healthy"
    assert product["errors"] == 0
