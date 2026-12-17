"""Phase 12: authentication, RBAC, tenant isolation, API tokens, hardening, audit, enterprise connectors, backup/restore."""
import socket
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[2]
PASSWORD = "Correct-Horse-42x"
CSRF = {"X-Requested-With": "ChangeRadar"}


@pytest.fixture()
def sec(tmp_path, monkeypatch):
    from app.core import security
    from app.core.config import settings
    from app.db.base import Base
    from app.db.session import get_db, import_all_models
    from app.main import app

    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "auth_secret_key", "test-secret-key-0123456789")
    monkeypatch.setattr(security, "_attempts", {})
    import_all_models()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, autoflush=False)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()
    app.dependency_overrides[get_db] = override
    yield {"app": app, "Session": Session}
    app.dependency_overrides.clear()


def _client(sec):
    return TestClient(sec["app"])


def _setup(sec):
    from app.models.application import Application
    with sec["Session"]() as db:  # created before authentication existed → adopted by the first organization
        db.add(Application(name="Legacy", slug="legacy")); db.commit()
    c = _client(sec)
    assert c.get("/api/v1/auth/status").json() == {"auth_enabled": True, "needs_setup": True}
    assert c.post("/api/v1/auth/setup", json={"organization": "Acme", "name": "Ada", "email": "ada@acme.test", "password": "short"}).status_code == 422
    r = c.post("/api/v1/auth/setup", json={"organization": "Acme", "name": "Ada", "email": "ada@acme.test", "password": PASSWORD})
    assert r.status_code == 201 and r.json()["user"]["role"] == "admin"
    return c


def test_setup_login_session_csrf_and_lockout(sec):
    c = _setup(sec)
    assert c.post("/api/v1/auth/setup", json={"organization": "Other org", "name": "Xavier", "email": "x@x.test", "password": PASSWORD}).status_code == 409
    assert [a["name"] for a in c.get("/api/v1/applications").json()] == ["Legacy"]  # adopted
    assert c.post("/api/v1/applications", json={"name": "Shop", "slug": "shop"}).status_code == 403  # cookie write without CSRF header
    assert c.post("/api/v1/applications", json={"name": "Shop", "slug": "shop"}, headers=CSRF).status_code == 201
    anon = _client(sec)
    assert anon.get("/api/v1/applications").status_code == 401
    assert anon.get("/api/v1/health").status_code == 200
    for _ in range(5):
        assert anon.post("/api/v1/auth/login", json={"email": "ada@acme.test", "password": "wrong-password"}).status_code == 401
    assert anon.post("/api/v1/auth/login", json={"email": "ada@acme.test", "password": PASSWORD}).status_code == 423
    r = c.get("/api/v1/applications")
    for header in ("X-Content-Type-Options", "X-Frame-Options", "Content-Security-Policy", "Referrer-Policy"):
        assert header in r.headers
    audit = c.get("/api/v1/audit").json()
    assert any(a["action"] == "POST /api/v1/applications" and a["actor"] == "ada@acme.test" for a in audit)


def test_roles_restrict_writes_and_admin_areas(sec):
    admin = _setup(sec)
    for role in ("viewer", "engineer"):
        assert admin.post("/api/v1/auth/users", headers=CSRF, json={"name": role, "email": f"{role}@acme.test", "role": role, "password": PASSWORD}).status_code == 201
    viewer, engineer = _client(sec), _client(sec)
    token = viewer.post("/api/v1/auth/login", json={"email": "viewer@acme.test", "password": PASSWORD}).json()["token"]
    engineer.post("/api/v1/auth/login", json={"email": "engineer@acme.test", "password": PASSWORD})
    assert viewer.get("/api/v1/applications").status_code == 200
    assert viewer.post("/api/v1/applications", headers=CSRF, json={"name": "Viewer app", "slug": "viewer-app"}).status_code == 403
    bearer = _client(sec)  # API clients send the session as a bearer token instead of a cookie (no CSRF header needed)
    assert bearer.get("/api/v1/applications", headers={"Authorization": f"Bearer {token}"}).status_code == 200
    assert engineer.post("/api/v1/applications", headers=CSRF, json={"name": "Engine", "slug": "engine"}).status_code == 201
    assert engineer.get("/api/v1/auth/users").status_code == 403
    assert engineer.post("/api/v1/mcp/servers", headers=CSRF, json={"name": "m", "url": "https://mcp.example/mcp"}).status_code == 403
    me = admin.get("/api/v1/auth/me").json()
    assert admin.patch(f"/api/v1/auth/users/{me['user']['id']}", headers=CSRF, json={"role": "viewer"}).status_code == 409


def test_tenant_isolation_between_organizations(sec):
    from app.core.security import hash_password
    from app.core.tenancy import system_context
    from app.models.organization import Organization
    from app.models.phase10_12 import User
    acme = _setup(sec)
    app_id = acme.post("/api/v1/applications", headers=CSRF, json={"name": "Shop", "slug": "shop"}).json()["id"]
    acme.post("/api/v1/operations/deployments", headers=CSRF, json={"application_id": app_id, "environment": "prod", "version": "1.0", "status": "succeeded"})
    with sec["Session"]() as db, system_context():
        org = Organization(name="Globex", slug="globex"); db.add(org); db.flush()
        db.add(User(organization_id=org.id, email="hank@globex.test", name="Hank", role="admin", password_hash=hash_password(PASSWORD))); db.commit()
    globex = _client(sec)
    globex.post("/api/v1/auth/login", json={"email": "hank@globex.test", "password": PASSWORD})
    assert globex.get("/api/v1/applications").json() == []
    assert globex.get(f"/api/v1/overview?application_id={app_id}").status_code == 404
    assert globex.get(f"/api/v1/operations/deployments?application_id={app_id}").json() == []
    assert globex.post("/api/v1/operations/deployments", headers=CSRF, json={"application_id": app_id, "environment": "prod", "version": "x", "status": "failed"}).status_code == 404
    assert globex.get("/api/v1/auth/users").json()[0]["email"] == "hank@globex.test" and len(globex.get("/api/v1/auth/users").json()) == 1
    same_slug = globex.post("/api/v1/applications", headers=CSRF, json={"name": "Shop", "slug": "shop"})
    assert same_slug.status_code == 201 and same_slug.json()["id"] != app_id  # slugs are unique per organization
    assert len(acme.get("/api/v1/applications").json()) == 2  # Legacy + Shop, not Globex's Shop


def test_api_tokens_ingest_scope_and_revocation(sec):
    admin = _setup(sec)
    app_id = admin.post("/api/v1/applications", headers=CSRF, json={"name": "Shop", "slug": "shop"}).json()["id"]
    ingest = admin.post("/api/v1/auth/tokens", headers=CSRF, json={"name": "otel", "scope": "ingest"}).json()
    api = admin.post("/api/v1/auth/tokens", headers=CSRF, json={"name": "mcp", "scope": "api", "role": "viewer"}).json()
    assert ingest["token"].startswith("crk_") and "token" not in admin.get("/api/v1/auth/tokens").json()[0]
    bot = _client(sec)
    h = {"Authorization": f"Bearer {ingest['token']}"}
    assert bot.post("/api/v1/operations/deployments", headers=h, json={"application_id": app_id, "environment": "prod", "version": "2", "status": "succeeded"}).status_code == 201
    assert bot.get("/api/v1/applications", headers=h).status_code == 403
    h2 = {"Authorization": f"Bearer {api['token']}"}
    assert bot.get("/api/v1/applications", headers=h2).status_code == 200
    assert bot.post("/api/v1/applications", headers=h2, json={"name": "Nope app", "slug": "nope-app"}).status_code == 403
    admin.delete(f"/api/v1/auth/tokens/{api['id']}", headers=CSRF)
    assert bot.get("/api/v1/applications", headers=h2).status_code == 401


def test_enterprise_connectors_against_simulators(monkeypatch):
    import importlib.util
    from app.core.config import settings
    from app.integrations.enterprise import ConnectorError, connector_for
    spec = importlib.util.spec_from_file_location("sims", ROOT / "backend" / "scripts" / "enterprise_simulators.py")
    ports = []
    for _ in range(2):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); ports.append(s.getsockname()[1]); s.close()
    import sys
    argv = sys.argv; sys.argv = ["sims"]
    sims = importlib.util.module_from_spec(spec); spec.loader.exec_module(sims)
    sys.argv = argv
    servers = sims.serve(*ports)
    try:
        monkeypatch.setenv("SAP_USERNAME", "sapuser"); monkeypatch.setenv("SAP_PASSWORD", "sappass")
        sap = connector_for("sap_odata", f"http://127.0.0.1:{ports[0]}").inventory()
        assert {c["name"] for c in sap["components"]} == {"ZSD_SALESORDER_SRV", "ZMM_STOCK_SRV"}
        assert sap["components"][0]["metadata"]["entity_sets"] == ["SalesOrderItemSet", "SalesOrderSet"]
        assert sap["changes"][0]["id"] == "DEVK900123"
        monkeypatch.setenv("SAP_PASSWORD", "wrong")
        with pytest.raises(ConnectorError):
            connector_for("sap_odata", f"http://127.0.0.1:{ports[0]}").test()
        monkeypatch.setenv("PEGA_CLIENT_ID", "cr-client"); monkeypatch.setenv("PEGA_CLIENT_SECRET", "cr-secret")
        pega = connector_for("pega_dx", f"http://127.0.0.1:{ports[1]}", {"application": "CustomerService"}).inventory()
        assert [c["name"] for c in pega["components"]] == ["Complaint", "Refund request"]
        assert pega["deployments"][0]["version"] == "01.01.07" and pega["deployments"][0]["environment"] == "Production"
    finally:
        for s in servers:
            s.shutdown()


def test_backup_verify_and_restore_roundtrip(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.services import operations_admin as ops
    db_file = tmp_path / "live.db"
    con = sqlite3.connect(db_file); con.execute("create table t (v text)"); con.execute("insert into t values ('before')"); con.commit(); con.close()
    monkeypatch.setattr(settings, "database_url", f"sqlite:///{db_file}")
    monkeypatch.setattr(settings, "graph_database_path", str(tmp_path / "graph.sqlite"))
    monkeypatch.setattr(settings, "langgraph_checkpoint_path", str(tmp_path / "cp.sqlite"))
    monkeypatch.setattr(settings, "chroma_persist_directory", str(tmp_path / "chroma"))
    monkeypatch.setattr(settings, "backup_directory", str(tmp_path / "backups"))
    (tmp_path / "chroma").mkdir(); (tmp_path / "chroma" / "index.bin").write_bytes(b"vectors")
    made = ops.create_backup("test")
    name = Path(made["file"]).name
    assert ops.verify_backup(name)["valid"] and ops.list_backups()[0]["file"] == name
    con = sqlite3.connect(db_file); con.execute("update t set v='after'"); con.commit(); con.close()
    ops.restore_backup(name)
    assert sqlite3.connect(db_file).execute("select v from t").fetchone()[0] == "before"
    with pytest.raises(FileNotFoundError):
        ops.verify_backup("../../etc/passwd")
