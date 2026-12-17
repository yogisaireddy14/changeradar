"""Live AI progress (X-Run-Id) and tasks synced from release plans and incidents."""
import threading
import time
import uuid
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool


@pytest.fixture()
def client():
    from app.ai import llm_gateway
    from app.db.base import Base
    from app.db.session import get_db, import_all_models
    from app.main import app

    import_all_models()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def override():
        with Session() as db:
            yield db
    app.dependency_overrides[get_db] = override
    mp = pytest.MonkeyPatch()
    mp.setattr(llm_gateway, "llm_status", lambda role="general": {"configured": True, "available": False, "model": "openrouter:test", "error": "offline"})
    yield TestClient(app), Session
    app.dependency_overrides.pop(get_db, None)
    mp.undo()


def test_run_progress_is_visible_while_the_request_runs(client, monkeypatch):
    c, _ = client
    from app.services import assistant

    real_gather = assistant.gather
    gate = threading.Event()

    def slow_gather(*args, **kwargs):
        gate.wait(5)
        return real_gather(*args, **kwargs)
    monkeypatch.setattr(assistant, "gather", slow_gather)
    run_id = str(uuid.uuid4())
    result = {}
    t = threading.Thread(target=lambda: result.update(r=c.post("/api/v1/assistant/ask", json={"question": "What changed in payment?"},
                                                                headers={"X-Run-Id": run_id})))
    t.start()
    live = None
    for _ in range(50):
        r = c.get(f"/api/v1/ai-runs/{run_id}")
        if r.status_code == 200 and r.json()["steps"]:
            live = r.json()
            break
        time.sleep(0.05)
    assert live and live["status"] == "running" and live["steps"][0]["name"] == "Retrieve sources" and live["steps"][0]["status"] == "running"
    assert any(x["id"] == run_id for x in c.get("/api/v1/ai-runs").json())
    gate.set(); t.join(10)
    assert result["r"].status_code == 200
    done = c.get(f"/api/v1/ai-runs/{run_id}").json()
    assert done["status"] == "succeeded" and done["finished_at"] and done["kind"] == "question"
    assert all(s["status"] in ("done", "fallback") for s in done["steps"])
    names = [s["name"] for s in done["steps"]]
    assert names[0] == "Retrieve sources" and "Check citations" in names


def test_model_calls_are_recorded_as_inference_steps(client):
    from app.ai import llm_gateway
    from app.services import ai_runs
    tracker = ai_runs.RunTracker("unit-run-0001", {"id": "unit-run-0001", "steps": [], "model": None, "inference_calls": 0})
    token = ai_runs._current.set(tracker)
    try:
        llm_gateway.complete("s", "u", purpose="answer")
    finally:
        ai_runs._current.reset(token)
    snap = tracker.snapshot()
    assert snap["inference_calls"] == 1 and snap["steps"][0]["inference"] and snap["steps"][0]["status"] == "fallback"
    assert snap["steps"][0]["name"] == "Model inference: answer" and "openrouter:test" in snap["steps"][0]["detail"]
    assert snap["model"] == "deterministic"


def test_rate_limit_cooldown_honors_retry_after_and_success_clears_breaker(monkeypatch):
    from app.ai import llm_gateway
    from app.ai.models import model_factory

    now = {"value": 1000.0}
    monkeypatch.setattr(llm_gateway.time, "time", lambda: now["value"])
    monkeypatch.setattr(
        model_factory,
        "get_model_config",
        lambda _role: SimpleNamespace(provider="openrouter", model="test-model", api_key="test-key"),
    )

    class RateLimitError(Exception):
        pass

    error = RateLimitError("throttled")
    error.response = SimpleNamespace(headers={"Retry-After": "10"})
    llm_gateway.reset()
    try:
        llm_gateway.record_failure(error)
        assert not llm_gateway.llm_status()["available"]
        now["value"] += 11
        assert llm_gateway.llm_status()["available"]

        llm_gateway.record_failure(error)
        llm_gateway.record_success()
        status = llm_gateway.llm_status()
        assert status["available"] and status["error"] is None
    finally:
        llm_gateway.reset()


def test_azure_responses_payload_explicitly_types_system_and_user_messages():
    from langchain_core.messages import HumanMessage, SystemMessage
    from app.ai.models.model_factory import _build_cached_model

    model = _build_cached_model(
        "coding", "azure_responses", "test-model", "https://example.com/openai/v1/",
        "test-key", 0.0, 30, 0, 4096, 0, 0,
    )
    payload = model._get_request_payload([SystemMessage(content="Review code"), HumanMessage(content="Review this diff")])
    assert [(item["type"], item["role"]) for item in payload["input"]] == [
        ("message", "system"), ("message", "user"),
    ]


def test_coding_review_can_run_after_another_model_role_or_prompt_fails(monkeypatch):
    from app.ai import llm_gateway
    from app.ai.models import model_factory

    monkeypatch.setattr(
        model_factory, "get_model_config",
        lambda role: SimpleNamespace(provider="azure_responses", model="test-model", api_key="test-key"),
    )
    monkeypatch.setattr(
        model_factory, "get_chat_model",
        lambda role: SimpleNamespace(invoke=lambda messages: SimpleNamespace(content='{"findings": []}')),
    )
    rejected_prompt = RuntimeError("response schema rejected")
    rejected_prompt.status_code = 400

    llm_gateway.reset()
    try:
        llm_gateway.record_failure(RuntimeError("general model offline"))
        llm_gateway.record_failure(rejected_prompt, "coding")
        assert not llm_gateway.llm_status()["available"]
        assert llm_gateway.llm_status("coding")["last_error"] == "RuntimeError: response schema rejected"
        text, _ = llm_gateway.complete("system", "review", role="coding")
        assert text == '{"findings": []}'
        assert not llm_gateway.llm_status()["available"]
    finally:
        llm_gateway.reset()


def test_failed_request_marks_run_failed_and_untracked_requests_create_nothing(client):
    c, Session = client
    from app.models.phase10_12 import AIRun
    run_id = str(uuid.uuid4())
    r = c.get("/api/v1/assistant/deployment-plan/does-not-exist", headers={"X-Run-Id": run_id})
    assert r.status_code == 404
    run = c.get(f"/api/v1/ai-runs/{run_id}").json()
    assert run["status"] == "failed" and "not found" in run["error"].lower()
    other = str(uuid.uuid4())
    c.get("/api/v1/tasks", headers={"X-Run-Id": other})  # not AI work
    with Session() as db:
        assert db.get(AIRun, other) is None


def test_task_crud_and_guard_on_automatic_tasks(client):
    c, _ = client
    t = c.post("/api/v1/tasks", json={"title": "Add contract test for /api/payments/charge", "priority": "P1",
                                      "source_kind": "agent_review", "link": "/pull-requests?id=x"}).json()
    assert t["status"] == "todo" and not t["automatic"]
    t = c.patch(f"/api/v1/tasks/{t['id']}", json={"status": "in_progress", "assignee": "dev@example.com"}).json()
    assert t["status"] == "in_progress"
    assert c.get("/api/v1/tasks/summary").json() == {"open": 1, "p1": 1, "in_progress": 1, "mine": 0, "unassigned": 0}
    t = c.patch(f"/api/v1/tasks/{t['id']}", json={"status": "done"}).json()
    assert t["completed_at"] and t["resolution"].startswith("Done by")
    assert c.patch(f"/api/v1/tasks/{t['id']}", json={"status": "bogus"}).status_code == 422
    assert c.post("/api/v1/tasks", json={"title": "x", "link": "https://evil"}).status_code == 422
    assert c.delete(f"/api/v1/tasks/{t['id']}").status_code == 204


def test_release_plan_tasks_follow_the_latest_plan(client):
    _, Session = client
    from app.models.phase10_12 import Task
    from app.services.task_service import sync_release_plan
    analysis = SimpleNamespace(id="a-102", repository="changeradar-reference/reference-commerce", external_number=102)
    blocker = {"severity": "blocker", "fact": "F7", "file": "services/order/main.py",
               "title": "services/order/main.py does not send `currency` to /api/payments/charge", "problem": "caller gap",
               "fix": ["Send currency from order-service"], "verify": ["Contract test without currency"]}
    plan = {"blockers": [blocker], "prerequisites": [{"title": "Configure `PAYMENT_DEFAULT_CURRENCY`", "problem": "", "fix": [], "verify": []}],
            "documents_required": [{"doc_type": "rollback_runbook", "reason": "High risk", "document_id": None}]}
    with Session() as db:
        assert sync_release_plan(db, analysis, plan, "app-1") == {"open": 3, "auto_closed": 0}
        assert sync_release_plan(db, analysis, plan, "app-1")["open"] == 3  # idempotent
        tasks = {t.priority: t for t in db.query(Task).all()}
        assert len(db.query(Task).all()) == 3
        assert "currency" in tasks["P1"].title and "Contract test" in tasks["P1"].detail and tasks["P1"].link.endswith("tab=plan")
        assert "Generate release documents for PR #102: rollback runbook" in tasks["P3"].title
        fixed = {**plan, "blockers": [], "documents_required": [{"doc_type": "rollback_runbook", "reason": "High risk", "document_id": "d1"}]}
        assert sync_release_plan(db, analysis, fixed, "app-1") == {"open": 1, "auto_closed": 2}
        p1 = db.get(Task, tasks["P1"].id)
        assert p1.status == "done" and "PR #102" in p1.resolution
        assert sync_release_plan(db, analysis, plan, "app-1")["open"] == 3  # regression reopens the auto-closed blocker
        assert db.get(Task, tasks["P1"].id).status == "todo"


def test_task_upsert_recovers_when_another_request_inserts_the_key(client):
    _, Session = client
    from app.models.phase10_12 import Task
    from app.services.task_service import upsert

    with Session() as db:
        existing = Task(dedupe_key="plan:repo#103:blocker:one", title="Old title", detail="", source_kind="release_plan",
                        source_label="PR #103", link="/pull-requests?id=old", priority="P1", application_id="app-1",
                        status="done", resolution="Auto-closed: no longer reported")
        db.add(existing)
        db.commit()

    with Session() as db:
        real_scalar = db.scalar
        missed_first_lookup = True

        def scalar(statement, *args, **kwargs):
            nonlocal missed_first_lookup
            if missed_first_lookup:
                missed_first_lookup = False
                return None
            return real_scalar(statement, *args, **kwargs)

        db.scalar = scalar
        result = upsert(db, key="plan:repo#103:blocker:one", title="Updated title", detail="Updated detail",
                        source_kind="release_plan", source_id="analysis-103", source_label="PR #103",
                        link="/pull-requests?id=103", priority="P1", application_id="app-1")
        db.commit()
        assert result.id == existing.id
        assert result.title == "Updated title" and result.detail == "Updated detail"
        assert result.status == "todo" and result.resolution is None
        assert db.query(Task).filter(Task.dedupe_key == "plan:repo#103:blocker:one").count() == 1


def test_incident_tasks_open_and_close_with_the_incident(client):
    _, Session = client
    from app.models.phase10_12 import Task
    from app.services.task_service import sync_incident
    inc = SimpleNamespace(id="i-1", title="payment-service 5xx after pr-102", severity="SEV2", status="investigating",
                          root_cause_hypothesis="order-service omits currency", application_id="app-1")
    rem = SimpleNamespace(id="r-1", kind="patch", status="pending_approval", proposal="Send currency", rationale="contract", branch_name=None, execution_result={})
    with Session() as db:
        assert sync_incident(db, inc, [rem])["open"] == 2
        rem.status, rem.branch_name, rem.execution_result = "executed", "changeradar/fix/incident-1", {"tests": [{"passed": True}]}
        assert sync_incident(db, inc, [rem]) == {"open": 2, "auto_closed": 1}
        titles = sorted(t.title for t in db.query(Task).filter(Task.status == "todo"))
        assert any("Merge and deploy fix branch changeradar/fix/incident-1" in x for x in titles)
        inc.status = "resolved"
        assert sync_incident(db, inc, [rem]) == {"open": 0, "auto_closed": 2}


def test_responses_content_blocks_are_extracted_for_json_review(monkeypatch):
    from app.ai import llm_gateway
    from app.ai.models import model_factory
    from app.services.ai_review import parse_with_status

    class Model:
        def invoke(self, messages):
            return SimpleNamespace(content=[{"type": "text", "text": '{"findings": []}', "annotations": []}])

    monkeypatch.setattr(model_factory, "get_chat_model", lambda role: Model())
    monkeypatch.setattr(llm_gateway, "llm_status", lambda role: {"available": True, "model": "test"})
    llm_gateway.reset()
    text, _ = llm_gateway.complete("system", "review", role="coding")
    assert parse_with_status(text) == ([], None)
    assert llm_gateway.message_text([{"type": "reasoning", "text": "ignore"}, {"type": "text", "text": "answer"}]) == "answer"
    llm_gateway.reset()
