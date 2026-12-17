"""Live progress for AI/inference work.

The frontend creates a run id, sends it as ``X-Run-Id`` with the request that starts the work, and polls
``GET /api/v1/ai-runs/{id}`` while the request is in flight. Services mark progress with::

    with ai_step("Extract PR facts"):
        ...

Steps are kept in memory while the request runs (so recording progress never contends with the request's own
database transaction) and the finished run is stored in ``ai_runs``. Live progress is served by the process executing
the run; with several API workers, use sticky sessions or a single worker for live progress (finished runs are
visible from any worker). Outside a tracked request every helper is a no-op. Model calls made through ``app.ai.llm_gateway`` are
recorded as "Model inference" steps (provider, model, duration, outcome).
"""
from __future__ import annotations

import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from fastapi import Depends, Request
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import get_db

RUN_ID = re.compile(r"^[A-Za-z0-9-]{8,36}$")
_current: ContextVar["RunTracker | None"] = ContextVar("changeradar_ai_run", default=None)

# Which requests are AI work, and how they are labelled. (method, path regex) -> (kind, title)
TRACKED: list[tuple[str, re.Pattern, str, str]] = [
    ("POST", re.compile(r"/change-intelligence/analyze$"), "pr_analysis", "Analyse pull request"),
    ("POST", re.compile(r"/risk-intelligence/assessments$"), "risk_assessment", "Assess risk and blast radius"),
    ("GET", re.compile(r"/assistant/deployment-plan/"), "release_plan", "Build release plan"),
    ("POST", re.compile(r"/release-intelligence/analyze/"), "agent_review", "Six-specialist agent review"),
    ("POST", re.compile(r"/release-intelligence/runs/[^/]+/resume$"), "agent_review", "Resume agent review"),
    ("POST", re.compile(r"/assistant/ask$"), "question", "Answer question"),
    ("POST", re.compile(r"/assistant/documents(/required/[^/]+)?$"), "document", "Generate documents"),
    ("POST", re.compile(r"/incidents/detect$"), "incident_detection", "Scan telemetry for incidents"),
    ("POST", re.compile(r"/incidents/[^/]+/investigate$"), "incident_investigation", "Investigate incident"),
    ("POST", re.compile(r"/incidents/[^/]+/postmortem$"), "document", "Write postmortem"),
    ("POST", re.compile(r"/incidents/remediations/[^/]+/execute$"), "remediation", "Create fix branch and run tests"),
    ("POST", re.compile(r"/incidents/[^/]+/ai-fix$"), "remediation", "AI writes a fix and a regression test"),
    ("POST", re.compile(r"/incidents/[^/]+/lessons$"), "document", "Extract lessons learned"),
    ("POST", re.compile(r"/observability/traces/[^/]+/explain$"), "question", "Explain trace"),
    ("POST", re.compile(r"/operations/deployments/[^/]+/gate$"), "deployment_verdict", "Check rollout stage"),
    ("POST", re.compile(r"/operations/release-timing$"), "simulation", "Advise release timing"),
    ("POST", re.compile(r"/operations/simulate/"), "simulation", "Simulate rollout"),
    ("POST", re.compile(r"/operations/deployments/[^/]+/evaluate$"), "deployment_verdict", "Verify deployment health"),
    ("POST", re.compile(r"/quality/evaluate$"), "quality_eval", "Evaluate against golden dataset"),
    ("POST", re.compile(r"/discovery/repositories$"), "discovery", "Discover architecture"),
]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


_live: dict[str, dict] = {}  # run id -> run being executed in this process (what polling reads)
_live_lock = threading.Lock()


class RunTracker:
    """Progress of one run, kept in memory while the request executes (no extra database writes, so no lock
    contention with the request's own transaction) and persisted to ``ai_runs`` when the request ends."""

    def __init__(self, run_id: str, record: dict):
        self.id = run_id
        self._lock = threading.Lock()
        self._open: tuple[int, float] | None = None  # step opened by progress()
        with _live_lock:
            _live[run_id] = record

    def _update(self, fn) -> None:
        with self._lock:
            record = _live.get(self.id)
            if record is not None:
                fn(record)

    def advance(self, name: str, detail: str = "") -> None:
        self.close_open()
        self._open = (self.start_step(name, detail), time.perf_counter())

    def close_open(self, detail: str | None = None, status: str = "done") -> None:
        if self._open is not None:
            index, started = self._open
            self._open = None
            self.finish_step(index, status, detail, started)

    def start_step(self, name: str, detail: str = "") -> int:
        holder = {}

        def fn(run):
            run["steps"].append({"name": name, "status": "running", "detail": detail, "started_at": _iso(_now()), "duration_ms": None})
            holder["i"] = len(run["steps"]) - 1
        self._update(fn)
        return holder.get("i", -1)

    def finish_step(self, index: int, status: str = "done", detail: str | None = None, started: float | None = None) -> None:
        def fn(run):
            if 0 <= index < len(run["steps"]):
                step = run["steps"][index]
                step["status"] = status
                if detail is not None:
                    step["detail"] = detail
                if started is not None:
                    step["duration_ms"] = int((time.perf_counter() - started) * 1000)
        self._update(fn)

    def record_inference(self, model: str | None, ok: bool, duration_ms: int, purpose: str) -> None:
        def fn(run):
            run["steps"].append({"name": f"Model inference: {purpose}", "status": "done" if ok else "fallback",
                                 "detail": (model or "no model") if ok else f"{model or 'model'} unavailable — deterministic, evidence-based path used",
                                 "started_at": _iso(_now()), "duration_ms": duration_ms, "inference": True})
            run["inference_calls"] += 1
            if ok and model:
                run["model"] = model
            elif not run["model"]:
                run["model"] = "deterministic"
        self._update(fn)

    def count_inference(self, model: str | None, ok: bool) -> None:
        def fn(run):
            run["inference_calls"] += 1
            if ok and model:
                run["model"] = model
            elif not run["model"]:
                run["model"] = "deterministic"
        self._update(fn)

    def set_model(self, model: str) -> None:
        def fn(run):
            if not run["model"] or run["model"] == "deterministic":
                run["model"] = model
        self._update(fn)

    def snapshot(self) -> dict:
        with self._lock:
            record = _live.get(self.id) or {}
            return {**record, "steps": [dict(x) for x in record.get("steps", [])]}


def live_runs() -> list[dict]:
    with _live_lock:
        return [{**r, "steps": [dict(x) for x in r["steps"]]} for r in _live.values() if r.get("status") == "running"]


def live_run(run_id: str) -> dict | None:
    """The in-flight run, if this process is executing it (tenant-checked by the caller)."""
    with _live_lock:
        record = _live.get(run_id)
        return None if record is None else {**record, "steps": [dict(x) for x in record["steps"]]}


def current() -> RunTracker | None:
    return _current.get()


@contextmanager
def ai_step(name: str, detail: str = ""):
    """Mark a step of the current run. ``yield``s a dict; set ``info["detail"]`` to record the step's outcome."""
    tracker = _current.get()
    info: dict = {"detail": None}
    if tracker is None:
        yield info
        return
    started = time.perf_counter()
    index = tracker.start_step(name, detail)
    try:
        yield info
    except Exception as exc:
        tracker.finish_step(index, "failed", f"{type(exc).__name__}: {str(exc)[:200]}", started)
        raise
    tracker.finish_step(index, "done", info["detail"], started)


@contextmanager
def quiet():
    """Suppress progress from nested calls (e.g. one evaluation step per case instead of every inner step)."""
    token = _current.set(None)
    try:
        yield
    finally:
        _current.reset(token)


@contextmanager
def case_step(tracker: "RunTracker | None", name: str):
    """A step recorded on an explicit tracker while nested progress is quiet."""
    if tracker is None:
        with quiet():
            yield {"detail": None}
        return
    started, index, info = time.perf_counter(), tracker.start_step(name), {"detail": None}
    try:
        with quiet():
            yield info
    except Exception as exc:
        tracker.finish_step(index, "failed", f"{type(exc).__name__}: {str(exc)[:200]}", started)
        raise
    tracker.finish_step(index, "done", info["detail"], started)


def progress(name: str, detail: str = "") -> None:
    """Close the previous progress step of the current run and open ``name``. No-op outside a tracked request."""
    tracker = _current.get()
    if tracker is not None:
        tracker.advance(name, detail)


def progress_detail(detail: str) -> None:
    """Set the outcome text of the step opened by the last ``progress()`` call and close it."""
    tracker = _current.get()
    if tracker is not None:
        tracker.close_open(detail)


def note_inference(model: str | None, ok: bool, duration_ms: int, purpose: str = "generate") -> None:
    tracker = _current.get()
    if tracker is not None:
        tracker.record_inference(model, ok, duration_ms, purpose)


def count_inference(model: str | None, ok: bool) -> None:
    """Count a model call that is already described by the current step (no separate step row)."""
    tracker = _current.get()
    if tracker is not None:
        tracker.count_inference(model, ok)


def note_model(model: str) -> None:
    tracker = _current.get()
    if tracker is not None:
        tracker.set_model(model)


def _classify(method: str, path: str) -> tuple[str, str] | None:
    for m, pattern, kind, title in TRACKED:
        if m == method and pattern.search(path):
            return kind, title
    return None


async def track_ai_run(request: Request, request_db: Session = Depends(get_db)):
    """Router-level dependency (async, so the context variable reaches the endpoint thread)."""
    run_id = request.headers.get("x-run-id", "")
    match = _classify(request.method, request.url.path)
    if not run_id or not RUN_ID.match(run_id) or match is None or run_id in _live:
        yield None
        return
    from app.core.security import actor_name
    from app.core.tenancy import active_org
    kind, title = match
    record = {"id": run_id, "application_id": request.query_params.get("application_id"), "kind": kind, "title": title,
              "status": "running", "steps": [], "model": None, "inference_calls": 0, "error": None,
              "created_by": actor_name("local user"), "organization_id": active_org(), "started_at": _now(), "finished_at": None}
    factory = sessionmaker(bind=request_db.get_bind(), expire_on_commit=False)  # same database as the request
    tracker = RunTracker(run_id, record)
    token = _current.set(tracker)
    try:
        yield tracker
    except Exception as exc:
        detail = getattr(exc, "detail", None) or f"{type(exc).__name__}: {str(exc)[:300]}"
        tracker.close_open(status="failed")
        _finish(factory, tracker, "failed", str(detail))
        raise
    else:
        tracker.close_open()
        _finish(factory, tracker, "succeeded", None)
    finally:
        _current.reset(token)


def _finish(factory, tracker: RunTracker, status: str, error: str | None) -> None:
    from app.models.phase10_12 import AIRun
    run = tracker.snapshot()
    finished = _now()
    steps = [{**x, "status": "failed" if status == "failed" else "done"} if x.get("status") == "running" else x for x in run["steps"]]
    if not steps:  # work without finer-grained markers still shows one step
        steps = [{"name": run["title"], "status": "failed" if status == "failed" else "done", "detail": error or "",
                  "started_at": _iso(run["started_at"]), "duration_ms": int((finished - run["started_at"]).total_seconds() * 1000)}]
    model = run["model"] or ("deterministic" if run["inference_calls"] == 0 else None)
    run.update(steps=steps, status=status, error=error, finished_at=finished, model=model)
    try:
        with factory() as db:
            db.add(AIRun(id=run["id"], application_id=run["application_id"], kind=run["kind"], title=run["title"], status=status,
                         steps=steps, model=model, inference_calls=run["inference_calls"], error=error, created_by=run["created_by"],
                         organization_id=run["organization_id"], started_at=run["started_at"], finished_at=finished))
            db.commit()
    except Exception:  # never fail the user's request because progress could not be stored
        pass
    finally:
        with _live_lock:
            _live[run["id"]] = run  # keep the finished state briefly for the last poll
            if len(_live) > 500:
                for key in [k for k, v in _live.items() if v.get("finished_at")][:250]:
                    _live.pop(key, None)


def _aware(dt: datetime | None) -> datetime | None:
    return dt.replace(tzinfo=timezone.utc) if dt is not None and dt.tzinfo is None else dt


def run_out(run) -> dict:
    get = run.get if isinstance(run, dict) else (lambda k: getattr(run, k))
    started, finished = _aware(get("started_at")), _aware(get("finished_at"))
    return {"id": get("id"), "application_id": get("application_id"), "kind": get("kind"), "title": get("title"), "status": get("status"),
            "steps": get("steps") or [], "model": get("model"), "inference_calls": get("inference_calls"), "error": get("error"),
            "created_by": get("created_by"), "started_at": started, "finished_at": finished,
            "duration_ms": int((finished - started).total_seconds() * 1000) if finished and started else None}
