from datetime import datetime, timezone
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import desc, select
from sqlalchemy.orm import Session, sessionmaker

from app.db.session import get_db
from app.models.application import ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.phase9_10 import ReleaseIntelligenceRun

router = APIRouter(prefix="/release-intelligence", tags=["multi-agent release intelligence"])


class DecisionIn(BaseModel):
    decision: str = Field(pattern=r"^(approved|rejected|changes_requested)$")
    reviewer: str = Field(min_length=2, max_length=160)
    comment: str = Field(default="", max_length=4000)


class AnalyzeOptions(BaseModel):
    require_approval: bool = True


def _evidence(db: Session, analysis: ChangeIntelligenceAnalysis) -> tuple[dict, ChangeRecord | None]:
    change = db.get(ChangeRecord, analysis.change_record_id)
    pr_facts = [{k: v for k, v in row.items() if k != "type"} for row in (analysis.evidence or []) if isinstance(row, dict) and row.get("type") == "pr_fact"]
    evidence = {
        "repository": analysis.repository, "pull_request": analysis.external_number,
        "title": change.title if change else "", "summary": analysis.summary,
        "semantic_change": analysis.semantic_change, "change_categories": analysis.change_categories,
        "affected_components": analysis.affected_components, "potential_impacts": analysis.potential_impacts,
        "risk_signals": analysis.risk_signals, "test_recommendations": analysis.test_recommendations,
        "heuristic_risk_score": analysis.heuristic_risk_score, "heuristic_risk_level": analysis.heuristic_risk_level,
        "pr_facts": pr_facts,
        "evidence": [row for row in (analysis.evidence or []) if not (isinstance(row, dict) and row.get("type") == "pr_fact")],
        "limitations": analysis.limitations,
    }
    verdict = next((row for row in (analysis.evidence or []) if isinstance(row, dict) and row.get("type") == "ai_verdict"), None)
    if verdict:
        # The investigation already read the code once; specialists reason from its verdict and the facts, not raw files.
        v = verdict["verdict"]
        evidence["investigation"] = {k: v.get(k) for k in ("decision", "decision_reason", "risk_level", "risk_reasons", "what_changed",
                                                           "blast_radius", "tests", "rollout", "open_questions", "unproven", "confidence")}
        evidence["evidence"] = [{"type": row.get("type"), "file": row.get("file")} for row in evidence["evidence"]
                                if isinstance(row, dict) and row.get("file")][:60]
    if change and change.application_id:
        from app.services.dependency_graph import get_application_graph, get_blast_radius
        graph = get_application_graph(change.application_id)
        changed_ids = [item.get("component_id") for item in (analysis.affected_components or []) if item.get("component_id")]
        # compact, readable lines instead of raw graph records (the same block goes to every specialist)
        names = {n["id"]: n.get("name") or n["id"] for n in graph.get("nodes", [])}
        evidence["dependency_graph_edges"] = [f"{names.get(e['source'], e['source'])} -> {names.get(e['target'], e['target'])} ({e.get('relationship_type', 'DEPENDS_ON')})"
                                              for e in graph["edges"] if e["source"] in changed_ids or e["target"] in changed_ids][:40]
        radius = get_blast_radius(change.application_id, changed_ids) if changed_ids else {"components": [], "graph_available": False}
        evidence["blast_radius"] = {"graph_available": radius.get("graph_available", True),
                                    "components": [{k: c.get(k) for k in ("component_name", "depth", "confidence")} for c in radius.get("components", [])][:25]}
        try:
            from app.services.knowledge_service import hybrid_search
            routes = " ".join(str(f["data"].get("path") or f["data"].get("route") or "") for f in pr_facts if f.get("data"))
            evidence["historical_evidence"] = [{**{k: r.get(k) for k in ("document_id", "title", "source_type")}, "text": str(r.get("text") or "")[:250]}
                                               for r in hybrid_search(
                db, f"{analysis.repository} {change.title} {routes}".strip(), top_k=5, application_id=change.application_id,
                source_types=["change_analysis", "incident", "runbook", "architecture", "document"],
            )]
        except Exception as retrieval_error:
            evidence["historical_retrieval_limitation"] = type(retrieval_error).__name__
    return evidence, change


def _serialize(row: ReleaseIntelligenceRun, status: dict | None = None) -> dict:
    out = {"id": row.id, "change_analysis_id": row.change_analysis_id, "application_id": row.application_id, "status": row.status,
           "mode": row.mode, "thread_id": row.thread_id, "specialist_results": row.specialist_results, "overall_summary": row.overall_summary,
           "recommendations": row.recommendations, "limitations": row.limitations, "mean_specialist_confidence": row.mean_specialist_confidence,
           "completed_specialists": row.completed_specialists, "error": row.error, "decision": row.decision, "decided_by": row.decided_by,
           "decision_comment": row.decision_comment, "decided_at": row.decided_at, "created_at": row.created_at, "updated_at": row.updated_at}
    if status is not None:
        out["checkpoint"] = {k: status.get(k) for k in ("completed_specialists", "pending_nodes", "awaiting_approval", "checkpoint_id", "errors")}
        if row.status in {"running", "interrupted", "failed"} and status.get("specialist_results"):
            out.update({k: status[k] for k in ("specialist_results", "overall_summary", "recommendations",
                                                "mean_specialist_confidence", "limitations", "mode")})
            out["completed_specialists"] = status["completed_specialists"]
    return out


def _apply_status(row: ReleaseIntelligenceRun, status: dict, analysis_limitations: list | None = None) -> None:
    row.completed_specialists = status["completed_specialists"]
    combined = status.get("combined")
    if combined:
        row.specialist_results = combined.get("specialist_results", {})
        note = combined.get("overall_summary_note")
        row.overall_summary = combined.get("overall_summary", "") + (f"\n\n({note})" if note else "")
        row.recommendations = combined.get("recommendations", [])
        row.mean_specialist_confidence = combined.get("mean_specialist_confidence")
        row.mode = combined.get("mode", row.mode)
        row.limitations = list(dict.fromkeys(list(analysis_limitations or row.limitations or []) + list(combined.get("limitations", []))))
    decision = status.get("decision")
    if status["awaiting_approval"]:
        row.status = "awaiting_approval"
    elif decision:
        row.status = {"approved": "approved", "auto_approved": "approved", "rejected": "rejected", "changes_requested": "changes_requested"}[decision["decision"]]
        row.decision, row.decided_by, row.decision_comment = decision["decision"], decision.get("reviewer"), decision.get("comment")
        row.decided_at = row.decided_at or datetime.now(timezone.utc)
    elif status["pending_nodes"]:
        row.status = "interrupted"
    row.error = None if row.status != "failed" else row.error


def _callbacks():
    try:
        from app.services.ai_observability import get_langfuse_callbacks
        return get_langfuse_callbacks()
    except Exception:
        return None


def _flush():
    try:
        from app.services.ai_observability import flush_langfuse
        flush_langfuse()
    except Exception:
        pass


def _run_release_graph(run_id: str, session_factory, resume: bool = False, auto_approve: bool = False) -> None:
    from app.ai.agents import release_intelligence as ri

    with session_factory() as db:
        row = db.get(ReleaseIntelligenceRun, run_id)
        if row is None or row.status != "running":
            return
        try:
            if resume:
                checkpoint = ri.thread_status(row.thread_id)
                if checkpoint.get("checkpoint_id"):
                    status = ri.resume_run(row.thread_id, callbacks=_callbacks())
                    _apply_status(row, status)
                else:
                    analysis = db.get(ChangeIntelligenceAnalysis, row.change_analysis_id)
                    if analysis is None:
                        raise LookupError("Change analysis not found.")
                    evidence, _ = _evidence(db, analysis)
                    status = ri.start_run(row.thread_id, evidence, callbacks=_callbacks())
                    _apply_status(row, status, analysis.limitations)
            else:
                analysis = db.get(ChangeIntelligenceAnalysis, row.change_analysis_id)
                if analysis is None:
                    raise LookupError("Change analysis not found.")
                evidence, _ = _evidence(db, analysis)
                if auto_approve:
                    evidence["_auto_approve"] = True
                status = ri.start_run(row.thread_id, evidence, callbacks=_callbacks())
                _apply_status(row, status, analysis.limitations)
        except Exception as exc:
            row.status, row.error = "failed", f"{type(exc).__name__}: {str(exc)[:500]}"
            try:
                row.completed_specialists = ri.thread_status(row.thread_id)["completed_specialists"]
            except Exception:
                pass
        finally:
            _flush()
        db.commit()


@router.post("/analyze/{analysis_id}", status_code=201)
def analyze_release(analysis_id: str, background_tasks: BackgroundTasks, options: AnalyzeOptions | None = None,
                    db: Session = Depends(get_db)):
    analysis = db.get(ChangeIntelligenceAnalysis, analysis_id)
    if not analysis:
        raise HTTPException(404, "Change analysis not found.")
    change = db.get(ChangeRecord, analysis.change_record_id)
    row = ReleaseIntelligenceRun(change_analysis_id=analysis.id, application_id=change.application_id if change else None,
                                 status="running", thread_id=uuid4().hex, limitations=list(analysis.limitations or []))
    db.add(row)
    db.commit()
    db.refresh(row)
    background_tasks.add_task(_run_release_graph, row.id, sessionmaker(bind=db.get_bind(), expire_on_commit=False),
                              False, bool(options and not options.require_approval))
    return _serialize(row)


@router.get("/runs")
def list_release_runs(application_id: str | None = None, change_analysis_id: str | None = None,
                      status: str | None = None, limit: int = 50, db: Session = Depends(get_db)):
    query = select(ReleaseIntelligenceRun)
    if application_id:
        query = query.where(ReleaseIntelligenceRun.application_id == application_id)
    if change_analysis_id:
        query = query.where(ReleaseIntelligenceRun.change_analysis_id == change_analysis_id)
    if status:
        query = query.where(ReleaseIntelligenceRun.status == status)
    rows = db.scalars(query.order_by(desc(ReleaseIntelligenceRun.created_at)).limit(max(1, min(limit, 100)))).all()
    return [_serialize(r) for r in rows]


@router.get("/runs/{run_id}")
def get_release_run(run_id: str, db: Session = Depends(get_db)):
    from app.ai.agents import release_intelligence as ri

    row = db.get(ReleaseIntelligenceRun, run_id)
    if not row:
        raise HTTPException(404, "Release intelligence run not found.")
    status = None
    if row.thread_id:
        try:
            status = ri.thread_status(row.thread_id)
        except Exception:
            status = None
    return _serialize(row, status)


@router.post("/runs/{run_id}/resume")
def resume_release_run(run_id: str, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    """Recover a failed or interrupted run from its last checkpoint."""
    from app.ai.agents import release_intelligence as ri

    row = db.get(ReleaseIntelligenceRun, run_id)
    if not row or not row.thread_id:
        raise HTTPException(404, "Durable release intelligence run not found.")
    if row.status not in {"failed", "interrupted"}:
        raise HTTPException(409, f"Run is {row.status}; only failed or interrupted runs can be resumed.")
    before = ri.thread_status(row.thread_id)
    row.status = "running"
    db.commit()
    db.refresh(row)
    background_tasks.add_task(_run_release_graph, row.id, sessionmaker(bind=db.get_bind(), expire_on_commit=False), True)
    return {**_serialize(row), "recovered_from_checkpoint": {"specialists_already_completed": before["completed_specialists"],
                                                             "pending_nodes_before_resume": before["pending_nodes"]}}


@router.post("/runs/{run_id}/decision")
def decide_release_run(run_id: str, payload: DecisionIn, db: Session = Depends(get_db)):
    from app.ai.agents import release_intelligence as ri

    row = db.get(ReleaseIntelligenceRun, run_id)
    if not row or not row.thread_id:
        raise HTTPException(404, "Durable release intelligence run not found.")
    if row.status != "awaiting_approval":
        raise HTTPException(409, f"Run is {row.status}; a decision can only be recorded while awaiting approval.")
    try:
        status = ri.submit_decision(row.thread_id, payload.model_dump(), callbacks=_callbacks())
    except Exception as exc:
        raise HTTPException(400, f"Decision could not be applied: {type(exc).__name__}") from exc
    _apply_status(row, status)
    db.commit()
    db.refresh(row)
    return _serialize(row)


def recover_interrupted_runs(db: Session) -> int:
    """At startup, runs left 'running' by a stopped process become 'interrupted' (resumable)."""
    rows = db.scalars(select(ReleaseIntelligenceRun).where(ReleaseIntelligenceRun.status == "running")).all()
    for row in rows:
        row.status = "interrupted" if row.thread_id else "failed"
        row.error = "Process stopped while the run was executing; resume from the last checkpoint."
    db.commit()
    return len(rows)
