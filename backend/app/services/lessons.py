"""Lessons learned: the model turns a resolved incident into checks for future pull requests; people approve them;
approved lessons that match a PR (same services, files, events or kinds of change) are given to the PR investigation."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.phase9_10 import DeploymentRecord, IncidentRecord
from app.models.phase10_12 import LearnedLesson

SYSTEM = """An incident has been investigated. Turn it into lessons that would have stopped the change before release,
as checks a reviewer (or an automated PR analysis) can apply to FUTURE pull requests.
- Each lesson is a rule about a kind of change, not about this one PR ("PRs that remove a field from an event schema must
  update every consumer in the same release"), with the services, file paths, events or kinds of change it applies to.
- Only lessons the evidence supports; at most 3; skip generic advice ("test more")."""
SCHEMA = """{"lessons": [{"rule": "<=30 words, imperative",
  "check": "<=25 words: how to verify it in a PR",
  "applies_to": {"services": ["<service from FACTS>"], "paths": ["<path prefix from FACTS, e.g. contracts/events/>"],
                 "events": ["<event name>"], "change_kinds": ["<kind of PR fact from FACTS>"]},
  "evidence": "<exact quote from FACTS>"}]}"""


def extract(db: Session, incident_id: str, actor: str = "system") -> list[dict]:
    from app.ai import ops_ai
    from app.services.ai_runs import progress, progress_detail
    from app.services.incident_service import _facts, _impacted, event
    incident = db.get(IncidentRecord, incident_id)
    if incident is None:
        raise LookupError("Incident not found.")
    analysis = db.get(ChangeIntelligenceAnalysis, incident.change_analysis_id) if incident.change_analysis_id else None
    deployment = db.get(DeploymentRecord, incident.deployment_id) if incident.deployment_id else None
    ai = next((e for e in (incident.evidence or []) if e.get("type") == "ai_investigation"), {}) or {}
    facts_pr = _facts(analysis)
    changed = sorted({f.get("file") for f in facts_pr if f.get("file")})
    pack = {"incident": {"title": incident.title, "classification": incident.classification, "impacted": sorted(_impacted(incident)),
                         "root_cause": ai.get("root_cause") or incident.root_cause_hypothesis, "points": ai.get("points") or [],
                         "evidence": [e.get("quote") for e in ai.get("evidence") or []][:4]},
            "pull_request": {"number": analysis.external_number, "changed_files": changed[:12],
                             "facts": [{"kind": f.get("kind"), "file": f.get("file"), "detail": str(f.get("detail", ""))[:200]} for f in facts_pr[:10]]} if analysis else None,
            "release": {"version": deployment.version, "services": (deployment.metadata_json or {}).get("services") or [],
                        "verdict": deployment.verdict, "verdict_points": ((deployment.verdict_details or {}).get("ai") or {}).get("points") or []} if deployment else None}
    progress("AI turns the incident into lessons for future PRs")
    answer, meta = ops_ai.ask(SYSTEM, pack, purpose="lessons learned", schema=SCHEMA, required=("lessons",))
    if not answer:
        raise RuntimeError(f"No lessons: {meta.get('reason')}")
    text = ops_ai.compact(pack)
    known_services = set(pack["incident"]["impacted"]) | set((pack.get("release") or {}).get("services") or [])
    existing = {r.rule.strip().lower() for r in db.scalars(select(LearnedLesson).where(LearnedLesson.application_id == incident.application_id))}
    out = []
    for item in (answer.get("lessons") or [])[:3]:
        if not isinstance(item, dict) or not ops_ai.proven(item.get("evidence"), text):
            continue
        rule = ops_ai.clip_words(item.get("rule"), 30)
        if not rule or rule.strip().lower() in existing:
            continue
        a = item.get("applies_to") if isinstance(item.get("applies_to"), dict) else {}
        applies = {"services": [s for s in a.get("services") or [] if s in known_services][:8],
                   "paths": [p for p in a.get("paths") or [] if isinstance(p, str) and any(c.startswith(p) or p in c for c in changed)][:6],
                   "events": [e for e in a.get("events") or [] if isinstance(e, str) and e in text][:6],
                   "change_kinds": [k for k in a.get("change_kinds") or [] if k in {f.get("kind") for f in facts_pr}][:6]}
        if not any(applies.values()):
            continue
        row = LearnedLesson(application_id=incident.application_id, incident_id=incident.id, organization_id=incident.organization_id,
                            rule=rule, check=ops_ai.clip_words(item.get("check"), 25), applies_to=applies,
                            evidence=str(item.get("evidence") or "")[:300], status="pending_approval", created_by=f"AI ({meta.get('model')})")
        db.add(row)
        existing.add(rule.strip().lower())
        out.append(row)
    if out:
        event(db, incident, "note", f"AI proposed {len(out)} lesson(s) for future PRs — awaiting approval", actor)
    db.commit()
    progress_detail(f"{len(out)} lesson(s) proposed")
    return [lesson_out(r) for r in out]


def lesson_out(r: LearnedLesson) -> dict:
    return {"id": r.id, "application_id": r.application_id, "incident_id": r.incident_id, "rule": r.rule, "check": r.check,
            "applies_to": r.applies_to, "evidence": r.evidence, "status": r.status, "created_by": r.created_by,
            "decided_by": r.decided_by, "times_applied": r.times_applied, "created_at": r.created_at, "decided_at": r.decided_at}


def decide(db: Session, lesson_id: str, decision: str, actor: str) -> dict:
    row = db.get(LearnedLesson, lesson_id)
    if row is None:
        raise LookupError("Lesson not found.")
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject")
    row.status = "approved" if decision == "approve" else "rejected"
    row.decided_by, row.decided_at = actor, datetime.now(timezone.utc)
    db.commit()
    return lesson_out(row)


def listing(db: Session, application_id: str | None = None, status: str | None = None, incident_id: str | None = None) -> list[dict]:
    q = select(LearnedLesson).order_by(desc(LearnedLesson.created_at)).limit(200)
    if application_id:
        q = q.where(LearnedLesson.application_id == application_id)
    if status:
        q = q.where(LearnedLesson.status == status)
    if incident_id:
        q = q.where(LearnedLesson.incident_id == incident_id)
    return [lesson_out(r) for r in db.scalars(q)]


def matching(db: Session, application_id: str | None, changed_paths: list[str], services: set[str], fact_kinds: set[str],
             text: str = "") -> list[LearnedLesson]:
    """Approved lessons that apply to a PR: same services, file paths, events (named in its facts/diff) or kinds of change."""
    if not application_id:
        return []
    rows = db.scalars(select(LearnedLesson).where(LearnedLesson.application_id == application_id, LearnedLesson.status == "approved")).all()
    hits = []
    for r in rows:
        a = r.applies_to or {}
        if (set(a.get("services") or []) & services or any(p.startswith(pre) for pre in a.get("paths") or [] for p in changed_paths)
                or any(e in text for e in a.get("events") or []) or set(a.get("change_kinds") or []) & fact_kinds):
            hits.append(r)
    return hits[:5]
