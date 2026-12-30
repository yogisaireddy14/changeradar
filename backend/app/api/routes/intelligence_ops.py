"""Phase 10–12 API: assistant, deployment intelligence, observability, incidents, MCP capabilities, quality,
enterprise connectors, administration and the command-center overview."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session

from app.core.security import actor_name
from app.db.session import get_db
from app.models.application import Application, ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.phase9_10 import DeploymentRecord, IncidentRecord, MCPServer, ReleaseIntelligenceRun, RemediationProposal, TelemetrySignal
from app.models.phase10_12 import GeneratedDocument, IncidentEvent, MCPToolBinding, ObservabilitySource
from app.models.risk_assessment import RiskAssessment

router = APIRouter()


def _app_or_404(db: Session, application_id: str) -> Application:
    app = db.get(Application, application_id)
    if app is None:
        raise HTTPException(404, "Application not found.")
    return app


# =========================================================================== assistant
class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    application_id: str | None = None
    analysis_id: str | None = None
    history: list[dict] = Field(default_factory=list, max_length=20)


class DocIn(BaseModel):
    doc_type: str = Field(pattern="^(deployment_plan|release_notes|rollback_runbook|test_plan|risk_report|incident_postmortem)$")
    analysis_id: str | None = None
    incident_id: str | None = None


@router.get("/assistant/status", tags=["assistant"])
def assistant_status():
    from app.ai.llm_gateway import llm_status
    return llm_status()


@router.post("/assistant/ask", tags=["assistant"])
def assistant_ask(payload: AskIn, db: Session = Depends(get_db)):
    from app.services.assistant import ask
    if payload.application_id:
        _app_or_404(db, payload.application_id)
    return ask(db, payload.question, payload.application_id, payload.analysis_id, payload.history)


@router.get("/assistant/deployment-plan/{analysis_id}", tags=["assistant"])
def deployment_plan(analysis_id: str, db: Session = Depends(get_db)):
    from app.services.assistant import required_documents
    from app.services.deployment_strategy import build_deployment_plan
    try:
        plan = build_deployment_plan(db, analysis_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    existing = {d.doc_type: d.id for d in db.scalars(select(GeneratedDocument).where(GeneratedDocument.change_analysis_id == analysis_id))}
    plan["documents_required"] = [{**d, "document_id": existing.get(d["doc_type"])} for d in required_documents(plan)]
    from app.models.change_intelligence import ChangeIntelligenceAnalysis as _A
    from app.services.task_service import sync_release_plan
    analysis = db.get(_A, analysis_id)
    change = db.get(ChangeRecord, analysis.change_record_id) if analysis else None
    if analysis:
        from app.services.deployment_strategy import enrich_release_plan
        plan = enrich_release_plan(plan, analysis)
    plan["tasks"] = sync_release_plan(db, analysis, plan, change.application_id if change else None)
    if plan.get("decided_by") != "ai":  # with a verdict the summary points already come from the investigation (no extra call)
        plan["ai_summary"] = _plan_summary(analysis_id, plan)
    return plan


_PLAN_SUMMARIES: dict[tuple, dict] = {}


def _plan_summary(analysis_id: str, plan: dict) -> dict:
    """Model-written summary of the release plan, cached while the plan's substance is unchanged."""
    import hashlib
    import json as _json
    core = {k: plan.get(k) for k in ("decision", "strategy", "summary", "services", "risk")}
    core["blockers"] = [{"title": b["title"], "problem": b["problem"][:400], "fix": b["fix"][:2]} for b in plan.get("blockers", [])]
    core["prerequisites"] = [{"title": p["title"], "fix": p["fix"][:1]} for p in plan.get("prerequisites", [])]
    core["rollout"] = plan.get("rollout")
    key = (analysis_id, hashlib.sha256(_json.dumps(core, sort_keys=True, default=str).encode()).hexdigest()[:16])
    if key in _PLAN_SUMMARIES:
        return _PLAN_SUMMARIES[key]
    from app.services.ai_writer import byline, write
    result = write("release plan", core, {"summary": "For the engineer deciding on this release, 2-4 short points: can it ship, what exactly must be "
                                          "fixed first and why, and how it should be rolled out."}, purpose="summarise release plan")
    out = {"text": result["sections"].get("summary"), "model": result["model"], "note": byline(result, "summary")}
    if result["ran"]:  # cache model answers; retry later when no model was available
        if len(_PLAN_SUMMARIES) > 500:
            _PLAN_SUMMARIES.clear()
        _PLAN_SUMMARIES[key] = out
    return out



@router.post("/assistant/documents", status_code=201, tags=["assistant"])
def create_document(payload: DocIn, db: Session = Depends(get_db)):
    from app.services.assistant import generate_document
    try:
        doc = generate_document(db, payload.doc_type, analysis_id=payload.analysis_id, incident_id=payload.incident_id, actor=actor_name())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _doc_out(doc, full=True)


@router.post("/assistant/documents/required/{analysis_id}", status_code=201, tags=["assistant"])
def create_required_documents(analysis_id: str, db: Session = Depends(get_db)):
    plan = deployment_plan(analysis_id, db)
    from app.services.assistant import generate_document
    created = [_doc_out(generate_document(db, d["doc_type"], analysis_id=analysis_id, actor=actor_name()))
               for d in plan["documents_required"] if not d["document_id"]]
    return {"created": created}


def _doc_out(d: GeneratedDocument, full: bool = False) -> dict:
    out = {"id": d.id, "doc_type": d.doc_type, "title": d.title, "application_id": d.application_id, "change_analysis_id": d.change_analysis_id,
           "incident_id": d.incident_id, "knowledge_document_id": d.knowledge_document_id, "created_by": d.created_by, "created_at": d.created_at}
    return {**out, "content_md": d.content_md} if full else out


@router.get("/assistant/documents", tags=["assistant"])
def list_documents(application_id: str | None = None, analysis_id: str | None = None, incident_id: str | None = None, db: Session = Depends(get_db)):
    stmt = select(GeneratedDocument)
    for col, val in ((GeneratedDocument.application_id, application_id), (GeneratedDocument.change_analysis_id, analysis_id),
                     (GeneratedDocument.incident_id, incident_id)):
        if val:
            stmt = stmt.where(col == val)
    return [_doc_out(d) for d in db.scalars(stmt.order_by(desc(GeneratedDocument.created_at)).limit(200))]


@router.get("/assistant/documents/{doc_id}", tags=["assistant"])
def get_document(doc_id: str, db: Session = Depends(get_db)):
    d = db.get(GeneratedDocument, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found.")
    return _doc_out(d, full=True)


@router.get("/assistant/documents/{doc_id}/download", tags=["assistant"])
def download_document(doc_id: str, format: str = "md", db: Session = Depends(get_db)):
    d = db.get(GeneratedDocument, doc_id)
    if d is None:
        raise HTTPException(404, "Document not found.")
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in d.title)[:80]
    if format == "docx":
        from app.services.assistant import markdown_to_docx
        return Response(markdown_to_docx(d.content_md), media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        headers={"Content-Disposition": f'attachment; filename="{safe}.docx"'})
    return Response(d.content_md, media_type="text/markdown", headers={"Content-Disposition": f'attachment; filename="{safe}.md"'})


# =========================================================================== deployment intelligence (Phase 10)
@router.get("/operations/deployments/{deployment_id}", tags=["deployment and observability"])
def deployment_detail(deployment_id: str, db: Session = Depends(get_db)):
    from app.services.deployment_intel import pipeline_error

    d = db.get(DeploymentRecord, deployment_id)
    if d is None:
        raise HTTPException(404, "Deployment not found.")
    return {"id": d.id, "application_id": d.application_id, "environment": d.environment, "version": d.version, "status": d.status,
            "commit_sha": d.commit_sha, "repository": d.repository, "strategy": d.strategy, "change_analysis_id": d.change_analysis_id,
            "verdict": d.verdict, "verdict_details": d.verdict_details, "started_at": d.started_at, "finished_at": d.finished_at,
            "deployed_by": d.deployed_by, "metadata": d.metadata_json, "pipeline_error": pipeline_error(d.metadata_json)}


@router.post("/operations/deployments/{deployment_id}/evaluate", tags=["deployment and observability"])
def evaluate(deployment_id: str, window_minutes: int | None = None, db: Session = Depends(get_db)):
    from app.services.deployment_intel import evaluate_deployment
    try:
        return evaluate_deployment(db, deployment_id, window_minutes)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/operations/deployments/{deployment_id}/gate", tags=["deployment and observability"])
def rollout_gate(deployment_id: str, stage: str | None = None, db: Session = Depends(get_db)):
    """AI judges the current rollout stage: continue, pause or roll back (kept in the release's gate history)."""
    from app.services.deployment_intel import gate
    try:
        return gate(db, deployment_id, stage)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


class TimingIn(BaseModel):
    application_id: str
    analysis_id: str | None = None


@router.post("/operations/release-timing", tags=["deployment and observability"])
def release_timing(payload: TimingIn, db: Session = Depends(get_db)):
    """AI advice on when to release: now, wait (and for which window) or not today."""
    from app.services.deployment_intel import release_timing as run
    _app_or_404(db, payload.application_id)
    return run(db, payload.application_id, payload.analysis_id)


@router.post("/operations/simulate/{analysis_id}", tags=["deployment and observability"])
def simulate(analysis_id: str, application_id: str | None = None, db: Session = Depends(get_db)):
    from app.services.deployment_intel import simulate_rollout
    try:
        return simulate_rollout(db, analysis_id, application_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.get("/operations/dora", tags=["deployment and observability"])
def dora_metrics(application_id: str, days: int = 30, db: Session = Depends(get_db)):
    from app.services.deployment_intel import dora
    _app_or_404(db, application_id)
    return dora(db, application_id, max(1, min(days, 365)))


@router.get("/operations/cicd", tags=["deployment and observability"])
def cicd(application_id: str, request: Request, db: Session = Depends(get_db)):
    from app.services.deployment_intel import cicd_snippets
    _app_or_404(db, application_id)
    return cicd_snippets(str(request.base_url).rstrip("/") + "/api/v1", application_id)


# =========================================================================== observability
class SourceIn(BaseModel):
    kind: str = Field(pattern="^(otlp|scrape|prometheus|mcp|grafana_cloud)$")
    name: str = Field(min_length=2, max_length=160)
    config: dict = Field(default_factory=dict)
    slo_availability: float = Field(default=99.5, ge=50, le=100)
    slo_latency_ms: float = Field(default=500, gt=0, le=600000)


@router.get("/observability/applications/{application_id}/overview", tags=["observability"])
def observability_overview(application_id: str, window_minutes: int = 60, db: Session = Depends(get_db)):
    from app.services.observability import overview
    _app_or_404(db, application_id)
    return overview(db, application_id, window_minutes)


@router.get("/observability/applications/{application_id}/briefing", tags=["observability"])
def observability_briefing(application_id: str, window_minutes: int = 60, refresh: bool = False, db: Session = Depends(get_db)):
    """Model-written health briefing (status, points, suspect services, findings from the traces, next steps).
    Regenerated only when the health picture changes; otherwise the last one is returned."""
    from app.services.ops_briefing import briefing
    _app_or_404(db, application_id)
    return briefing(db, application_id, window_minutes, refresh)


@router.get("/observability/applications/{application_id}/traces", tags=["observability"])
def observability_traces(application_id: str, window_minutes: int = 60, db: Session = Depends(get_db)):
    """Recent failing and slow traces."""
    from app.services.ops_traces import list_traces
    _app_or_404(db, application_id)
    return list_traces(db, application_id, window_minutes)


@router.post("/observability/traces/{trace_id}/explain", tags=["observability"])
def explain_trace(trace_id: str, application_id: str, db: Session = Depends(get_db)):
    """The trace's spans as a waterfall, and the model's hop-by-hop explanation (bottleneck, where an error started)."""
    from app.services.ops_traces import explain_trace as run
    _app_or_404(db, application_id)
    try:
        return run(db, application_id, trace_id)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/observability/applications/{application_id}/error-signatures", tags=["observability"])
def error_signatures(application_id: str, window_minutes: int = 60, db: Session = Depends(get_db)):
    """Error patterns, flagged when new since the latest release, labelled by the model."""
    from app.services.ops_traces import error_signatures as run
    _app_or_404(db, application_id)
    return run(db, application_id, window_minutes)


@router.get("/observability/applications/{application_id}/sources", tags=["observability"])
def list_sources(application_id: str, db: Session = Depends(get_db)):
    _app_or_404(db, application_id)
    return [{"id": s.id, "kind": s.kind, "name": s.name, "config": s.config, "slo_availability": s.slo_availability,
             "slo_latency_ms": s.slo_latency_ms, "last_status": s.last_status, "last_error": s.last_error}
            for s in db.scalars(select(ObservabilitySource).where(ObservabilitySource.application_id == application_id))]


@router.post("/observability/applications/{application_id}/sources", status_code=201, tags=["observability"])
def add_source(application_id: str, payload: SourceIn, db: Session = Depends(get_db)):
    _app_or_404(db, application_id)
    if payload.kind == "grafana_cloud":
        from app.services.grafana_cloud import validate_config
        try:
            validate_config(payload.config)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if db.scalar(select(ObservabilitySource).where(ObservabilitySource.application_id == application_id,
                                                       ObservabilitySource.kind == "grafana_cloud")):
            raise HTTPException(409, "This application already has a Grafana Cloud source.")
    if payload.kind == "scrape" and not payload.config.get("targets"):
        raise HTTPException(422, "A scrape source needs config.targets: [{service, url}].")
    if payload.kind == "prometheus" and not payload.config.get("url"):
        raise HTTPException(422, "A prometheus source needs config.url.")
    row = ObservabilitySource(application_id=application_id, **payload.model_dump())
    db.add(row); db.commit(); db.refresh(row)
    return {"id": row.id, "kind": row.kind, "name": row.name}


@router.patch("/observability/sources/{source_id}", tags=["observability"])
def update_source(source_id: str, payload: SourceIn, db: Session = Depends(get_db)):
    row = db.get(ObservabilitySource, source_id)
    if row is None:
        raise HTTPException(404, "Source not found.")
    if payload.kind == "grafana_cloud":
        from app.services.grafana_cloud import validate_config
        try:
            validate_config(payload.config)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if db.scalar(select(ObservabilitySource).where(ObservabilitySource.application_id == row.application_id,
                ObservabilitySource.kind == "grafana_cloud", ObservabilitySource.id != row.id)):
            raise HTTPException(409, "This application already has a Grafana Cloud source.")
    for k, v in payload.model_dump().items():
        setattr(row, k, v)
    db.commit()
    return {"id": row.id}


@router.delete("/observability/sources/{source_id}", tags=["observability"])
def delete_source(source_id: str, db: Session = Depends(get_db)):
    row = db.get(ObservabilitySource, source_id)
    if row is None:
        raise HTTPException(404, "Source not found.")
    db.delete(row); db.commit()
    return {"deleted": True}


@router.post("/observability/sources/{source_id}/refresh", tags=["observability"])
async def refresh(source_id: str, window_minutes: int = 60, db: Session = Depends(get_db)):
    from app.services.observability import refresh_source
    row = db.get(ObservabilitySource, source_id)
    if row is None:
        raise HTTPException(404, "Source not found.")
    return await refresh_source(db, row, window_minutes)


# =========================================================================== incidents (Phase 11)
class StatusIn(BaseModel):
    status: str = Field(pattern="^(open|acknowledged|investigating|mitigated|resolved)$")
    note: str | None = Field(default=None, max_length=2000)


class NoteIn(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class DecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    comment: str | None = Field(default=None, max_length=2000)


@router.get("/incidents", tags=["incidents"])
def incidents(application_id: str | None = None, status: str | None = None, db: Session = Depends(get_db)):
    from app.services.incident_service import incident_out
    stmt = select(IncidentRecord)
    if application_id:
        stmt = stmt.where(IncidentRecord.application_id == application_id)
    if status == "active":
        stmt = stmt.where(IncidentRecord.status != "resolved")
    elif status:
        stmt = stmt.where(IncidentRecord.status == status)
    return [incident_out(i) for i in db.scalars(stmt.order_by(desc(IncidentRecord.last_seen_at)).limit(200))]


@router.get("/incidents/stats", tags=["incidents"])
def incident_stats(application_id: str | None = None, db: Session = Depends(get_db)):
    from app.services.incident_service import stats
    return stats(db, application_id)


@router.post("/incidents/detect", tags=["incidents"])
def detect(application_id: str, window_minutes: int = 15, db: Session = Depends(get_db)):
    from app.services.incident_service import detect as run
    _app_or_404(db, application_id)
    return run(db, application_id, max(5, min(window_minutes, 240)))


@router.get("/incidents/{incident_id}", tags=["incidents"])
def incident(incident_id: str, db: Session = Depends(get_db)):
    from app.services.incident_service import incident_detail
    if db.get(IncidentRecord, incident_id) is None:
        raise HTTPException(404, "Incident not found.")
    return incident_detail(db, incident_id)


@router.post("/incidents/{incident_id}/investigate", tags=["incidents"])
def investigate(incident_id: str, db: Session = Depends(get_db)):
    from app.services.incident_service import investigate as run
    try:
        return run(db, incident_id, actor_name())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/incidents/{incident_id}/ai-fix", status_code=201, tags=["incidents"])
def incident_ai_fix(incident_id: str, db: Session = Depends(get_db)):
    """AI writes the smallest safe fix and a regression test; it becomes a proposal that a human must approve."""
    from app.services.ai_fix import propose
    try:
        return propose(db, incident_id, actor_name())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(422, str(exc)) from exc


class LessonDecisionIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")


@router.post("/incidents/{incident_id}/lessons", status_code=201, tags=["incidents"])
def incident_lessons(incident_id: str, db: Session = Depends(get_db)):
    """AI turns the incident into lessons for future PRs; each needs approval before PR analysis uses it."""
    from app.services.lessons import extract
    try:
        return extract(db, incident_id, actor_name())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/lessons", tags=["incidents"])
def list_lessons(application_id: str | None = None, status: str | None = None, incident_id: str | None = None, db: Session = Depends(get_db)):
    from app.services.lessons import listing
    return listing(db, application_id, status, incident_id)


@router.post("/lessons/{lesson_id}/decision", tags=["incidents"])
def decide_lesson(lesson_id: str, payload: LessonDecisionIn, db: Session = Depends(get_db)):
    from app.services.lessons import decide
    try:
        return decide(db, lesson_id, payload.decision, actor_name())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc


@router.post("/incidents/{incident_id}/status", tags=["incidents"])
def set_status(incident_id: str, payload: StatusIn, db: Session = Depends(get_db)):
    from app.services.incident_service import transition
    try:
        return transition(db, incident_id, payload.status, actor_name(), payload.note)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/incidents/{incident_id}/notes", tags=["incidents"])
def add_note(incident_id: str, payload: NoteIn, db: Session = Depends(get_db)):
    from app.services.incident_service import event, incident_detail
    inc = db.get(IncidentRecord, incident_id)
    if inc is None:
        raise HTTPException(404, "Incident not found.")
    event(db, inc, "note", payload.message, actor_name())
    db.commit()
    return incident_detail(db, incident_id)


@router.post("/incidents/{incident_id}/ticket", tags=["incidents"])
async def create_ticket(incident_id: str, db: Session = Depends(get_db)):
    from app.services.incident_service import event
    from app.services.mcp_capabilities import CapabilityNotBound, invoke_capability
    inc = db.get(IncidentRecord, incident_id)
    if inc is None:
        raise HTTPException(404, "Incident not found.")
    try:
        result = await invoke_capability(db, "tickets.create", {"title": f"[{inc.severity}] {inc.title}", "description": f"{inc.summary}\n\nLeading hypothesis: "
                                         f"{inc.root_cause_hypothesis}", "severity": inc.severity, "labels": ["changeradar", inc.classification or "incident"]})
    except CapabilityNotBound as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, f"Ticket tool failed: {type(exc).__name__}") from exc
    data = result.get("data") or {}
    inc.ticket_ref = data.get("key") or data.get("url") or result.get("text", "")[:200]
    event(db, inc, "ticket", f"Ticket {inc.ticket_ref} created via {result['server']}/{result['tool']}", actor_name())
    db.commit()
    return {"ticket_ref": inc.ticket_ref, "via": f"{result['server']}/{result['tool']}"}


@router.post("/incidents/{incident_id}/postmortem", status_code=201, tags=["incidents"])
def postmortem(incident_id: str, db: Session = Depends(get_db)):
    from app.services.assistant import generate_document
    if db.get(IncidentRecord, incident_id) is None:
        raise HTTPException(404, "Incident not found.")
    return _doc_out(generate_document(db, "incident_postmortem", incident_id=incident_id, actor=actor_name()), full=True)


@router.post("/incidents/remediations/{proposal_id}/decision", tags=["incidents"])
def remediation_decision(proposal_id: str, payload: DecisionIn, db: Session = Depends(get_db)):
    from app.services.incident_service import event, remediation_out
    row = db.get(RemediationProposal, proposal_id)
    if row is None:
        raise HTTPException(404, "Remediation not found.")
    if row.status != "pending_approval":
        raise HTTPException(409, "This remediation already has a decision.")
    row.status = "approved" if payload.decision == "approve" else "rejected"
    row.approved_by, row.approved_at = actor_name(), datetime.now(timezone.utc)
    inc = db.get(IncidentRecord, row.incident_id)
    event(db, inc, "remediation", f"{row.kind} remediation {row.status}" + (f": {payload.comment}" if payload.comment else ""), actor_name())
    db.commit()
    from app.services.incident_service import sync_tasks
    sync_tasks(db, inc)
    return remediation_out(row)


@router.post("/incidents/remediations/{proposal_id}/execute", tags=["incidents"])
def remediation_execute(proposal_id: str, db: Session = Depends(get_db)):
    from app.services.incident_service import execute_remediation
    try:
        return execute_remediation(db, proposal_id, actor_name())
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(409, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(500, f"Execution failed: {type(exc).__name__}: {str(exc)[:300]}") from exc


# =========================================================================== MCP capabilities
class BindingIn(BaseModel):
    capability: str
    server_id: str
    tool_name: str = Field(min_length=1, max_length=200)
    argument_map: dict = Field(default_factory=dict)


@router.get("/mcp/capabilities", tags=["MCP integrations"])
def capabilities(db: Session = Depends(get_db)):
    from app.services.mcp_capabilities import CAPABILITIES
    bindings = {b.capability: b for b in db.scalars(select(MCPToolBinding))}
    servers = {s.id: s.name for s in db.scalars(select(MCPServer))}
    return [{"capability": k, **v, "binding": ({"id": b.id, "server_id": b.server_id, "server": servers.get(b.server_id), "tool_name": b.tool_name,
                                                "argument_map": b.argument_map, "enabled": b.enabled, "last_status": b.last_status,
                                                "last_used_at": b.last_used_at} if (b := bindings.get(k)) else None)} for k, v in CAPABILITIES.items()]


@router.post("/mcp/bindings", status_code=201, tags=["MCP integrations"])
def bind(payload: BindingIn, db: Session = Depends(get_db)):
    from app.services.mcp_capabilities import CAPABILITIES
    if payload.capability not in CAPABILITIES:
        raise HTTPException(422, "Unknown capability.")
    server = db.get(MCPServer, payload.server_id)
    if server is None:
        raise HTTPException(404, "MCP server not found.")
    if payload.tool_name not in (server.allowed_tools or []):
        raise HTTPException(409, f"Allowlist '{payload.tool_name}' on {server.name} before binding it.")
    for old in db.scalars(select(MCPToolBinding).where(MCPToolBinding.capability == payload.capability)):
        db.delete(old)
    row = MCPToolBinding(**payload.model_dump())
    db.add(row); db.commit()
    return {"id": row.id, "capability": row.capability}


@router.delete("/mcp/bindings/{binding_id}", tags=["MCP integrations"])
def unbind(binding_id: str, db: Session = Depends(get_db)):
    row = db.get(MCPToolBinding, binding_id)
    if row is None:
        raise HTTPException(404, "Binding not found.")
    db.delete(row); db.commit()
    return {"deleted": True}


@router.post("/mcp/bindings/{binding_id}/test", tags=["MCP integrations"])
async def test_binding(binding_id: str, db: Session = Depends(get_db)):
    from app.services.mcp_capabilities import invoke_capability
    row = db.get(MCPToolBinding, binding_id)
    if row is None:
        raise HTTPException(404, "Binding not found.")
    samples = {"tickets.create": {"title": "ChangeRadar binding test", "description": "Test ticket from ChangeRadar", "severity": "SEV4", "labels": ["test"]},
               "notifications.send": {"text": "ChangeRadar binding test", "title": "Test", "severity": "info"},
               "observability.query_metrics": {"window_minutes": 15}, "knowledge.search": {"query": "deployment rollback", "limit": 3}}
    try:
        return await invoke_capability(db, row.capability, samples.get(row.capability, {}))
    except Exception as exc:
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc)[:200]}") from exc


# =========================================================================== developer tools
@router.get("/developer-tools/safety", tags=["developer tools"])
def developer_tools_safety():
    """Configuration and scope, without secrets or claims of live verification."""
    from app.core.config import settings
    return {
        "controls": [
            {"name": "Ask prompt screening", "scope": "Ask ChangeRadar and telemetry questions",
             "status": "implemented", "detail": "Targeted pattern checks; not a complete safety classifier."},
            {"name": "Model safety screening", "scope": "Ask requests and retrieved sources",
             "status": "enabled" if settings.ai_guardrail_model_enabled else "disabled",
             "detail": "Role: " + settings.ai_guardrail_model_role + "; uncertain or unavailable checks block processing. Model checks can make mistakes."},
            {"name": "Credential redaction", "scope": "Ask prompts and PR investigation",
             "status": "implemented", "detail": "Recognized credential patterns are redacted; unknown formats can be missed."},
            {"name": "Untrusted source instructions", "scope": "Ask and PR investigation",
             "status": "implemented", "detail": "Prompt instructions and targeted source filtering; not a guarantee against injection."},
            {"name": "Repository file boundaries", "scope": "PR investigator tools",
             "status": "implemented", "detail": "Restricts traversal and selected secret-file paths."},
            {"name": "Evidence checks", "scope": "PR investigation and generated release guidance",
             "status": "implemented", "detail": "Checks selected quotes and claims; does not establish every claim is correct."},
        ],
        "llm_tls_verification": bool(settings.llm_verify_tls),
        "llm_system_trust": bool(settings.llm_use_system_trust),
        "authentication_enabled": bool(settings.auth_enabled),
        "limits": "Control descriptions indicate implementation, not tested effectiveness or compliance.",
    }

# =========================================================================== quality (golden dataset)
class EvalIn(BaseModel):
    suite: str = Field(pattern="^(qa|pr|pr_oracle)$")
    application_id: str | None = None
    dataset: str | None = Field(default=None, max_length=80)
    split: str | None = Field(default=None, pattern="^(dev|holdout)$")
    limit: int | None = Field(default=None, ge=1, le=5000)


class CaseIn(BaseModel):
    suite: str = Field(pattern="^(qa|pr)$")
    case: dict


@router.post("/quality/seed", tags=["quality"])
def quality_seed(dataset: str | None = None, db: Session = Depends(get_db)):
    from app.services.quality_eval import seed
    return seed(db, dataset)


@router.get("/quality/datasets", tags=["quality"])
def quality_datasets(db: Session = Depends(get_db)):
    from app.services.quality_eval import datasets
    return datasets(db)


@router.get("/quality/readiness", tags=["quality"])
def quality_readiness(application_id: str | None = None, dataset: str | None = None, split: str | None = None, db: Session = Depends(get_db)):
    from app.services.quality_eval import qa_readiness
    return qa_readiness(db, application_id, dataset, split)

@router.get("/quality/cases", tags=["quality"])
def quality_cases(suite: str = "qa", dataset: str | None = None, db: Session = Depends(get_db)):
    from app.services.quality_eval import cases
    return cases(db, suite, dataset)


@router.post("/quality/cases", status_code=201, tags=["quality"])
def quality_add(payload: CaseIn, db: Session = Depends(get_db)):
    from app.services.quality_eval import add_case
    case = payload.case
    required = {"qa": ("id", "question", "ground_truth", "required_facts"), "pr": ("id", "repository", "pr", "expected")}[payload.suite]
    missing = [k for k in required if k not in case]
    if missing:
        raise HTTPException(422, f"Case is missing {', '.join(missing)}.")
    return add_case(db, payload.suite, case)


@router.post("/quality/evaluate", tags=["quality"])
def quality_evaluate(payload: EvalIn, db: Session = Depends(get_db)):
    from app.services.quality_eval import cases, evaluate_pr, evaluate_pr_oracle, evaluate_qa, seed
    if payload.suite == "pr_oracle":
        if not payload.application_id:
            raise HTTPException(422, "application_id is required for the oracle suite.")
        return evaluate_pr_oracle(db, payload.application_id)
    if not cases(db, payload.suite, payload.dataset):
        seed(db, payload.dataset)
    if payload.suite == "qa" and not cases(db, "qa", payload.dataset, payload.split):
        raise HTTPException(422, "No cases match the selected dataset and split.")
    if payload.suite == "qa":
        return evaluate_qa(db, payload.application_id, dataset=payload.dataset, split=payload.split, limit=payload.limit)
    return evaluate_pr(db, payload.dataset)


@router.get("/quality/runs", tags=["quality"])
def quality_runs(suite: str = "qa", dataset: str | None = None, application_id: str | None = None, split: str | None = None, db: Session = Depends(get_db)):
    from app.services.quality_eval import history
    return history(db, suite, dataset=dataset, application_id=application_id, case_split=split)


@router.get("/quality/missed-impact", tags=["quality"])
def quality_missed_impact(application_id: str | None = None, db: Session = Depends(get_db)):
    from app.services.quality_eval import missed_impact
    return missed_impact(db, application_id)


# =========================================================================== enterprise connectors
class ConnectorIn(BaseModel):
    kind: str = Field(pattern="^(sap_odata|pega_dx)$")
    base_url: str = Field(min_length=8, max_length=500)
    application_id: str | None = None
    options: dict = Field(default_factory=dict)


@router.post("/enterprise/connectors/test", tags=["enterprise connectors"])
def connector_test(payload: ConnectorIn):
    from app.integrations.enterprise import connector_for
    from app.services.mcp_service import validate_mcp_url
    try:
        validate_mcp_url(payload.base_url)
        return connector_for(payload.kind, payload.base_url, payload.options).test()
    except Exception as exc:
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc)[:300]}") from exc


@router.post("/enterprise/connectors/sync", tags=["enterprise connectors"])
def connector_sync(payload: ConnectorIn, db: Session = Depends(get_db)):
    from app.integrations.enterprise import connector_for
    from app.models.digital_twin import Component
    from app.services.mcp_service import validate_mcp_url
    if not payload.application_id:
        raise HTTPException(422, "application_id is required to import into the Digital Twin.")
    _app_or_404(db, payload.application_id)
    try:
        validate_mcp_url(payload.base_url)
        inv = connector_for(payload.kind, payload.base_url, payload.options).inventory()
    except Exception as exc:
        raise HTTPException(502, f"{type(exc).__name__}: {str(exc)[:300]}") from exc
    created = updated = deps = 0
    for c in inv["components"]:
        row = db.scalar(select(Component).where(Component.application_id == payload.application_id, Component.external_key == c["external_key"]))
        if row is None:
            row = Component(application_id=payload.application_id, external_key=c["external_key"], repository=payload.base_url,
                            name=c["name"], component_type=c["component_type"])
            db.add(row); created += 1
        else:
            updated += 1
        row.technology, row.metadata_json, row.discovery_method, row.confidence = c["technology"], c["metadata"], payload.kind, 0.9
    for d in inv["deployments"]:
        key = f"{payload.kind}:{d['id']}"
        if db.scalar(select(DeploymentRecord).where(DeploymentRecord.application_id == payload.application_id, DeploymentRecord.commit_sha == key)):
            continue
        started = datetime.fromisoformat(d["started_at"].replace("Z", "+00:00")) if d.get("started_at") else datetime.now(timezone.utc)
        finished = datetime.fromisoformat(d["finished_at"].replace("Z", "+00:00")) if d.get("finished_at") else None
        status = "succeeded" if "complete" in (d.get("status") or "").lower() else ("failed" if "fail" in (d.get("status") or "").lower() else "started")
        db.add(DeploymentRecord(application_id=payload.application_id, environment=d["environment"], version=str(d["version"]), commit_sha=key,
                                status=status, deployed_by=d.get("by"), metadata_json={"source": payload.kind, **d}, started_at=started, finished_at=finished))
        deps += 1
    db.commit()
    return {"components_created": created, "components_updated": updated, "deployments_imported": deps, "changes": inv["changes"],
            "validation": "Validated against local simulators only; not against a real SAP/Pega system."}


# =========================================================================== administration
@router.get("/admin/readiness", tags=["administration"])
def readiness(db: Session = Depends(get_db)):
    from app.services.operations_admin import readiness as run
    return run(db)


@router.get("/admin/backups", tags=["administration"])
def backups():
    from app.services.operations_admin import list_backups
    return list_backups()


@router.post("/admin/backups", status_code=201, tags=["administration"])
def backup_now():
    from app.services.operations_admin import create_backup
    return create_backup("manual")


@router.post("/admin/backups/{file_name}/verify", tags=["administration"])
def backup_verify(file_name: str):
    from app.services.operations_admin import verify_backup
    try:
        return verify_backup(file_name)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc


# =========================================================================== command center overview
@router.get("/overview", tags=["overview"])
def command_center(application_id: str, db: Session = Depends(get_db)):
    from app.core.cache import cached
    return cached(("command_center", application_id), lambda: _command_center(application_id, db))


def _command_center(application_id: str, db: Session):
    from app.services.deployment_intel import dora
    from app.services.incident_service import stats
    from app.models.digital_twin import Component
    from app.models.integration import IntegrationConnection
    from app.models.knowledge import KnowledgeDocument
    app = _app_or_404(db, application_id)
    analyses = db.scalars(select(ChangeIntelligenceAnalysis).join(ChangeRecord, ChangeRecord.id == ChangeIntelligenceAnalysis.change_record_id)
                          .where(ChangeRecord.application_id == application_id).order_by(desc(ChangeIntelligenceAnalysis.created_at)).limit(50)).all()
    latest = {}
    for a in analyses:
        latest.setdefault((a.repository, a.external_number), a)
    prs = list(latest.values())
    from app.services.deployment_strategy import build_deployment_plan
    pr_rows = []
    for a in prs[:8]:
        try:
            plan = build_deployment_plan(db, a.id)
            decision, strategy = plan["decision"], plan["strategy"]
        except Exception:
            decision, strategy = None, None
        pr_rows.append({"analysis_id": a.id, "repository": a.repository, "number": a.external_number, "summary": a.summary[:200],
                        "risk_score": a.heuristic_risk_score, "risk_level": a.heuristic_risk_level, "decision": decision, "strategy": strategy,
                        "created_at": a.created_at})
    components = db.scalar(select(func.count()).select_from(Component).where(Component.application_id == application_id)) or 0
    docs = db.scalar(select(func.count()).select_from(KnowledgeDocument)) or 0
    integrations = db.scalar(select(func.count()).select_from(IntegrationConnection)) or 0
    since = datetime.now(timezone.utc) - timedelta(minutes=15)
    receiving = bool(db.scalar(select(func.count()).select_from(TelemetrySignal).where(TelemetrySignal.application_id == application_id,
                                                                                        TelemetrySignal.observed_at >= since)))
    deployments = db.scalar(select(func.count()).select_from(DeploymentRecord).where(DeploymentRecord.application_id == application_id)) or 0
    risks = db.scalar(select(func.count()).select_from(RiskAssessment).where(RiskAssessment.application_id == application_id)) or 0
    runs = db.scalar(select(func.count()).select_from(ReleaseIntelligenceRun).where(ReleaseIntelligenceRun.application_id == application_id)) or 0
    steps = [
        {"key": "connect", "label": "Connect repository", "done": integrations > 0, "href": "/integrations"},
        {"key": "discover", "label": "Discover architecture", "done": components > 0, "href": "/architecture"},
        {"key": "analyze", "label": "Analyse pull requests", "done": bool(prs), "href": "/pull-requests"},
        {"key": "assess", "label": "Assess risk & plan release", "done": risks > 0 or runs > 0, "href": "/pull-requests"},
        {"key": "observe", "label": "Receive telemetry", "done": receiving, "href": "/observability"},
        {"key": "deploy", "label": "Track deployments", "done": deployments > 0, "href": "/deployments"},
        {"key": "learn", "label": "Index knowledge", "done": docs > 0, "href": "/knowledge"},
    ]
    events = db.scalars(select(IncidentEvent).order_by(desc(IncidentEvent.created_at)).limit(6)).all()
    activity = [{"at": a.created_at, "kind": "analysis", "text": f"Analysed {a.repository}#{a.external_number} — {a.heuristic_risk_level} risk"} for a in prs[:5]]
    activity += [{"at": d.started_at, "kind": "deployment", "text": f"Deployed {d.version} to {d.environment} ({d.status}{', ' + d.verdict if d.verdict else ''})"}
                 for d in db.scalars(select(DeploymentRecord).where(DeploymentRecord.application_id == application_id).order_by(desc(DeploymentRecord.started_at)).limit(5))]
    activity += [{"at": e.created_at, "kind": "incident", "text": e.message[:160]} for e in events]
    activity.sort(key=lambda x: x["at"].replace(tzinfo=x["at"].tzinfo or timezone.utc), reverse=True)
    return {"application": {"id": app.id, "name": app.name, "criticality": app.criticality, "technology": app.technology},
            "steps": steps, "next_step": next((s for s in steps if not s["done"]), None), "pull_requests": pr_rows,
            "dora": dora(db, application_id), "incidents": stats(db, application_id), "telemetry_receiving": receiving,
            "counts": {"components": components, "documents": docs, "deployments": deployments, "analyses": len(prs)},
            "activity": activity[:10]}
