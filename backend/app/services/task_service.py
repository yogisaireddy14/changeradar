"""Tasks: follow-up actions that come out of ChangeRadar's analyses, kept in sync with their source.

Automatically created (and automatically closed when the source no longer reports them):

* release plan: every blocker (P1) and prerequisite (P2) of a PR's latest plan; documents the release needs (P3);
* incidents: an open incident (P1 "Resolve"), remediations waiting for approval (P1), an executed fix branch (P1 "Merge and deploy").

Anything else (agent recommendations, checklist items, notes) becomes a task when a user adds it.
Tasks are de-duplicated by ``dedupe_key`` so re-running an analysis never creates duplicates.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.phase10_12 import Task

OPEN = ("todo", "in_progress")
STATUSES = ("todo", "in_progress", "done", "dismissed")
PRIORITIES = ("P1", "P2", "P3")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _h(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()[:12]


def upsert(db: Session, *, key: str, title: str, detail: str, source_kind: str, source_id: str | None, source_label: str,
           link: str, priority: str, application_id: str | None, actor: str = "ChangeRadar") -> Task:
    task = db.scalar(select(Task).where(Task.dedupe_key == key))
    if task is None:
        task = Task(dedupe_key=key, title=title[:300], detail=detail, source_kind=source_kind, source_id=source_id,
                    source_label=source_label[:300], link=link, priority=priority, application_id=application_id, created_by=actor)
        try:
            with db.begin_nested():
                db.add(task)
                db.flush()
        except IntegrityError:
            task = db.scalar(select(Task).where(Task.dedupe_key == key))
            if task is None:
                raise
    task.title, task.detail, task.source_id, task.source_label, task.link = title[:300], detail, source_id, source_label[:300], link
    if task.status == "done" and task.resolution and task.resolution.startswith("Auto"):
        task.status, task.completed_at, task.resolution = "todo", None, None  # the problem came back
    return task


def _close_missing(db: Session, prefix: str, keep: set[str], resolution: str) -> int:
    closed = 0
    for task in db.scalars(select(Task).where(Task.dedupe_key.like(f"{prefix}%"), Task.status.in_(OPEN))):
        if task.dedupe_key not in keep:
            task.status, task.completed_at, task.resolution = "done", _now(), f"Auto-closed: {resolution}"
            closed += 1
    return closed


def sync_release_plan(db: Session, analysis, plan: dict, application_id: str | None) -> dict:
    """Blockers/prerequisites/required documents of the PR's latest plan → tasks."""
    pr = f"{analysis.repository}#{analysis.external_number}"
    prefix = f"plan:{pr}:"
    label = f"PR #{analysis.external_number} release plan"
    link = f"/pull-requests?id={analysis.id}&tab=plan"
    keep: set[str] = set()
    for severity, priority, items in (("blocker", "P1", plan.get("blockers", [])), ("prerequisite", "P2", plan.get("prerequisites", []))):
        for item in items:
            key = f"{prefix}{severity}:{_h(item['title'])}"
            keep.add(key)
            fix = item.get("fix") or []
            how = " Or: ".join(fix) if isinstance(fix, list) else str(fix)
            verify = item.get("verify") or []
            detail = "\n".join(x for x in [item.get("problem", ""), f"How to fix: {how}" if how else "",
                                           ("Verify: " + "; ".join(verify)) if verify else "",
                                           f"Evidence: {item.get('fact')} in {item.get('file')}" if item.get("fact") else ""] if x)
            upsert(db, key=key, title=("Fix before release: " if severity == "blocker" else "Before deploying: ") + item["title"],
                   detail=detail, source_kind="release_plan", source_id=analysis.id, source_label=label, link=link,
                   priority=priority, application_id=application_id)
    missing = [d for d in plan.get("documents_required", []) if not d.get("document_id")]
    if missing:  # one task for the release's documents; closes when all are generated
        key = f"{prefix}documents"
        keep.add(key)
        names = ", ".join(d["doc_type"].replace("_", " ") for d in missing)
        upsert(db, key=key, title=f"Generate release documents for PR #{analysis.external_number}: {names}",
               detail="\n".join(f"- {d['doc_type'].replace('_', ' ')}: {d.get('reason', '')}" for d in missing),
               source_kind="release_plan", source_id=analysis.id, source_label=label, link=f"/pull-requests?id={analysis.id}&tab=documents",
               priority="P3", application_id=application_id)
    closed = _close_missing(db, prefix, keep, f"no longer reported by the latest plan for PR #{analysis.external_number}")
    db.commit()
    return {"open": len(keep), "auto_closed": closed}


def sync_incident(db: Session, incident, remediations: list) -> dict:
    prefix = f"incident:{incident.id}:"
    label = f"Incident: {incident.title}"
    link = f"/incidents?id={incident.id}"
    keep: set[str] = set()
    if incident.status not in ("resolved", "closed"):
        key = f"{prefix}resolve"
        keep.add(key)
        upsert(db, key=key, title=f"Resolve {incident.severity} incident: {incident.title}",
               detail=f"Leading hypothesis: {incident.root_cause_hypothesis or 'not investigated yet'}", source_kind="incident",
               source_id=incident.id, source_label=label, link=link, priority="P1", application_id=incident.application_id)
        for r in remediations:
            if r.status == "pending_approval":
                key = f"{prefix}review:{r.id}"
                keep.add(key)
                upsert(db, key=key, title=f"Review remediation ({r.kind}): {r.proposal[:160]}", detail=r.rationale, source_kind="remediation",
                       source_id=incident.id, source_label=label, link=link, priority="P1", application_id=incident.application_id)
            elif r.kind == "patch" and r.branch_name and (r.execution_result or {}).get("tests"):
                key = f"{prefix}deploy:{r.id}"
                keep.add(key)
                upsert(db, key=key, title=f"Merge and deploy fix branch {r.branch_name}",
                       detail="The patch was committed to a local branch and its regression test ran. Open a PR, review and deploy it.",
                       source_kind="remediation", source_id=incident.id, source_label=label, link=link, priority="P1",
                       application_id=incident.application_id)
    closed = _close_missing(db, prefix, keep, f"incident {incident.status}")
    db.commit()
    return {"open": len(keep), "auto_closed": closed}


def task_out(t: Task) -> dict:
    return {"id": t.id, "application_id": t.application_id, "title": t.title, "detail": t.detail, "source_kind": t.source_kind,
            "source_id": t.source_id, "source_label": t.source_label, "link": t.link, "priority": t.priority, "status": t.status,
            "assignee": t.assignee, "due_date": t.due_date, "resolution": t.resolution, "created_by": t.created_by,
            "created_at": t.created_at, "updated_at": t.updated_at, "completed_at": t.completed_at, "automatic": bool(t.dedupe_key)}
