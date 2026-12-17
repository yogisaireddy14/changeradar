"""Background incident detection: runs per application, as that application's organization."""
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.db.session as session_mod
import app.services.incident_service as svc
from app.core.tenancy import active_org, org_context
from app.db.base import Base
from app.models.application import Application
from app.models.phase9_10 import TelemetrySignal


def test_detection_runs_as_the_applications_organization(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)
    monkeypatch.setattr(session_mod, "SessionLocal", Session)
    with Session() as db, org_context("org-a"):
        a = Application(name="Shop", slug="shop", technology="x", environment="prod", criticality="High", owner="o")
        db.add(a); db.commit()
        db.add(TelemetrySignal(application_id=a.id, service="orders", signal_type="trace", severity="info",
                               message="Span GET /", attributes={}, fingerprint="f1", observed_at=datetime.now(timezone.utc)))
        db.commit()
        app_id = a.id
    seen = []
    monkeypatch.setattr(svc, "detect", lambda db, aid, w: seen.append((aid, active_org())) or {"opened": [], "updated": []})
    out = svc.auto_detect_all(15)
    assert seen == [(app_id, "org-a")]
    assert out[app_id] == {"opened": 0, "updated": 0}
