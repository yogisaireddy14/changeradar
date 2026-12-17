import pytest
from fastapi.testclient import TestClient
from app import main as reference_main

@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(reference_main, "DB_PATH", tmp_path / "reference-test.db")
    with TestClient(reference_main.app) as test_client:
        yield test_client

def test_health_and_catalog(client):
    assert client.get("/health").status_code == 200
    assert len(client.get("/api/v1/products").json()) >= 1

def test_order_is_idempotent(client):
    payload={"user_id":"user-123","product_id":"sku-100","quantity":1,"idempotency_key":"test-key-0001"}
    first=client.post("/api/v1/orders",json=payload)
    second=client.post("/api/v1/orders",json=payload)
    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json()["replayed"] is True
    assert first.json()["order"]["id"] == second.json()["order"]["id"]

def test_controlled_payment_timeout(client):
    headers={"X-Scenario-Key":reference_main.ADMIN_KEY}
    enabled=client.post("/admin/scenarios/payment_timeout",json={"enabled":True},headers=headers)
    assert enabled.status_code == 200
    payload={"user_id":"user-456","product_id":"sku-200","quantity":1,"idempotency_key":"test-key-0002"}
    assert client.post("/api/v1/orders",json=payload).status_code == 504
    client.post("/admin/scenarios/reset",headers=headers)

def test_architecture_metadata_is_explicitly_labeled_as_simulation(client):
    response = client.get("/architecture")
    assert response.status_code == 200
    payload = response.json()
    assert payload["label"] == "controlled-simulation"
    assert payload["runtime"] == "single FastAPI process"
    assert "three-service" not in [item["name"] for item in payload["services"]]

def test_phase4_scenario_categories_are_available(client):
    headers={"X-Scenario-Key":reference_main.ADMIN_KEY}
    response = client.get("/admin/scenarios", headers=headers)
    assert response.status_code == 200
    ids = {item["id"] for item in response.json()}
    assert {"isolated_change", "two_service_change", "three_service_change",
            "breaking_api_change", "database_schema_change",
            "dependency_upgrade"}.issubset(ids)
