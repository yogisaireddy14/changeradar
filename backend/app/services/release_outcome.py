"""Release outcomes → knowledge base, with human approval.

Draft (automatic or on request) → a person reviews and edits → approve: written to the knowledge base as a
historical-incident/release document AND added to the golden dataset as a PR case labelled with what really happened;
reject: nothing is stored. Nothing reaches the knowledge base without an approval.

The draft uses what ChangeRadar knows about the PR (change intelligence: facts, changed services, risk, blast radius,
release decision, strategy, blockers, tests) and, when the PR was deployed, the deployment's verdict with before/after
RED metrics per service and any incidents linked to the deployment or PR. When nothing was deployed, the record says
so instead of inventing post-deployment metrics.
"""
from __future__ import annotations

import time

import re
from datetime import datetime, timezone

from sqlalchemy import desc, or_, select
from sqlalchemy.orm import Session

from app.models.phase10_12 import ReleaseOutcomeRecord

OUTCOMES = ("success", "degraded", "failed", "not_deployed")


def _outcome_from(deployment, incidents) -> str:
    if deployment is None:
        return "not_deployed"
    if (deployment.verdict or "") == "failed" or any(i.severity in ("SEV1", "critical") for i in incidents):
        return "failed"
    if (deployment.verdict or "") == "degraded" or incidents:
        return "degraded"
    return "success"


def draft(db: Session, analysis_id: str, deployment_id: str | None = None, actor: str = "ChangeRadar") -> ReleaseOutcomeRecord:
    from app.models.application import ChangeRecord
    from app.models.change_intelligence import ChangeIntelligenceAnalysis
    from app.models.phase9_10 import DeploymentRecord, IncidentRecord
    from app.models.risk_assessment import RiskAssessment
    from app.services.ai_runs import quiet
    from app.services.deployment_strategy import build_deployment_plan, pr_facts
    analysis = db.get(ChangeIntelligenceAnalysis, analysis_id)
    if analysis is None:
        raise LookupError("Change analysis not found.")
    existing = db.scalar(select(ReleaseOutcomeRecord).where(ReleaseOutcomeRecord.analysis_id == analysis_id,
                                                           ReleaseOutcomeRecord.status == "pending_approval"))
    change = db.get(ChangeRecord, analysis.change_record_id)
    app_id = change.application_id if change else None
    deployment = db.get(DeploymentRecord, deployment_id) if deployment_id else db.scalar(
        select(DeploymentRecord).where(DeploymentRecord.change_analysis_id == analysis_id).order_by(desc(DeploymentRecord.started_at)))
    incidents = list(db.scalars(select(IncidentRecord).where(or_(IncidentRecord.change_analysis_id == analysis_id,
                                                                 IncidentRecord.deployment_id == (deployment.id if deployment else "-")))))
    risk = db.scalar(select(RiskAssessment).where(RiskAssessment.change_analysis_id == analysis_id).order_by(desc(RiskAssessment.created_at)))
    with quiet():
        plan = build_deployment_plan(db, analysis_id)
    facts = pr_facts(analysis)
    blast = sorted({c.get("component_name") or c.get("name") for c in (risk.affected_components if risk else []) if c.get("component_name") or c.get("name")})
    outcome = _outcome_from(deployment, incidents)
    pr = f"{analysis.repository}#{analysis.external_number}"
    comparisons = (deployment.verdict_details or {}).get("comparisons", []) if deployment else []
    metric_rows = [f"| {c['service']} | {c['status']} | {(c.get('before') or {}).get('error_rate', '–')}% → {(c.get('after') or {}).get('error_rate', '–')}% | "
                   f"{(c.get('before') or {}).get('contract_error_rate', '–')}% → {(c.get('after') or {}).get('contract_error_rate', '–')}% | "
                   f"{(c.get('before') or {}).get('p95_ms', '–')} → {(c.get('after') or {}).get('p95_ms', '–')} ms |" for c in comparisons]
    root = next((i.root_cause_hypothesis for i in incidents if i.root_cause_hypothesis), None)
    pr_title = (change.title if change else "") or f"{analysis.repository} #{analysis.external_number}"
    title = f"Release record: PR #{analysis.external_number} {pr_title[:120]} — {outcome.replace('_', ' ')}"
    lines = [
        f"# {title}", "",
        f"**PR:** {pr} · **Outcome:** {outcome.replace('_', ' ')} · **Recorded:** {datetime.now(timezone.utc).date().isoformat()}",
        f"**Changed services:** {', '.join(plan['services']) or 'none'} · **Blast radius:** {', '.join(blast) or 'not assessed'}",
        f"**Risk:** {plan['risk']['score']}/100 ({plan['risk']['level']}) · **Release decision:** {plan['decision']} · **Strategy:** {plan['strategy']}", "",
        "## What changed (PR facts)", *[f"- {f['id']}: {f['detail'][:200]}" for f in facts[:12]], "",
        "## Blockers and prerequisites found before release", *([f"- {b['title']}" for b in plan["blockers"] + plan["prerequisites"]] or ["- none"]), "",
        "## Post-deployment metrics",
    ]
    if deployment is None:
        lines.append("- Not recorded: no deployment of this PR was observed. The record holds the expected impact from change intelligence only.")
    else:
        lines += [f"Deployment {deployment.version} to {deployment.environment} on {deployment.started_at:%Y-%m-%d %H:%M} UTC · verdict **{deployment.verdict or 'not evaluated'}**", "",
                  "| Service | Status | 5xx | Rejected (contract 4xx) | p95 |", "|---|---|---|---|---|", *(metric_rows or ["| – | not evaluated | | | |"]),
                  *[f"- {x}" for x in (deployment.verdict_details or {}).get("findings", [])]]
    lines += ["", "## Failures and incidents", *([f"- {i.severity} {i.title} ({i.status}); root cause: {i.root_cause_hypothesis or 'not determined'}" for i in incidents] or ["- none linked"]),
              "", "## Root cause", root or "To be confirmed by the reviewer.", "", "## Lessons learned", "To be added by the reviewer."]
    record = existing or ReleaseOutcomeRecord(analysis_id=analysis_id, application_id=app_id, created_by=actor)
    edited = bool((existing.facts or {}).get("edited_by_reviewer")) if existing else False
    if edited:  # keep the reviewer's text; refresh only the observed facts
        record.facts = {**record.facts, "incidents": [{"id": i.id, "title": i.title, "severity": i.severity} for i in incidents],
                        "deployment": {"id": deployment.id, "version": deployment.version, "verdict": deployment.verdict} if deployment else None}
        db.commit()
        db.refresh(record)
        return record
    # model-written summary on top; reused while the underlying data is unchanged (refreshes happen on incident sync)
    import hashlib
    data_md = "\n".join(line for line in lines if not line.startswith("**PR:**"))
    data_hash = hashlib.sha256(data_md.encode()).hexdigest()[:16]
    prev = (existing.facts or {}).get("ai_summary") if existing else None
    summary = prev if prev and (existing.facts or {}).get("data_hash") == data_hash else None
    if summary is None and prev and prev.get("text") and time.time() - float(prev.get("at") or 0) < 120:
        summary = prev  # several incidents syncing at once: rewrite at most every 2 minutes (the facts below are always current)
    if summary is None:
        from app.services.ai_writer import byline, write
        result = write("release record", {"record": data_md}, {"summary": "3-5 short points: what this PR changed, what ChangeRadar expected before release, "
                       "and what was observed after release (deployment verdict, metrics, incidents) — or that no deployment was observed."},
                       purpose="write release record summary")
        summary = {"text": result["sections"].get("summary"), "byline": byline(result, "summary"), "at": time.time()}
    if summary.get("text"):
        lines[lines.index("## What changed (PR facts)"):lines.index("## What changed (PR facts)")] = ["## Summary", summary["text"], summary["byline"], ""]
    record.deployment_id = deployment.id if deployment else None
    record.outcome, record.title, record.content_md, record.root_cause = outcome, title[:300], "\n".join(lines), root
    record.confirmed_impacted = sorted({i_c for i in incidents for i_c in (i.impacted_components or []) if isinstance(i_c, str)}) or []
    record.facts = {"pr": pr, "repository": analysis.repository, "number": analysis.external_number, "changed_services": plan["services"],
                    "blast_radius": blast, "risk": plan["risk"], "decision": plan["decision"], "strategy": plan["strategy"],
                    "blockers": [b["title"] for b in plan["blockers"]], "deployment": {"id": deployment.id, "version": deployment.version, "verdict": deployment.verdict} if deployment else None,
                    "incidents": [{"id": i.id, "title": i.title, "severity": i.severity} for i in incidents], "fact_count": len(facts),
                    "data_hash": data_hash, "ai_summary": summary}
    if existing is None:
        db.add(record)
    db.commit()
    db.refresh(record)
    _task(db, record)
    return record


def refresh_pending(db: Session, analysis_id: str | None) -> None:
    """Keep a pending record current (e.g. an incident was linked after the draft) until someone reviews it."""
    if not analysis_id:
        return
    pending = db.scalar(select(ReleaseOutcomeRecord).where(ReleaseOutcomeRecord.analysis_id == analysis_id, ReleaseOutcomeRecord.status == "pending_approval"))
    if pending is not None:
        draft(db, analysis_id, pending.deployment_id, pending.created_by or "ChangeRadar")


def update(db: Session, record_id: str, changes: dict) -> ReleaseOutcomeRecord:
    record = db.get(ReleaseOutcomeRecord, record_id)
    if record is None:
        raise LookupError("Release record not found.")
    if record.status != "pending_approval":
        raise ValueError(f"The record is already {record.status}; it can no longer be edited.")
    if "outcome" in changes and changes["outcome"] not in OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}.")
    old_outcome = record.outcome
    for key in ("title", "outcome", "content_md", "root_cause", "lessons", "confirmed_impacted"):
        if key in changes and changes[key] is not None:
            setattr(record, key, changes[key])
    if changes.get("outcome") and changes["outcome"] != old_outcome and not changes.get("title"):
        old_suffix, new_suffix = f"— {old_outcome.replace('_', ' ')}", f"— {record.outcome.replace('_', ' ')}"
        if record.title.endswith(old_suffix):
            record.title = record.title[: -len(old_suffix)] + new_suffix
            record.content_md = record.content_md.replace(old_suffix, new_suffix, 1)
    if changes.get("confirmed_impacted") is not None and "## Confirmed impact" not in record.content_md:
        record.content_md = record.content_md.replace("## Root cause", "## Confirmed impact (reviewer)\n" + (", ".join(record.confirmed_impacted) or "none") + "\n\n## Root cause", 1)
    record.facts = {**(record.facts or {}), "edited_by_reviewer": True}
    if changes.get("root_cause") is not None:
        record.content_md = re.sub(r"(## Root cause\n)(.*?)(\n\n## |\Z)", lambda m: m.group(1) + changes["root_cause"] + m.group(3), record.content_md, flags=re.S)
    if changes.get("lessons") is not None:
        record.content_md = re.sub(r"(## Lessons learned\n)(.*)\Z", lambda m: m.group(1) + changes["lessons"], record.content_md, flags=re.S)
    db.commit()
    db.refresh(record)
    return record


def decide(db: Session, record_id: str, decision: str, reviewer: str, comment: str | None = None) -> ReleaseOutcomeRecord:
    from app.services.knowledge_service import ingest_document
    from app.services.quality_eval import add_case
    record = db.get(ReleaseOutcomeRecord, record_id)
    if record is None:
        raise LookupError("Release record not found.")
    if record.status != "pending_approval":
        raise ValueError(f"The record is already {record.status}.")
    if decision not in ("approve", "reject"):
        raise ValueError("decision must be approve or reject.")
    if decision == "reject" and not (comment or "").strip():
        raise ValueError("Say why the record is rejected.")
    record.reviewed_by, record.review_comment, record.reviewed_at = reviewer, comment, datetime.now(timezone.utc)
    if decision == "reject":
        record.status = "rejected"
        db.commit()
        _task(db, record)
        return record
    f = record.facts or {}
    doc_id = f"release-{re.sub(r'[^a-z0-9]+', '-', str(f.get('repository', 'repo')).lower()).strip('-')}-pr{f.get('number')}"
    text = record.content_md + f"\n\n_Approved by {reviewer} on {record.reviewed_at:%Y-%m-%d}._" + (f" Reviewer note: {comment}" if comment else "")
    ingest_document(db, document_id=doc_id, title=record.title, text=text, source="changeradar:release-outcome",
                    source_type="incident", application_id=record.application_id,
                    metadata={"category": "incidents", "kind": "release_outcome", "outcome": record.outcome, "pr": f.get("pr"), "approved_by": reviewer})
    # the real outcome becomes a golden PR case, so future evaluations are measured against what actually happened
    impacted = record.confirmed_impacted or []
    case = {"id": f"real-pr-{re.sub(r'[^a-z0-9]+', '-', str(f.get('repository', '')).lower())[-40:]}-{f.get('number')}", "dataset": f"app:{record.application_id}",
            "suite": "pr", "category": f"real_{record.outcome}", "repository": f.get("repository"), "pr": f.get("number"), "title": record.title,
            "source": "approved release record", "expected": {
                "changed_services": [s.lower().replace(" ", "-") for s in f.get("changed_services", [])],
                "impacted_services": [s.lower().replace(" ", "-") for s in impacted if s.lower().replace(" ", "-") not in [x.lower().replace(" ", "-") for x in f.get("changed_services", [])]],
                "breaking": record.outcome in ("degraded", "failed"), "blocked": record.outcome in ("degraded", "failed") or f.get("decision") == "blocked",
                "risk_band": "High" if record.outcome == "failed" else {"Critical": "High", "High": "High", "Medium": "Medium"}.get(str((f.get("risk") or {}).get("level")), "Low"),
                "must_mention": []}}
    add_case(db, "pr", case)
    record.status, record.knowledge_document_id, record.golden_case_id = "approved", doc_id, case["id"]
    db.commit()
    db.refresh(record)
    _task(db, record)
    return record


def _task(db: Session, record: ReleaseOutcomeRecord) -> None:
    from app.services.task_service import _close_missing, upsert
    key = f"release-record:{record.id}"
    if record.status == "pending_approval":
        upsert(db, key=key, title=f"Review release record for {record.facts.get('pr', 'PR')} ({record.outcome.replace('_', ' ')})",
               detail="Check the outcome, the services that were actually affected, the root cause and lessons; approve to add it to the knowledge base.",
               source_kind="release_plan", source_id=record.analysis_id, source_label="Release record", link=f"/knowledge?record={record.id}",
               priority="P2", application_id=record.application_id)
        keep = {key}
    else:
        keep = set()
    _close_missing(db, key, keep, f"release record {record.status}")
    db.commit()


def record_out(r: ReleaseOutcomeRecord) -> dict:
    return {"id": r.id, "application_id": r.application_id, "analysis_id": r.analysis_id, "deployment_id": r.deployment_id, "status": r.status,
            "outcome": r.outcome, "title": r.title, "content_md": r.content_md, "facts": r.facts, "confirmed_impacted": r.confirmed_impacted,
            "root_cause": r.root_cause, "lessons": r.lessons, "created_by": r.created_by, "reviewed_by": r.reviewed_by,
            "review_comment": r.review_comment, "reviewed_at": r.reviewed_at, "knowledge_document_id": r.knowledge_document_id,
            "golden_case_id": r.golden_case_id, "created_at": r.created_at, "updated_at": r.updated_at}
