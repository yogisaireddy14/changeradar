"""AI deployment verdict, AI incident investigation and AI observability briefing: the model decides from a fact pack,
claims must quote the facts, safety limits hold, answers are cached, and the checks decide when no model is available."""
import json
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.ai.llm_gateway as gw
from app.ai import ops_ai
from app.core.tenancy import org_context
from app.db.base import Base
from app.db.session import import_all_models
from app.models.application import Application
from app.models.phase9_10 import DeploymentRecord, IncidentRecord, TelemetrySignal

NOW = datetime.now(timezone.utc)


@pytest.fixture()
def db(monkeypatch):
    import_all_models()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine, autoflush=False)()
    ops_ai.reset_cache()
    from app.services import ops_briefing
    ops_briefing.reset()
    from app.core import cache
    if hasattr(cache, "clear"):
        cache.clear()
    with org_context("org-a"):
        yield s
    s.close()


class FakeModel:
    def __init__(self, monkeypatch, answer: dict):
        self.calls, self.answer = [], answer
        monkeypatch.setattr(gw, "llm_status", lambda role="general": {"available": True, "model": "fake:model", "error": None})
        monkeypatch.setattr(gw, "complete", self.complete)

    def complete(self, system, user, role="general", purpose=None):
        self.calls.append({"purpose": purpose, "user": user})
        return json.dumps(self.answer), "fake:model"


@pytest.mark.parametrize(("status", "verdict"), [("succeeded", "insufficient_data"), ("failed", "failed"), ("rolled_back", "failed")])
def test_limited_deployment_verdict_calls_ai_without_changing_verdict(db, monkeypatch, status, verdict):
    from app.services.deployment_intel import evaluate_deployment

    model = FakeModel(monkeypatch, {"headline": "Deployment explanation", "points": ["Check the pipeline output."]})
    app = Application(name="Shop", slug="limited-deployment", technology="x", environment="prod", criticality="High", owner="o")
    db.add(app)
    db.flush()
    deployment = DeploymentRecord(application_id=app.id, environment="production", version="test", status=status,
                                  started_at=NOW, metadata_json={"error": "Checkout failed password=fixture-secret"} if status != "succeeded" else {})
    db.add(deployment)
    db.commit()

    result = evaluate_deployment(db, deployment.id)

    assert result["verdict"] == verdict
    assert result["decided_by"] == "rules"
    assert deployment.verdict_details["ai_explanation"]["headline"] == "Deployment explanation"
    assert len(model.calls) == 1
    assert "fixture-secret" not in model.calls[0]["user"]
    if status != "succeeded":
        assert "Checkout failed" in model.calls[0]["user"]


def span(app_id, service, at, status=200, peer=None, route="/api/v1/x/{id}"):
    attrs = {"http.response.status_code": status, "duration_ms": 12, "http.route": route, "http.request.method": "POST"}
    attrs.update({"span.kind": 3, "peer.service": peer} if peer else {"span.kind": 2})
    return TelemetrySignal(application_id=app_id, service=service, signal_type="trace", severity="error" if status >= 500 else "info",
                           message=f"POST {route}", attributes=attrs, fingerprint=uuid4().hex, observed_at=at)


def log(app_id, service, at, message):
    return TelemetrySignal(application_id=app_id, service=service, signal_type="log", severity="error", message=message,
                           attributes={}, fingerprint=uuid4().hex, observed_at=at)


def world(db, broken=True, deploy_minutes_ago=10):
    """shipping-service is deployed; notification-service consumes its events and starts failing after the release."""
    app = Application(name="Shop", slug=f"shop-{uuid4().hex[:6]}", technology="x", environment="prod", criticality="High", owner="o")
    db.add(app); db.commit()
    start = NOW - timedelta(minutes=deploy_minutes_ago)
    dep = DeploymentRecord(application_id=app.id, environment="production", version="abc123", status="succeeded",
                           metadata_json={"services": ["shipping-service"]}, started_at=start, strategy="blue-green")
    db.add(dep); db.commit()
    rows = []
    for i in range(40):  # before: healthy
        t = start - timedelta(minutes=9) + timedelta(seconds=i * 12)
        rows += [span(app.id, "notification-service", t), span(app.id, "shipping-service", t),
                 span(app.id, "shipping-service", t, peer="notification-service")]
    for i in range(40):  # after
        t = start + timedelta(seconds=10 + i * 12)
        bad = broken and i % 2 == 0
        rows += [span(app.id, "notification-service", t, 500 if bad else 200), span(app.id, "shipping-service", t),
                 span(app.id, "shipping-service", t, 500 if bad else 200, peer="notification-service")]
        if bad:
            rows.append(log(app.id, "notification-service", t, "notification-service cannot process ShipmentCreated: missing trackingNumber"))
    db.add_all(rows); db.commit()
    return app, dep


VERDICT = {"verdict": "degraded", "headline": "Consumers fail after shipping release",
           "points": ["notification-service errors rose from 0% to 50% right after abc123.", "Roll back shipping-service."],
           "regressions": [{"service": "notification-service", "what": "rejects ShipmentCreated",
                            "evidence": "cannot process ShipmentCreated: missing trackingNumber"}],
           "caused_by_release": "yes", "prediction": "no_prediction", "prediction_note": "", "rollback": {"recommended": True, "why": "events lost"}}


def test_ai_decides_degraded_with_proof_and_is_cached(db, monkeypatch):
    from app.services.deployment_intel import evaluate_deployment
    model = FakeModel(monkeypatch, VERDICT)
    app, dep = world(db)
    out = evaluate_deployment(db, dep.id, 9)
    assert out["verdict"] == "degraded" and out["decided_by"] == "ai"
    assert out["ai"]["regressions"][0]["service"] == "notification-service" and out["ai"]["rollback"]["recommended"]
    assert out["findings"][0].startswith("notification-service errors rose")      # CI prints these
    assert "notification-service" in out["watched"]                                 # caller/consumer of the deployed service
    facts = json.loads(model.calls[0]["user"].split("FACTS:\n", 1)[1])
    assert any("missing trackingNumber" in e["message"] for e in facts["new_errors_after_release"])
    evaluate_deployment(db, dep.id, 9)
    assert len(model.calls) == 1                                                    # same evidence: no second call


def test_unproven_ai_claim_does_not_degrade(db, monkeypatch):
    from app.services.deployment_intel import evaluate_deployment
    FakeModel(monkeypatch, {**VERDICT, "regressions": [{"service": "notification-service", "what": "x", "evidence": "the database exploded at noon"}]})
    app, dep = world(db, broken=False)
    out = evaluate_deployment(db, dep.id, 9)
    assert out["verdict"] != "degraded" and out["ai"]["unproven"] and out["ai"]["safety_notes"]


def test_safety_limit_overrides_a_healthy_ai_verdict(db, monkeypatch):
    from app.services.deployment_intel import evaluate_deployment
    FakeModel(monkeypatch, {**VERDICT, "verdict": "healthy", "regressions": []})
    app, dep = world(db)
    out = evaluate_deployment(db, dep.id, 9)
    assert out["verdict"] == "degraded" and any("Safety limit" in n for n in out["ai"]["safety_notes"])


def test_without_a_model_the_checks_decide(db, monkeypatch):
    from app.services.deployment_intel import evaluate_deployment
    monkeypatch.setattr(gw, "llm_status", lambda role="general": {"available": False, "model": None, "error": None})
    app, dep = world(db)
    out = evaluate_deployment(db, dep.id, 9)
    assert out["verdict"] == "degraded" and out["decided_by"] == "rules" and out["ai_note"]


def _incident(db, app, dep):
    inc = IncidentRecord(application_id=app.id, title="notification-service: 5xx rate 0.0% → 50%", severity="SEV2", status="open",
                         summary="", impacted_components=[{"component_name": "notification-service"}], first_seen_at=NOW - timedelta(minutes=8),
                         last_seen_at=NOW, evidence=[{"type": "symptom", "service": "notification-service", "detail": "5xx rate 0.0% → 50%"}])
    db.add(inc); db.commit()
    return inc


def test_ai_incident_investigation_decides_with_evidence(db, monkeypatch):
    from app.services import incident_service
    app, dep = world(db)
    later = DeploymentRecord(application_id=app.id, environment="production", version="zzz999", status="succeeded",
                             metadata_json={"services": ["search-service"]}, started_at=NOW - timedelta(minutes=8, seconds=30))
    db.add(later); db.commit()
    model = FakeModel(monkeypatch, {"root_cause": "shipping-service abc123 stopped sending trackingNumber in ShipmentCreated",
                                    "category": "deployment_regression",
                                    "culprit": {"kind": "deployment", "deployment_version": "abc123", "service": "shipping-service", "pr": None},
                                    "points": ["notification-service rejects ShipmentCreated without trackingNumber.", "Roll back shipping-service to the previous release."],
                                    "evidence": [{"claim": "consumer rejects events", "quote": "missing trackingNumber"}],
                                    "actions": [{"action": "rollback", "target": "shipping-service", "why": "restore the field"}],
                                    "matches_rule_hypothesis": "none"})
    inc = _incident(db, app, dep)
    detail = incident_service.investigate(db, inc.id)
    item = next(e for e in detail["evidence"] if e["type"] == "ai_investigation")
    assert item["decided"] and item["confidence"] >= 0.6
    assert detail["deployment_id"] == dep.id               # the AI picked abc123 over the later, unrelated release
    assert detail["root_cause_hypothesis"].startswith("shipping-service abc123")
    assert detail["summary"].startswith("- notification-service rejects")
    assert [c["purpose"] for c in model.calls] == ["incident investigation"]   # one call; replaces the separate explanation


def test_ai_incident_claim_without_evidence_keeps_rules(db, monkeypatch):
    from app.services import incident_service
    app, dep = world(db)
    FakeModel(monkeypatch, {"root_cause": "Disk full on the database", "category": "capacity",
                            "culprit": {"kind": "capacity", "deployment_version": None, "service": "postgres", "pr": None},
                            "points": ["The database disk is full."], "evidence": [{"claim": "disk", "quote": "disk usage 100%"}],
                            "actions": [], "matches_rule_hypothesis": "none"})
    inc = _incident(db, app, dep)
    detail = incident_service.investigate(db, inc.id)
    item = next(e for e in detail["evidence"] if e["type"] == "ai_investigation")
    assert not item["decided"] and "AI investigation" not in detail["root_cause_hypothesis"]


def test_briefing_is_ai_written_proof_checked_and_reused(db, monkeypatch):
    from app.services.ops_briefing import briefing
    model = FakeModel(monkeypatch, {"status": "healthy", "headline": "All fine", "points": ["Everything looks normal."],
                                    "suspects": [{"service": "notification-service", "why": "errors", "evidence": "missing trackingNumber"}],
                                    "trace_findings": [{"path": "shipping-service -> notification-service", "finding": "errors start at the consumer",
                                                        "evidence": "shipping-service -> notification-service"}],
                                    "actions": ["Check the consumer"]})
    app, dep = world(db)
    b = briefing(db, app.id, 60)
    assert b["decided_by"] == "ai" and b["points"] == ["Everything looks normal."]
    assert b["status"] == "watch" and b["safety_notes"]            # notification-service breaches the SLO: never "healthy"
    assert b["trace_findings"][0]["path"] == "shipping-service -> notification-service"
    briefing(db, app.id, 60)
    assert len(model.calls) == 1                                    # unchanged health picture: reused
