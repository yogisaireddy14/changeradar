from datetime import datetime, timezone
from uuid import uuid4
from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base
from app.core.tenancy import TenantScoped

def utcnow():
    return datetime.now(timezone.utc)

class MCPServer(TenantScoped, Base):
    __tablename__ = "mcp_servers"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    url: Mapped[str] = mapped_column(String(1000), nullable=False)
    enabled: Mapped[bool] = mapped_column(default=True, nullable=False)
    allowed_tools: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    headers_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_status: Mapped[str] = mapped_column(String(40), default="Not tested", nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

class DeploymentRecord(TenantScoped, Base):
    __tablename__ = "deployment_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    repository: Mapped[str | None] = mapped_column(String(300), nullable=True)
    environment: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[str] = mapped_column(String(200), nullable=False)
    commit_sha: Mapped[str | None] = mapped_column(String(80), nullable=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="started")
    deployed_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Phase 10 deployment intelligence
    change_analysis_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    strategy: Mapped[str | None] = mapped_column(String(40), nullable=True)
    verdict: Mapped[str | None] = mapped_column(String(30), nullable=True)
    verdict_details: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False, server_default="{}")

class TelemetrySignal(TenantScoped, Base):
    __tablename__ = "telemetry_signals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    deployment_id: Mapped[str | None] = mapped_column(ForeignKey("deployment_records.id", ondelete="SET NULL"), nullable=True, index=True)
    service: Mapped[str] = mapped_column(String(200), nullable=False, index=True)
    signal_type: Mapped[str] = mapped_column(String(40), nullable=False)  # metric, log, trace, alert
    severity: Mapped[str] = mapped_column(String(30), default="info", nullable=False)
    metric_name: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    metric_value: Mapped[float | None] = mapped_column(Float, nullable=True)
    message: Mapped[str] = mapped_column(Text, default="", nullable=False)
    attributes: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

class IncidentRecord(TenantScoped, Base):
    __tablename__ = "incident_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    severity: Mapped[str] = mapped_column(String(30), nullable=False, default="medium")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="open")
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    root_cause_hypothesis: Mapped[str] = mapped_column(Text, default="", nullable=False)
    impacted_components: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    evidence: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    source_signal_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    # Phase 11 incident management
    classification: Mapped[str | None] = mapped_column(String(60), nullable=True)
    owner: Mapped[str | None] = mapped_column(String(254), nullable=True)
    deployment_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    change_analysis_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    hypotheses: Mapped[list] = mapped_column(JSON, default=list, nullable=False, server_default="[]")
    ticket_ref: Mapped[str | None] = mapped_column(String(300), nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    mitigated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

class RemediationProposal(TenantScoped, Base):
    __tablename__ = "remediation_proposals"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    incident_id: Mapped[str] = mapped_column(ForeignKey("incident_records.id", ondelete="CASCADE"), index=True)
    proposal: Mapped[str] = mapped_column(Text, nullable=False)
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending_approval", nullable=False)
    approved_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    # Phase 11: typed remediation with generated patch/test and corrective branch
    kind: Mapped[str] = mapped_column(String(30), default="manual", nullable=False, server_default="manual")
    target: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False, server_default="{}")
    patch_diff: Mapped[str | None] = mapped_column(Text, nullable=True)
    test_code: Mapped[str | None] = mapped_column(Text, nullable=True)
    branch_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    execution_result: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False, server_default="{}")


class ReleaseIntelligenceRun(TenantScoped, Base):
    __tablename__ = "release_intelligence_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    change_analysis_id: Mapped[str] = mapped_column(ForeignKey("change_intelligence_analyses.id", ondelete="CASCADE"), index=True)
    application_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    # running | awaiting_approval | approved | rejected | changes_requested | failed | interrupted
    status: Mapped[str] = mapped_column(String(30), default="completed", nullable=False)
    specialist_results: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    overall_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    recommendations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    limitations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    # Durable LangGraph execution (checkpoint thread) and human approval.
    thread_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    mode: Mapped[str] = mapped_column(String(40), default="llm", nullable=False, server_default="llm")
    completed_specialists: Mapped[list] = mapped_column(JSON, default=list, nullable=False, server_default="[]")
    mean_specialist_confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    decision: Mapped[str | None] = mapped_column(String(30), nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String(160), nullable=True)
    decision_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=True)
