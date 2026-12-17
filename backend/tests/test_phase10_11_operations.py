"""Phases 10–11 and the assistant, on the real multi-language reference repository (PR 101 consistent, PR 102 provider-only).

Covers: deployment plan + solutions, assistant answers and documents, RED metrics/SLOs from spans, post-deploy verdicts,
rollout simulation, incident detection → classification → validated hypotheses → generated patch + test → approval →
corrective branch with passing test, lifecycle/MTTR, postmortem, MCP ticket capability (real MCP server), golden PR suite.
"""
import socket
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[2]
REPO = "changeradar-reference/reference-commerce"


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    from app.ai import llm_gateway
    from app.core.config import settings
    from app.db.base import Base
    from app.db.session import get_db, import_all_models
    from app.integrations.adapters.local_git import LocalGitAdapter
    from app.main import app

    git_root = tmp_path_factory.mktemp("git")
    subprocess.run([sys.executable, str(ROOT / "reference-app" / "scripts" / "create_pr_scenario.py"), str(git_root)], check=True, capture_output=True)
    mp = pytest.MonkeyPatch()
    mp.setattr(settings, "local_git_roots", str(git_root))
    mp.setattr(settings, "graph_database_path", str(tmp_path_factory.mktemp("g") / "graph.sqlite"))
    mp.setattr(settings, "mcp_allow_insecure_http", True)
    mp.setattr(llm_gateway, "llm_status", lambda *a, **k: {"configured": False, "available": False, "model": None, "error": None})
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
    client = TestClient(app)
    db = Session()
    ids = _seed(db, LocalGitAdapter(roots=str(git_root)))
    yield {"client": client, "db": db, "Session": Session, "git_root": git_root, **ids}
    app.dependency_overrides.clear()
    mp.undo()


def _seed(db, adapter):
    from app.models.application import Application, ChangeRecord
    from app.models.change_intelligence import ChangeIntelligenceAnalysis
    from app.services.change_intelligence_service import _caller_contract_facts, _collect_pr_fact_inputs
    from app.services.pr_facts import collect_pr_facts
    app = Application(name="reference-commerce", slug="reference-commerce", technology="Python, Node.js", criticality="High", owner="team")
    db.add(app); db.flush()
    out = {"app_id": app.id}
    for number in (101, 102):
        snap = adapter.get_pull_request(REPO, number)
        inputs, _ = _collect_pr_fact_inputs(adapter, REPO, snap)
        facts = collect_pr_facts(inputs)
        extra, _ = _caller_contract_facts(adapter, REPO, snap, facts, inputs)
        change = ChangeRecord(title=snap.title, application_id=app.id, description=snap.title)
        db.add(change); db.flush()
        a = ChangeIntelligenceAnalysis(change_record_id=change.id, provider="local_git", repository=REPO, external_number=number,
                                       external_url="local://", model_provider="deterministic", model_name="pr-facts-v1",
                                       heuristic_risk_score=70, heuristic_risk_level="High", summary=f"PR #{number} {snap.title}",
                                       semantic_change="", change_categories=["API contract"],
                                       affected_components=[{"component_name": "Payment"}], potential_impacts=[], risk_signals=[],
                                       test_recommendations=["Contract test for POST /api/payments/charge"], open_questions=[],
                                       evidence=[{"type": "pr_fact", **f} for f in facts + extra], confidence=0.8, limitations=[])
        db.add(a); db.flush()
        out[f"a{number}"] = a.id
    db.commit()
    return out


def _span(app_id, service, route, status, ms, at, peer=None):
    from app.models.phase9_10 import TelemetrySignal
    attrs = {"http.method": "POST", "http.route": route, "http.status_code": str(status), "duration_ms": ms, "span.kind": 3 if peer else 2}
    if peer:
        attrs["peer.service"] = peer
    return TelemetrySignal(application_id=app_id, service=service, signal_type="trace", severity="error" if status >= 500 else "info",
                           message=f"Span POST {route}", attributes=attrs, fingerprint="f", observed_at=at)


# ------------------------------------------------------------------------------------------------ plan + assistant
def test_deployment_plan_is_specific_to_each_pr(env):
    c = env["client"]
    p102 = c.get(f"/api/v1/assistant/deployment-plan/{env['a102']}").json()
    assert p102["decision"] == "blocked" and p102["strategy"] == "canary"
    assert "services/order/main.py" in p102["blockers"][0]["title"] and "currency" in p102["blockers"][0]["title"]
    assert p102["deploy_order"][0]["action"].startswith("Fix") and "currency" in p102["deploy_order"][0]["action"]
    assert any(g["scope"] == "POST /api/payments/charge" for g in p102["gates"])
    assert {d["doc_type"] for d in p102["documents_required"]} >= {"deployment_plan", "test_plan", "rollback_runbook", "release_notes"}
    p101 = c.get(f"/api/v1/assistant/deployment-plan/{env['a101']}").json()
    assert p101["decision"] == "ready" and not p101["blockers"]
    assert "first" in p101["deploy_order"][0]["action"] and "Order" in p101["deploy_order"][0]["action"]


def test_assistant_answers_cite_pr_facts_and_plan(env):
    r = env["client"].post("/api/v1/assistant/ask", json={"question": "What must be fixed in PR #102?", "application_id": env["app_id"]}).json()
    assert r["mode"] == "extractive" and r["intent"] == "fix" and r["analysis_id"] == env["a102"]
    assert "services/order/main.py" in r["answer"] and "currency" in r["answer"] and "[S" in r["answer"]
    assert any(s["type"] == "pr_fact" for s in r["sources"])
    r = env["client"].post("/api/v1/assistant/ask", json={"question": "How should we deploy PR #101?", "application_id": env["app_id"]}).json()
    assert "canary" in r["answer"] and "Order" in r["answer"]


def test_assistant_fallback_uses_the_requested_dependency_direction(env, monkeypatch):
    from app.services import assistant, dependency_graph, knowledge_service

    graph = {
        "nodes": [{"id": name, "name": name} for name in ("Search Service", "Catalog Service", "Web Service")],
        "edges": [
            {"source": "Search Service", "target": "Catalog Service", "label": "DEPENDS_ON"},
            {"source": "Web Service", "target": "Search Service", "label": "DEPENDS_ON"},
        ],
    }
    monkeypatch.setattr(dependency_graph, "get_application_graph", lambda _app_id: graph)
    monkeypatch.setattr(knowledge_service, "hybrid_search", lambda *args, **kwargs: [])
    monkeypatch.setattr(assistant, "complete", lambda *args, **kwargs: (None, None))

    for question, expected in (
        ("Which services depend on Search Service?", "Search Service is used by: Web Service."),
        ("What does Search Service depend on?", "Search Service depends on: Catalog Service."),
    ):
        response = env["client"].post(
            "/api/v1/assistant/ask", json={"question": question, "application_id": env["app_id"]},
        ).json()
        assert response["mode"] == "extractive"
        assert response["answer"].startswith(expected)
        assert response["sources"][0]["type"] == "architecture"


def test_assistant_returns_cited_model_response(env, monkeypatch):
    from app.services import assistant

    monkeypatch.setattr(assistant, "complete", lambda *_args, **_kwargs: ("Model-generated answer. [S1]", "test-model"))
    response = env["client"].post(
        "/api/v1/assistant/ask",
        json={"question": "What must be fixed in PR #102?", "application_id": env["app_id"]},
    ).json()

    assert response["mode"] == "llm"
    assert response["model"] == "test-model"
    assert response["answer"] == "Model-generated answer. [S1]"
    assert response["fallback_reason"] is None


def test_assistant_explains_rate_limited_fallback(env, monkeypatch):
    from app.ai import llm_gateway
    from app.services import assistant

    monkeypatch.setattr(assistant, "complete", lambda *_args, **_kwargs: (None, None))
    monkeypatch.setattr(
        llm_gateway,
        "llm_status",
        lambda *a, **k: {"configured": True, "available": False, "model": "openrouter:test", "error": "RateLimitError: throttled"},
    )
    response = env["client"].post(
        "/api/v1/assistant/ask",
        json={"question": "What must be fixed in PR #102?", "application_id": env["app_id"]},
    ).json()

    assert response["mode"] == "extractive"
    assert "rate-limited" in response["fallback_reason"]


def test_required_documents_are_generated_indexed_and_downloadable(env):
    c = env["client"]
    created = c.post(f"/api/v1/assistant/documents/required/{env['a102']}").json()["created"]
    assert {d["doc_type"] for d in created} >= {"deployment_plan", "rollback_runbook"}
    plan_doc = next(d for d in created if d["doc_type"] == "deployment_plan")
    full = c.get(f"/api/v1/assistant/documents/{plan_doc['id']}").json()
    assert "services/order/main.py" in full["content_md"] and "## Rollout and gates" in full["content_md"]
    docx = c.get(f"/api/v1/assistant/documents/{plan_doc['id']}/download?format=docx")
    assert docx.status_code == 200 and docx.content[:2] == b"PK"
    again = c.get(f"/api/v1/assistant/deployment-plan/{env['a102']}").json()
    assert all(d["document_id"] for d in again["documents_required"])


# ------------------------------------------------------------------------------------------------ observability
def test_red_metrics_slo_and_call_map_from_spans(env):
    from app.models.phase10_12 import ObservabilitySource
    db, app_id = env["db"], env["app_id"]
    now = datetime.now(timezone.utc)
    db.add(ObservabilitySource(application_id=app_id, kind="otlp", name="otel", slo_availability=99.0, slo_latency_ms=300))
    rows = [_span(app_id, "catalog-service", "/api/catalog/products", 200, 10 + i, now - timedelta(minutes=3)) for i in range(18)]
    rows += [_span(app_id, "catalog-service", "/api/catalog/products", 500, 400, now - timedelta(minutes=2)) for _ in range(2)]
    rows += [_span(app_id, "gateway-service", "/api/catalog/products", 200, 20, now - timedelta(minutes=2), peer="catalog-service") for _ in range(4)]
    db.add_all(rows); db.commit()
    o = env["client"].get(f"/api/v1/observability/applications/{app_id}/overview?window_minutes=30").json()
    cat = next(s for s in o["services"] if s["service"] == "catalog-service")
    assert cat["requests"] == 20 and cat["errors"] == 2 and cat["error_rate"] == 10.0 and cat["status"] == "breaching"
    assert cat["p95_ms"] == 400 and o["slo"]["availability"] == 99.0
    assert {"source": "gateway-service", "target": "catalog-service", "requests": 4, "error_rate": 0.0, "p95_ms": 20.0} in o["calls"]
    assert o["routes"][0]["route"] == "POST /api/catalog/products"


# ------------------------------------------------------------------------------------------------ deployments + incidents
def test_deploy_pr102_then_detect_investigate_patch_and_heal(env):
    c, db, app_id = env["client"], env["db"], env["app_id"]
    now = datetime.now(timezone.utc)
    # healthy baseline before the deployment
    base = [_span(app_id, "order-service", "/api/orders", 200, 30, now - timedelta(minutes=40 - i)) for i in range(20)]
    base += [_span(app_id, "order-service", "/api/payments/charge", 200, 15, now - timedelta(minutes=40 - i), peer="payment-service") for i in range(20)]
    db.add_all(base); db.commit()
    dep = c.post("/api/v1/operations/deployments", json={"application_id": app_id, "environment": "staging", "version": "pr-102",
                                                         "status": "succeeded", "repository": REPO, "pr_number": 102,
                                                         "started_at": (now - timedelta(minutes=10)).isoformat()}).json()
    assert dep["change_analysis_id"] == env["a102"]
    after = [_span(app_id, "order-service", "/api/orders", 502, 35, now - timedelta(minutes=8 - i * 0.5)) for i in range(12)]
    after += [_span(app_id, "order-service", "/api/payments/charge", 400, 12, now - timedelta(minutes=8 - i * 0.5), peer="payment-service") for i in range(12)]
    db.add_all(after); db.commit()

    verdict = c.post(f"/api/v1/operations/deployments/{dep['id']}/evaluate?window_minutes=10").json()
    assert verdict["verdict"] == "degraded" and any("order-service" in f for f in verdict["findings"])
    sim = c.post(f"/api/v1/operations/simulate/{env['a102']}").json()
    assert sim["decision"] == "blocked" and sim["stages"][0]["traffic_percent"] == 5 and sim["blockers"]

    detected = c.post(f"/api/v1/incidents/detect?application_id={app_id}&window_minutes=10").json()
    assert len(detected["opened"]) == 1
    inc = c.get(f"/api/v1/incidents/{detected['opened'][0]}").json()
    assert inc["classification"] == "api_contract_break" and inc["deployment_id"] == dep["id"] and inc["change_analysis_id"] == env["a102"]
    top = inc["hypotheses"][0]
    assert top["status"] == "supported" and "services/order/main.py" in top["statement"] and "currency" in top["statement"]
    kinds = {r["kind"]: r for r in inc["remediations"]}
    assert {"rollback", "patch"} <= set(kinds)
    patch = kinds["patch"]
    assert '"currency": getattr(req, "currency", None) or DEFAULT_CURRENCY' in patch["patch_diff"] and '"INR"' in patch["patch_diff"]
    assert "def test_currency_is_sent" in patch["test_code"]

    assert c.post(f"/api/v1/incidents/remediations/{patch['id']}/execute").status_code == 409  # approval first
    assert c.post(f"/api/v1/incidents/remediations/{patch['id']}/decision", json={"decision": "approve"}).json()["status"] == "approved"
    done = c.post(f"/api/v1/incidents/remediations/{patch['id']}/execute").json()
    assert done["status"] == "executed" and done["execution_result"]["pushed"] is False
    assert all(t["passed"] for t in done["execution_result"]["tests"]), done["execution_result"]["tests"]
    repo = env["git_root"] / REPO
    branch = done["branch_name"]
    shown = subprocess.run(["git", "-C", str(repo), "show", f"{branch}:services/order/main.py"], capture_output=True, text=True, check=True).stdout
    assert '"currency": getattr(req, "currency", None) or DEFAULT_CURRENCY' in shown

    acked = c.post(f"/api/v1/incidents/{inc['id']}/status", json={"status": "acknowledged"}).json()
    assert acked["status"] == "investigating" and acked["acknowledged_at"]
    for status in ("mitigated", "resolved"):
        assert c.post(f"/api/v1/incidents/{inc['id']}/status", json={"status": status}).json()["status"] == status
    assert c.post(f"/api/v1/incidents/{inc['id']}/status", json={"status": "open"}).status_code == 409
    pm = c.post(f"/api/v1/incidents/{inc['id']}/postmortem").json()
    assert "api_contract_break" in pm["content_md"] and branch in pm["content_md"]
    stats = c.get(f"/api/v1/incidents/stats?application_id={app_id}").json()
    assert stats["open"] == 0 and stats["mttr_minutes"] is not None
    dora = c.get(f"/api/v1/operations/dora?application_id={app_id}").json()
    assert dora["deployments"] == 1 and dora["change_failure_rate"] == 100.0


# ------------------------------------------------------------------------------------------------ MCP capability
def _free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close(); return port


def test_incident_ticket_through_bound_mcp_tool(env, tmp_path):
    from app.models.phase9_10 import IncidentRecord
    c, db = env["client"], env["db"]
    port = _free_port()
    proc = subprocess.Popen([sys.executable, str(ROOT / "backend" / "scripts" / "ops_tools_mcp_server.py"), "--port", str(port), "--data", str(tmp_path)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close(); break
            except OSError:
                time.sleep(0.2)
        server = c.post("/api/v1/mcp/servers", json={"name": "ops", "url": f"http://127.0.0.1:{port}/mcp", "allowed_tools": ["create_ticket"]}).json()
        caps = {x["capability"]: x for x in c.get("/api/v1/mcp/capabilities").json()}
        assert caps["tickets.create"]["binding"] is None and caps["tickets.create"]["used_by"] == "Incidents"
        assert c.post("/api/v1/mcp/bindings", json={"capability": "tickets.create", "server_id": server["id"], "tool_name": "send_notification"}).status_code == 409
        b = c.post("/api/v1/mcp/bindings", json={"capability": "tickets.create", "server_id": server["id"], "tool_name": "create_ticket",
                                                 "argument_map": {"title": "{title}", "description": "{description}", "severity": "{severity}"}}).json()
        inc = IncidentRecord(application_id=env["app_id"], title="order-service: 5xx", severity="SEV2", status="open", summary="s",
                             root_cause_hypothesis="h", impacted_components=[], evidence=[], source_signal_ids=[])
        db.add(inc); db.commit()
        r = c.post(f"/api/v1/incidents/{inc.id}/ticket").json()
        assert r["ticket_ref"].startswith("OPS-") and r["via"] == "ops/create_ticket"
        assert "[SEV2] order-service: 5xx" in (tmp_path / "tickets.jsonl").read_text()
        assert c.get("/api/v1/mcp/capabilities").json()[0]["binding"]["last_status"] == "OK"
        assert c.delete(f"/api/v1/mcp/bindings/{b['id']}").json()["deleted"]
    finally:
        proc.terminate()


# ------------------------------------------------------------------------------------------------ golden dataset
def test_golden_pr_suite_scores_live_plans_against_ground_truth(env):
    c = env["client"]
    run = c.post("/api/v1/quality/evaluate", json={"suite": "pr", "dataset": "reference"}).json()
    assert run["pass_rate"] == 1.0, [x for x in run["cases"] if not x["passed"]]
    assert run["summary"]["decision"] == 1.0 and run["summary"]["blocker_recall"] == 1.0
    hist = c.get("/api/v1/quality/runs?suite=pr").json()
    assert hist[0]["failing"] == [] and hist[0]["cases"] == 2


def test_quality_metrics_reward_grounded_answers():
    from app.services.quality_eval import faithfulness, token_f1
    assert token_f1("order-service must send currency", "order-service must send currency") == 1.0
    assert token_f1("unrelated words here", "order-service must send currency") == 0.0
    sources = [{"id": "S1", "title": "postmortem", "excerpt": "order-service was not updated and every checkout failed with HTTP 400"}]
    assert faithfulness("Every checkout failed with HTTP 400 because order-service was not updated [S1].", sources) == 1.0
    assert faithfulness("The database ran out of disk space on Tuesday night [S1].", sources) == 0.0


# ------------------------------------------------------------------------------------------------ release outcomes → knowledge
def test_release_outcome_needs_human_approval_before_reaching_knowledge(env, monkeypatch):
    c = env["client"]
    from app.services import knowledge_service
    ingested = []
    monkeypatch.setattr(knowledge_service, "ingest_document", lambda db, **kw: ingested.append(kw) or {"id": kw["document_id"], "chunks": 1})
    # not deployed: drafted from change intelligence only, says so instead of inventing metrics
    r101 = c.post("/api/v1/knowledge/outcomes", json={"analysis_id": env["a101"]}).json()
    assert r101["status"] == "pending_approval" and r101["outcome"] == "not_deployed"
    assert "no deployment of this PR was observed" in r101["content_md"] and "## What changed (PR facts)" in r101["content_md"]
    assert any("Review release record" in t["title"] for t in c.get("/api/v1/tasks?status=open").json())
    assert c.post(f"/api/v1/knowledge/outcomes/{r101['id']}/decision", json={"decision": "reject"}).status_code == 422  # reason required
    rej = c.post(f"/api/v1/knowledge/outcomes/{r101['id']}/decision", json={"decision": "reject", "comment": "PR never released"}).json()
    assert rej["status"] == "rejected" and rej["knowledge_document_id"] is None and not ingested
    assert c.patch(f"/api/v1/knowledge/outcomes/{r101['id']}", json={"lessons": "x"}).status_code == 409
    # deployed PR-102 (degraded verdict + incident from the earlier test): drafted automatically with real metrics
    drafts = [r for r in c.get("/api/v1/knowledge/outcomes?status=pending_approval").json() if r["analysis_id"] == env["a102"]]
    rec = drafts[0] if drafts else c.post("/api/v1/knowledge/outcomes", json={"analysis_id": env["a102"]}).json()
    assert rec["outcome"] in ("degraded", "failed") and rec["facts"]["deployment"]["version"] == "pr-102"
    assert "| payment-service |" in rec["content_md"] or "Rejected (contract 4xx)" in rec["content_md"]
    assert rec["facts"]["incidents"], "the incident linked to the deployment must be in the record"
    edited = c.patch(f"/api/v1/knowledge/outcomes/{rec['id']}", json={"root_cause": "order-service did not send currency to POST /api/payments/charge",
                                                                       "lessons": "Ship the caller change first.", "confirmed_impacted": ["order-service", "payment-service"]}).json()
    assert "Ship the caller change first." in edited["content_md"] and "did not send currency" in edited["content_md"]
    assert c.patch(f"/api/v1/knowledge/outcomes/{rec['id']}", json={"outcome": "great"}).status_code == 422
    ok = c.post(f"/api/v1/knowledge/outcomes/{rec['id']}/decision", json={"decision": "approve", "comment": "confirmed in postmortem"}).json()
    assert ok["status"] == "approved" and ok["knowledge_document_id"].endswith("-pr102")
    doc = ingested[-1]
    assert doc["source_type"] == "incident" and doc["metadata"]["kind"] == "release_outcome" and "Ship the caller change first." in doc["text"]
    case = next(x for x in c.get("/api/v1/quality/cases?suite=pr").json() if x["id"] == ok["golden_case_id"])
    assert case["expected"]["breaking"] and "order-service" in case["expected"]["impacted_services"] and case["source"] == "approved release record"
    assert c.post(f"/api/v1/knowledge/outcomes/{rec['id']}/decision", json={"decision": "approve"}).status_code == 409
    assert not any("Review release record for" in t["title"] and "102" in t["title"] for t in c.get("/api/v1/tasks?status=open").json())


def test_release_outcome_title_follows_reviewer_outcome():
    from types import SimpleNamespace
    from app.services import release_outcome as ro

    rec = SimpleNamespace(status="pending_approval", outcome="not_deployed", title="Release record: PR #1 x — not deployed",
                          content_md="# Release record: PR #1 x — not deployed\n\n## Root cause\nnone\n\n## Lessons learned\nnone", facts={},
                          root_cause=None, lessons=None, confirmed_impacted=[])

    class DB:
        def get(self, *_): return rec
        def commit(self): pass
        def refresh(self, _): pass

    ro.update(DB(), "id", {"outcome": "degraded", "confirmed_impacted": ["notification-service"]})
    assert rec.title.endswith("— degraded") and "— degraded" in rec.content_md
    assert "## Confirmed impact (reviewer)\nnotification-service" in rec.content_md
