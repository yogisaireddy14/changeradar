"""AI run progress and tasks."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import case, desc, select
from sqlalchemy.orm import Session

from app.core.security import actor_name
from app.db.session import get_db
from app.models.phase10_12 import AIRun, Task
from app.services.ai_runs import run_out
from app.services.task_service import PRIORITIES, STATUSES, task_out

router = APIRouter()


@router.get("/ai-runs", tags=["AI runs"])
def list_runs(application_id: str | None = None, kind: str | None = None, limit: int = 30, db: Session = Depends(get_db)):
    q = select(AIRun).order_by(desc(AIRun.started_at)).limit(min(max(limit, 1), 200))
    if application_id:
        q = q.where((AIRun.application_id == application_id) | AIRun.application_id.is_(None))
    if kind:
        q = q.where(AIRun.kind == kind)
    from app.core.tenancy import active_org
    from app.services.ai_runs import live_runs
    org = active_org()
    running = [r for r in live_runs() if (org is None or r.get("organization_id") in (None, org))
               and (not application_id or r.get("application_id") in (None, application_id)) and (not kind or r["kind"] == kind)]
    return [run_out(r) for r in running] + [run_out(r) for r in db.scalars(q)]


@router.get("/ai-runs/{run_id}", tags=["AI runs"])
def get_run(run_id: str, db: Session = Depends(get_db)):
    from app.core.tenancy import active_org
    from app.services.ai_runs import live_run
    live = live_run(run_id)
    if live is not None and (active_org() is None or live.get("organization_id") in (None, active_org())):
        return run_out(live)
    run = db.get(AIRun, run_id)
    if run is None:
        raise HTTPException(404, "Run not found (it may not have started yet).")
    return run_out(run)


class TaskIn(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    detail: str = Field(default="", max_length=8000)
    application_id: str | None = None
    priority: str = Field(default="P2", pattern="^P[123]$")
    assignee: str | None = Field(default=None, max_length=254)
    due_date: datetime | None = None
    source_kind: str = Field(default="manual", pattern="^(manual|agent_review|release_plan|incident|remediation|quality|assistant|deployment)$")
    source_id: str | None = None
    source_label: str | None = Field(default=None, max_length=300)
    link: str | None = Field(default=None, max_length=500, pattern="^/")


class TaskPatch(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=300)
    detail: str | None = Field(default=None, max_length=8000)
    status: str | None = None
    priority: str | None = None
    assignee: str | None = Field(default=None, max_length=254)
    due_date: datetime | None = None
    resolution: str | None = Field(default=None, max_length=2000)


@router.get("/tasks", tags=["tasks"])
def list_tasks(application_id: str | None = None, status: str | None = None, source_id: str | None = None, db: Session = Depends(get_db)):
    q = select(Task)
    if application_id:
        q = q.where((Task.application_id == application_id) | Task.application_id.is_(None))
    if status == "open":
        q = q.where(Task.status.in_(("todo", "in_progress")))
    elif status:
        q = q.where(Task.status == status)
    if source_id:
        q = q.where(Task.source_id == source_id)
    order = case({"in_progress": 0, "todo": 1, "done": 2, "dismissed": 3}, value=Task.status)
    rows = db.scalars(q.order_by(order, Task.priority, desc(Task.created_at)).limit(500)).all()
    return [task_out(t) for t in rows]


@router.get("/tasks/summary", tags=["tasks"])
def task_summary(application_id: str | None = None, db: Session = Depends(get_db)):
    rows = list_tasks(application_id=application_id, status="open", db=db)
    me = actor_name("")
    return {"open": len(rows), "p1": sum(t["priority"] == "P1" for t in rows), "in_progress": sum(t["status"] == "in_progress" for t in rows),
            "mine": sum(1 for t in rows if me and t["assignee"] == me), "unassigned": sum(1 for t in rows if not t["assignee"])}


@router.post("/tasks", status_code=201, tags=["tasks"])
def create_task(payload: TaskIn, db: Session = Depends(get_db)):
    task = Task(**payload.model_dump(), created_by=actor_name("local user"))
    db.add(task)
    db.commit()
    db.refresh(task)
    return task_out(task)


@router.patch("/tasks/{task_id}", tags=["tasks"])
def update_task(task_id: str, payload: TaskPatch, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Task not found.")
    data = payload.model_dump(exclude_unset=True)
    if "status" in data and data["status"] not in STATUSES:
        raise HTTPException(422, f"status must be one of {', '.join(STATUSES)}.")
    if "priority" in data and data["priority"] not in PRIORITIES:
        raise HTTPException(422, "priority must be P1, P2 or P3.")
    for key, value in data.items():
        setattr(task, key, value)
    if data.get("status") in ("done", "dismissed"):
        task.completed_at = datetime.now(timezone.utc)
        if not task.resolution:
            task.resolution = f"{data['status'].capitalize()} by {actor_name('local user')}"
    elif "status" in data:
        task.completed_at = None
    db.commit()
    db.refresh(task)
    return task_out(task)


@router.delete("/tasks/{task_id}", status_code=204, tags=["tasks"])
def delete_task(task_id: str, db: Session = Depends(get_db)):
    task = db.get(Task, task_id)
    if task is None:
        raise HTTPException(404, "Task not found.")
    if task.dedupe_key:
        raise HTTPException(409, "Automatic tasks follow their source; dismiss it instead of deleting.")
    db.delete(task)
    db.commit()


# ---------------------------------------------------------------- release outcomes → knowledge base (human approval)
class OutcomeDraftIn(BaseModel):
    analysis_id: str
    deployment_id: str | None = None


class OutcomePatch(BaseModel):
    title: str | None = Field(default=None, min_length=5, max_length=300)
    outcome: str | None = None
    content_md: str | None = Field(default=None, max_length=50000)
    root_cause: str | None = Field(default=None, max_length=5000)
    lessons: str | None = Field(default=None, max_length=5000)
    confirmed_impacted: list[str] | None = None


class OutcomeDecision(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    comment: str | None = Field(default=None, max_length=2000)


@router.post("/knowledge/outcomes", status_code=201, tags=["knowledge"])
def outcome_draft(payload: OutcomeDraftIn, db: Session = Depends(get_db)):
    from app.services.release_outcome import draft, record_out
    try:
        return record_out(draft(db, payload.analysis_id, payload.deployment_id, actor_name("local user")))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/knowledge/outcomes", tags=["knowledge"])
def outcome_list(application_id: str | None = None, status: str | None = None, db: Session = Depends(get_db)):
    from app.models.phase10_12 import ReleaseOutcomeRecord
    from app.services.release_outcome import record_out
    q = select(ReleaseOutcomeRecord).order_by(desc(ReleaseOutcomeRecord.created_at)).limit(200)
    if application_id:
        q = q.where(ReleaseOutcomeRecord.application_id == application_id)
    if status:
        q = q.where(ReleaseOutcomeRecord.status == status)
    return [record_out(r) for r in db.scalars(q)]


@router.get("/knowledge/outcomes/{record_id}", tags=["knowledge"])
def outcome_get(record_id: str, db: Session = Depends(get_db)):
    from app.models.phase10_12 import ReleaseOutcomeRecord
    from app.services.release_outcome import record_out
    r = db.get(ReleaseOutcomeRecord, record_id)
    if r is None:
        raise HTTPException(404, "Release record not found.")
    return record_out(r)


@router.patch("/knowledge/outcomes/{record_id}", tags=["knowledge"])
def outcome_update(record_id: str, payload: OutcomePatch, db: Session = Depends(get_db)):
    from app.services.release_outcome import record_out, update
    try:
        return record_out(update(db, record_id, payload.model_dump(exclude_unset=True)))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409 if "already" in str(exc) else 422, str(exc)) from exc


@router.post("/knowledge/outcomes/{record_id}/decision", tags=["knowledge"])
def outcome_decide(record_id: str, payload: OutcomeDecision, db: Session = Depends(get_db)):
    from app.services.release_outcome import decide, record_out
    try:
        return record_out(decide(db, record_id, payload.decision, actor_name("local user"), payload.comment))
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409 if "already" in str(exc) else 422, str(exc)) from exc
