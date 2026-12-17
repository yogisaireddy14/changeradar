from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool
from app.db.base import Base
from app.db.session import get_db
from app.api.routes.operations import router
from app.models.application import Application

engine=create_engine("sqlite://",connect_args={"check_same_thread":False},poolclass=StaticPool)
TestingSession=sessionmaker(bind=engine,autoflush=False,autocommit=False)
Base.metadata.create_all(engine)
def override_db():
    db=TestingSession()
    try: yield db
    finally: db.close()
app=FastAPI(); app.include_router(router,prefix="/api/v1"); app.dependency_overrides[get_db]=override_db
client=TestClient(app)

def test_deployment_telemetry_incident_and_approval_lifecycle():
    db=TestingSession()
    application=Application(name="Test App",slug="test-app",technology="Python",environment="staging",criticality="Medium",owner="QA")
    db.add(application); db.commit(); app_id=application.id; db.close()

    deployment=client.post("/api/v1/operations/deployments",json={
        "application_id":app_id,"environment":"staging","version":"1.2.3","status":"failed"
    })
    assert deployment.status_code==201
    deployment_id=deployment.json()["id"]

    ingest=client.post("/api/v1/operations/telemetry/ingest",json={"signals":[{
        "application_id":app_id,"deployment_id":deployment_id,"service":"orders",
        "signal_type":"log","severity":"error","message":"HTTP 500 rate increased"
    }]})
    assert ingest.status_code==202
    incident=client.post(f"/api/v1/operations/incidents/investigate?application_id={app_id}&window_minutes=60")
    assert incident.status_code==201
    incident_id=incident.json()["incident_id"]

    proposal=client.post(f"/api/v1/operations/incidents/{incident_id}/remediations",json={
        "proposal":"Roll back release 1.2.3","rationale":"The deployment failed and errors increased."
    })
    assert proposal.status_code==201
    decision=client.post(f"/api/v1/operations/remediations/{proposal.json()['id']}/decision",json={
        "decision":"approve","approved_by":"test-operator"
    })
    assert decision.status_code==200
    assert decision.json()["status"]=="approved"
    assert decision.json()["execution_enabled"] is False


def test_otlp_metrics_json_and_prometheus_scrape(monkeypatch):
    db=TestingSession()
    application=Application(name="OTLP App",slug="otlp-app",technology="Python",environment="test",criticality="Low",owner="QA")
    db.add(application); db.commit(); app_id=application.id; db.close()
    payload={
        "resourceMetrics":[{
            "resource":{"attributes":[
                {"key":"changeradar.application_id","value":{"stringValue":app_id}},
                {"key":"service.name","value":{"stringValue":"orders"}},
            ]},
            "scopeMetrics":[{"metrics":[{"name":"http.server.duration","gauge":{"dataPoints":[
                {"asDouble":0.25,"timeUnixNano":"1760000000000000000","attributes":[
                    {"key":"http.route","value":{"stringValue":"/orders"}}
                ]}
            ]}}]}]
        }]
    }
    response=client.post("/api/v1/operations/otlp/v1/metrics",json=payload)
    assert response.status_code==202
    assert response.json()["accepted"]==1
    metrics=client.get("/api/v1/operations/prometheus")
    assert metrics.status_code==200
    assert "changeradar_telemetry_signals_total" in metrics.text


def test_deployment_webhook_requires_shared_secret(monkeypatch):
    from app.core.config import settings
    db=TestingSession()
    application=Application(name="Webhook App",slug="webhook-app",technology="Python",environment="test",criticality="Low",owner="QA")
    db.add(application); db.commit(); app_id=application.id; db.close()
    monkeypatch.setattr(settings,"cicd_webhook_secret","test-secret")
    payload={"application_id":app_id,"environment":"production","version":"abc123",
             "commit_sha":"abc123","status":"completed","provider":"github-actions"}
    denied=client.post("/api/v1/operations/webhooks/deployment",json=payload)
    assert denied.status_code==401
    accepted=client.post("/api/v1/operations/webhooks/deployment",json=payload,
                         headers={"X-ChangeRadar-Secret":"test-secret"})
    assert accepted.status_code==202
    assert accepted.json()["accepted"] is True


def test_anomaly_automatically_creates_incident():
    db=TestingSession()
    application=Application(name="Auto Incident App",slug="auto-incident-app",technology="Python",environment="test",criticality="Medium",owner="QA")
    db.add(application); db.commit(); app_id=application.id; db.close()
    baseline={"signals":[{"application_id":app_id,"service":"checkout","signal_type":"metric",
                         "metric_name":"http_5xx_rate","metric_value":0.1} for _ in range(8)]}
    seeded=client.post("/api/v1/operations/telemetry/ingest",json=baseline)
    assert seeded.status_code==202
    spike=client.post("/api/v1/operations/telemetry/ingest",json={"signals":[{
        "application_id":app_id,"service":"checkout","signal_type":"metric",
        "metric_name":"http_5xx_rate","metric_value":8.0
    }]})
    assert spike.status_code==202
    assert spike.json()["anomalies"]
    assert spike.json()["incidents_created"]
