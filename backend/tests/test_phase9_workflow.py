"""Phase 9 validation: checkpoint recovery, process-crash resume, human approval, PR grounding, external MCP."""
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

BACKEND = Path(__file__).resolve().parents[1]

PR_FACTS = [
    {"id": "F1", "kind": "endpoint_added", "file": "order-service/src/main/java/com/x/OrdersController.java", "symbol": "placeOrder", "line": 64,
     "detail": "Adds POST /api/orders/place handled by `placeOrder`", "data": {"method": "POST", "path": "/api/orders/place", "request_fields": ["couponCode", "cartTotal"], "response_fields": ["orderId", "orderStatus"]}},
    {"id": "F2", "kind": "outbound_call_added", "file": "order-service/src/main/java/com/x/OrdersController.java", "symbol": "placeOrder", "line": 77,
     "detail": "`placeOrder` calls {cartServiceUrl}/api/cart/checkout/preview", "data": {"route": "/api/cart/checkout/preview", "target": "{cartServiceUrl}/api/cart/checkout/preview", "client": "http_client_uri", "method_hint": "POST"}},
    {"id": "F3", "kind": "call_target_missing", "file": "order-service/src/main/java/com/x/OrdersController.java", "symbol": "placeOrder", "line": 77,
     "detail": "/api/cart/checkout/preview (called by `placeOrder`) is not declared anywhere on the target branch", "data": {"route": "/api/cart/checkout/preview"}},
]
EVIDENCE = {"repository": "acme/shop", "pull_request": 4, "title": "Add order placement", "pr_facts": PR_FACTS,
            "evidence": [{"file": "order-service/src/main/java/com/x/OrdersController.java"}], "heuristic_risk_score": 72, "heuristic_risk_level": "High"}


@pytest.fixture()
def ri(tmp_path, monkeypatch):
    from app.ai.agents import release_intelligence as module
    from app.core.config import settings

    monkeypatch.setattr(settings, "langgraph_checkpoint_path", str(tmp_path / "checkpoints.sqlite"))
    monkeypatch.setattr(settings, "ai_deterministic_fallback", True)

    def unavailable(*_args, **_kwargs):
        raise ConnectionError("model unreachable in test")

    monkeypatch.setattr(module, "get_structured_output_model", unavailable)
    module.reset_durable_graph_cache()
    yield module
    module.reset_durable_graph_cache()


def test_run_pauses_for_human_approval_and_applies_decision(ri):
    status = ri.start_run("t-approve", EVIDENCE)
    assert status["awaiting_approval"] and status["pending_nodes"] == ["human_approval"]
    assert status["completed_specialists"] == list(ri.SPECIALIST_KEYS)
    assert status["combined"]["mode"] == "deterministic_pr_facts"
    final = ri.submit_decision("t-approve", {"decision": "approved", "reviewer": "lead", "comment": "ok"})
    assert final["decision"]["decision"] == "approved" and not final["pending_nodes"]


def test_specialist_output_is_pr_specific(ri):
    combined = ri.start_run("t-grounding", EVIDENCE)["combined"]
    recs = [r["recommendation"] for r in combined["recommendations"]]
    assert recs and all(any(tok in r for tok in ("/api/", "placeOrder", "OrdersController", "[F")) for r in recs)
    assert any("/api/cart/checkout/preview" in r for r in recs)


def test_generic_model_statements_are_removed(ri):
    payload = {"summary": "s", "findings": ["Add more unit tests.", "`placeOrder` lacks a timeout [F2]"],
               "recommendations": ["Monitor the system.", "Gate /api/orders/place behind a flag"], "confidence": 0.8, "limitations": []}
    grounded = ri.ground_specialist(payload, EVIDENCE)
    assert grounded["findings"] == ["`placeOrder` lacks a timeout [F2]"]
    assert grounded["recommendations"] == ["Gate /api/orders/place behind a flag"]
    assert any("2 statement(s) were removed" in lim for lim in grounded["limitations"])


def test_failed_run_resumes_from_checkpoint_without_rerunning_completed_specialists(ri, monkeypatch):
    calls = {}
    original = ri.deterministic_specialist
    state = {"fail": True}

    def flaky(key, evidence):
        calls[key] = calls.get(key, 0) + 1
        if key == "risk" and state["fail"]:
            # crash only after the other five finished, so the checkpoint holds them (otherwise LangGraph cancels
            # still-running siblings and the test would depend on timing)
            deadline = time.time() + 20
            while sum(1 for k in ri.SPECIALIST_KEYS if k != "risk" and calls.get(k)) < 5 and time.time() < deadline:
                time.sleep(0.02)
            time.sleep(0.2)
            raise RuntimeError("simulated risk specialist crash")
        return original(key, evidence)

    monkeypatch.setattr(ri, "deterministic_specialist", flaky)
    with pytest.raises(RuntimeError):
        ri.start_run("t-recover", EVIDENCE)
    before = ri.thread_status("t-recover")
    assert "risk" not in before["completed_specialists"] and len(before["completed_specialists"]) == 5
    assert "risk_specialist" in before["pending_nodes"]
    state["fail"] = False
    after = ri.resume_run("t-recover")
    assert after["awaiting_approval"] and after["completed_specialists"] == list(ri.SPECIALIST_KEYS)
    assert calls["risk"] == 2 and all(calls[k] == 1 for k in ri.SPECIALIST_KEYS if k != "risk")


def test_invalid_decision_is_rejected_and_run_stays_paused(ri):
    ri.start_run("t-invalid", EVIDENCE)
    with pytest.raises(ValueError):
        ri.submit_decision("t-invalid", {"decision": "maybe"})
    assert ri.thread_status("t-invalid")["awaiting_approval"]


def test_process_crash_mid_run_resumes_in_new_process(ri, tmp_path):
    """A worker process is SIGKILLed while one specialist is still running; a new process resumes."""
    ckpt = tmp_path / "checkpoints.sqlite"
    script = tmp_path / "worker.py"
    script.write_text(textwrap.dedent(f"""
        import sys, time, json
        sys.path.insert(0, {str(BACKEND)!r})
        from app.core.config import settings
        settings.langgraph_checkpoint_path = {str(ckpt)!r}
        settings.ai_deterministic_fallback = True
        from app.ai.agents import release_intelligence as ri
        def unavailable(*a, **k): raise ConnectionError("no model")
        ri.get_structured_output_model = unavailable
        original = ri.deterministic_specialist
        def slow(key, evidence):
            if key == "release":
                time.sleep(60)
            return original(key, evidence)
        ri.deterministic_specialist = slow
        ri.start_run("t-crash", json.loads(sys.argv[1]))
    """))
    import json
    proc = subprocess.Popen([sys.executable, str(script), json.dumps(EVIDENCE)], cwd=str(BACKEND))
    try:
        deadline = time.time() + 40
        while time.time() < deadline:
            time.sleep(0.5)
            if ckpt.exists():
                try:
                    if len(ri.thread_status("t-crash")["completed_specialists"]) == 5:
                        break
                except Exception:
                    pass
        else:
            pytest.fail("worker did not checkpoint five specialists in time")
        proc.kill()  # abrupt termination on both Unix and Windows
        proc.wait(timeout=10)
    finally:
        if proc.poll() is None:
            proc.kill()
    before = ri.thread_status("t-crash")
    assert "release" not in before["completed_specialists"]
    after = ri.resume_run("t-crash")
    assert after["awaiting_approval"] and after["completed_specialists"] == list(ri.SPECIALIST_KEYS)


# --------------------------------------------------------------------------- API-level approval
@pytest.fixture()
def api(tmp_path, monkeypatch, ri):
    from app.db.migrations import upgrade_database
    from app.db.session import get_db
    from app.main import app

    engine = create_engine(f"sqlite:///{tmp_path / 'api.db'}", connect_args={"check_same_thread": False})
    upgrade_database(engine)
    Session = sessionmaker(bind=engine)

    def override():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override
    yield TestClient(app), Session
    app.dependency_overrides.clear()


def _seed_analysis(Session):
    from app.models.application import ChangeRecord
    from app.models.change_intelligence import ChangeIntelligenceAnalysis

    db = Session()
    change = ChangeRecord(title="Add order placement", change_type="Pull Request", description="d", risk_score=72, risk_level="High", status="AI analyzed")
    db.add(change)
    db.flush()
    a = ChangeIntelligenceAnalysis(change_record_id=change.id, provider="local_git", repository="acme/shop", external_number=4, external_url="u",
                                   model_provider="deterministic", model_name="pr-facts-v1", heuristic_risk_score=72, heuristic_risk_level="High",
                                   summary="s", semantic_change="s", change_categories=[], affected_components=[], potential_impacts=[], risk_signals=[],
                                   test_recommendations=[], open_questions=[], evidence=[{"type": "pr_fact", **f} for f in PR_FACTS], confidence=0.7, limitations=[])
    db.add(a)
    db.commit()
    return a.id


def test_api_approval_lifecycle(api, ri):
    client, Session = api
    analysis_id = _seed_analysis(Session)
    started = client.post(f"/api/v1/release-intelligence/analyze/{analysis_id}").json()
    assert started["status"] == "running"
    run = client.get(f"/api/v1/release-intelligence/runs/{started['id']}").json()
    assert run["status"] == "awaiting_approval" and run["thread_id"]
    assert client.post(f"/api/v1/release-intelligence/runs/{run['id']}/resume").status_code == 409
    detail = client.get(f"/api/v1/release-intelligence/runs/{run['id']}").json()
    assert detail["checkpoint"]["pending_nodes"] == ["human_approval"]
    assert set(detail["specialist_results"]) == set(ri.SPECIALIST_KEYS)
    assert client.post(f"/api/v1/release-intelligence/runs/{run['id']}/decision", json={"decision": "nope", "reviewer": "x1"}).status_code == 422
    done = client.post(f"/api/v1/release-intelligence/runs/{run['id']}/decision",
                       json={"decision": "rejected", "reviewer": "release-lead", "comment": "deploy cart first"}).json()
    assert done["status"] == "rejected" and done["decided_by"] == "release-lead" and done["decided_at"]
    assert client.post(f"/api/v1/release-intelligence/runs/{run['id']}/decision", json={"decision": "approved", "reviewer": "x1"}).status_code == 409


def test_running_agent_review_reads_partial_checkpoint_and_filters_by_analysis(api, ri):
    from app.models.phase9_10 import ReleaseIntelligenceRun

    client, Session = api
    analysis_id = _seed_analysis(Session)
    other_analysis_id = _seed_analysis(Session)
    with Session() as db:
        row = ReleaseIntelligenceRun(change_analysis_id=analysis_id, status="running", thread_id="t-live")
        db.add(row)
        db.add(ReleaseIntelligenceRun(change_analysis_id=other_analysis_id, status="awaiting_approval", thread_id=None))
        db.commit()
        run_id = row.id

    partial = {"summary": "PR #4 adds the order placement route.", "findings": ["New route [F1]"],
               "recommendations": ["Add tests for /api/orders/place [F1]"], "confidence": 0.8, "evidence_refs": ["F1"], "limitations": []}
    ri.durable_graph().update_state({"configurable": {"thread_id": "t-live"}},
                                    {"evidence": EVIDENCE, "code": partial, "modes": {"code": "deterministic_pr_facts"}},
                                    as_node="__start__")

    rows = client.get(f"/api/v1/release-intelligence/runs?change_analysis_id={analysis_id}").json()
    assert [item["id"] for item in rows] == [run_id]
    detail = client.get(f"/api/v1/release-intelligence/runs/{run_id}").json()
    assert detail["status"] == "running"
    assert detail["completed_specialists"] == ["code"]
    assert detail["specialist_results"]["code"]["summary"] == partial["summary"]
    assert detail["recommendations"][0]["recommendation"] == partial["recommendations"][0]


def test_startup_marks_running_runs_interrupted_and_resume_completes(api, ri):
    from app.api.routes.release_intelligence import recover_interrupted_runs
    from app.models.phase9_10 import ReleaseIntelligenceRun

    client, Session = api
    analysis_id = _seed_analysis(Session)
    db = Session()
    row = ReleaseIntelligenceRun(change_analysis_id=analysis_id, status="running", thread_id="t-startup")
    empty_checkpoint_row = ReleaseIntelligenceRun(change_analysis_id=analysis_id, status="running", thread_id="t-empty")
    db.add(row)
    db.add(empty_checkpoint_row)
    db.commit()
    assert recover_interrupted_runs(db) == 2
    db.refresh(row)
    db.refresh(empty_checkpoint_row)
    assert row.status == "interrupted"
    assert empty_checkpoint_row.status == "interrupted"
    # The checkpoint thread holds the evidence once started; simulate a process that died before any node ran.
    ri.durable_graph().update_state({"configurable": {"thread_id": "t-startup"}}, {"evidence": EVIDENCE}, as_node="__start__")
    resumed = client.post(f"/api/v1/release-intelligence/runs/{row.id}/resume").json()
    assert resumed["status"] == "running"
    assert client.get(f"/api/v1/release-intelligence/runs/{row.id}").json()["status"] == "awaiting_approval"
    empty_resumed = client.post(f"/api/v1/release-intelligence/runs/{empty_checkpoint_row.id}/resume").json()
    assert empty_resumed["status"] == "running"
    assert client.get(f"/api/v1/release-intelligence/runs/{empty_checkpoint_row.id}").json()["status"] == "awaiting_approval"


# --------------------------------------------------------------------------- external MCP server (separate process)
def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture()
def mcp_server(tmp_path):
    pytest.importorskip("mcp")
    repo = tmp_path / "repos" / "acme" / "shop"
    repo.mkdir(parents=True)
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.com", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.com"}
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    (repo / "README.md").write_text("# shop\nOrder service owns /api/orders.\n")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True, env=env)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True, env=env)
    port = _free_port()
    proc = subprocess.Popen([sys.executable, str(BACKEND / "scripts" / "local_repo_mcp_server.py"), "--roots", str(tmp_path / "repos"), "--port", str(port)],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 20
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                break
        except OSError:
            time.sleep(0.2)
    yield f"http://127.0.0.1:{port}/mcp"
    proc.terminate()
    proc.wait(timeout=10)


def test_external_mcp_server_discovery_allowlist_and_invocation(api, mcp_server, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "mcp_allow_insecure_http", True)
    client, _ = api
    created = client.post("/api/v1/mcp/servers", json={"name": "local repos", "url": mcp_server, "allowed_tools": []})
    assert created.status_code == 201, created.text
    sid = created.json()["id"]
    tools = client.post(f"/api/v1/mcp/servers/{sid}/discover").json()["tools"]
    assert {"list_pull_requests", "list_files", "read_file", "git_log"} <= {t["name"] for t in tools}
    client.put(f"/api/v1/mcp/servers/{sid}/allowlist", json=["read_file"])
    ok = client.post(f"/api/v1/mcp/servers/{sid}/tools/call", json={"name": "read_file", "arguments": {"repository": "acme/shop", "path": "README.md", "ref": "main"}})
    assert ok.status_code == 200 and "Order service owns /api/orders" in ok.json()["content"][0]["text"]
    denied = client.post(f"/api/v1/mcp/servers/{sid}/tools/call", json={"name": "git_log", "arguments": {"repository": "acme/shop", "ref": "main"}})
    assert denied.status_code == 403
    assert client.get("/api/v1/mcp/servers").json()[0]["last_status"] == "Connected"


def test_mcp_agent_calls_allowlisted_external_tool(api, mcp_server, monkeypatch):
    from langchain_core.language_models import BaseChatModel
    from langchain_core.messages import AIMessage, ToolMessage
    from langchain_core.outputs import ChatGeneration, ChatResult

    from app.core.config import settings

    class ToolCallingFake(BaseChatModel):
        @property
        def _llm_type(self):
            return "fake"

        def bind_tools(self, tools, **kw):
            return self

        def _generate(self, messages, stop=None, run_manager=None, **kw):
            tool_msgs = [m for m in messages if isinstance(m, ToolMessage)]
            if not tool_msgs:
                msg = AIMessage(content="", tool_calls=[{"name": "read_file", "id": "c1",
                                                         "args": {"repository": "acme/shop", "path": "README.md", "ref": "main"}}])
            else:
                msg = AIMessage(content=f"README says: {tool_msgs[-1].content[:120]}")
            return ChatResult(generations=[ChatGeneration(message=msg)])

    monkeypatch.setattr(settings, "mcp_allow_insecure_http", True)
    monkeypatch.setattr("app.ai.agents.mcp_tool_agent.get_general_model", lambda: ToolCallingFake())
    client, _ = api
    sid = client.post("/api/v1/mcp/servers", json={"name": "local repos", "url": mcp_server, "allowed_tools": ["read_file"]}).json()["id"]
    answer = client.post(f"/api/v1/mcp/servers/{sid}/agent", json={"prompt": "What does the shop README say?"})
    assert answer.status_code == 200, answer.text
    assert "Order service owns /api/orders" in answer.json()["answer"]
