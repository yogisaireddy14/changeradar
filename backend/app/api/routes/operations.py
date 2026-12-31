from datetime import datetime, timezone, timedelta
from hashlib import sha256
from statistics import mean, pstdev, median
from threading import Lock
from fastapi import APIRouter, Depends, HTTPException, Header, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field
from sqlalchemy import select, desc, func
from sqlalchemy.orm import Session
from app.db.session import get_db
from app.core.config import settings
from app.models.application import Application
from app.models.phase9_10 import DeploymentRecord, TelemetrySignal, IncidentRecord, RemediationProposal
from app.services.dependency_graph import get_application_graph, get_blast_radius

router = APIRouter(prefix="/operations", tags=["deployment and observability"])

# SQLite has one writer. Keep ingestion batches from contending with each
# other within this process; other writers still use SQLite's busy timeout.
_sqlite_telemetry_lock = Lock()

def _utc(value):
    if value is None: return datetime.now(timezone.utc)
    if value.tzinfo is None: return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)

class DeploymentIn(BaseModel):
    application_id: str
    repository: str | None = None
    environment: str = Field(min_length=1, max_length=80)
    version: str = Field(min_length=1, max_length=200)
    commit_sha: str | None = None
    status: str = "started"
    deployed_by: str | None = None
    metadata: dict = Field(default_factory=dict)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    change_analysis_id: str | None = None
    pr_number: int | None = None
    strategy: str | None = Field(default=None, max_length=40)

class SignalIn(BaseModel):
    application_id: str
    deployment_id: str | None = None
    service: str = Field(min_length=1, max_length=200)
    signal_type: str = Field(pattern="^(metric|log|trace|alert)$")
    severity: str = Field(default="info", pattern="^(debug|info|warning|error|critical)$")
    metric_name: str | None = None
    metric_value: float | None = None
    message: str = ""
    attributes: dict = Field(default_factory=dict)
    observed_at: datetime | None = None

class SignalBatch(BaseModel):
    signals: list[SignalIn] = Field(min_length=1, max_length=500)

class RemediationIn(BaseModel):
    proposal: str = Field(min_length=5, max_length=10000)
    rationale: str = Field(min_length=5, max_length=10000)

class ApprovalIn(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    approved_by: str = Field(min_length=2, max_length=160)

def _resolve_analysis(db, analysis_id, repository, pr_number):
    """Link a deployment to the PR analysis it ships (explicit id, or repository + PR number)."""
    from app.models.change_intelligence import ChangeIntelligenceAnalysis
    if analysis_id:
        return analysis_id if db.get(ChangeIntelligenceAnalysis, analysis_id) else None
    if repository and pr_number:
        row = db.scalar(select(ChangeIntelligenceAnalysis).where(ChangeIntelligenceAnalysis.repository == repository,
                        ChangeIntelligenceAnalysis.external_number == pr_number).order_by(desc(ChangeIntelligenceAnalysis.created_at)))
        return row.id if row else None
    return None

@router.post("/deployments", status_code=201)
def record_deployment(payload: DeploymentIn, db: Session = Depends(get_db)):
    if not db.get(Application, payload.application_id):
        raise HTTPException(404, "Application not found.")
    row = DeploymentRecord(application_id=payload.application_id, repository=payload.repository,
        environment=payload.environment, version=payload.version, commit_sha=payload.commit_sha,
        status=payload.status, deployed_by=payload.deployed_by, metadata_json=payload.metadata,
        started_at=_utc(payload.started_at), finished_at=_utc(payload.finished_at) if payload.finished_at else None,
        change_analysis_id=_resolve_analysis(db, payload.change_analysis_id, payload.repository, payload.pr_number), strategy=payload.strategy)
    db.add(row); db.commit(); db.refresh(row)
    return {"id": row.id, "application_id": row.application_id, "environment": row.environment, "change_analysis_id": row.change_analysis_id,
            "version": row.version, "status": row.status, "started_at": row.started_at, "finished_at": row.finished_at}

@router.get("/deployments")
def list_deployments(application_id: str, limit: int = 50, db: Session = Depends(get_db)):
    rows = db.scalars(select(DeploymentRecord).where(DeploymentRecord.application_id == application_id)
        .order_by(desc(DeploymentRecord.started_at)).limit(max(1, min(limit, 200)))).all()
    return [{"id": r.id, "environment": r.environment, "version": r.version, "commit_sha": r.commit_sha,
             "status": r.status, "repository": r.repository, "started_at": r.started_at, "finished_at": r.finished_at,
             "strategy": r.strategy, "verdict": r.verdict, "change_analysis_id": r.change_analysis_id,
             "source": (r.metadata_json or {}).get("provider") or (r.metadata_json or {}).get("source") or "manual"} for r in rows]

@router.post("/telemetry/ingest", status_code=202)
def ingest_signals(payload: SignalBatch, db: Session = Depends(get_db)):
    if db.get_bind().dialect.name == "sqlite":
        with _sqlite_telemetry_lock:
            return _ingest_signals(payload, db)
    return _ingest_signals(payload, db)


def _ingest_signals(payload: SignalBatch, db: Session, *, commit: bool = True):
    if len(payload.signals) > settings.telemetry_max_batch_size:
        raise HTTPException(413, f"Telemetry batch exceeds configured limit ({settings.telemetry_max_batch_size}).")
    inserted, anomalous, anomaly_rows = [], [], []
    for item in payload.signals:
        if not db.get(Application, item.application_id):
            raise HTTPException(404, f"Application not found: {item.application_id}")
        if item.deployment_id and not db.get(DeploymentRecord, item.deployment_id):
            raise HTTPException(404, f"Deployment not found: {item.deployment_id}")
        observed = _utc(item.observed_at)
        fingerprint = sha256(f"{item.application_id}|{item.service}|{item.signal_type}|{item.metric_name}|{item.message[:300]}".encode()).hexdigest()
        anomaly = False
        anomaly_detail = None
        if item.metric_name and item.metric_value is not None:
            history = db.scalars(select(TelemetrySignal.metric_value).where(
                TelemetrySignal.application_id == item.application_id,
                TelemetrySignal.service == item.service,
                TelemetrySignal.metric_name == item.metric_name,
                TelemetrySignal.metric_value.is_not(None)
            ).order_by(desc(TelemetrySignal.observed_at)).limit(50)).all()
            values = [float(v) for v in history if v is not None]
            if len(values) >= settings.telemetry_baseline_min_samples:
                from app.services.anomaly_detection import robust_anomaly
                anomaly_detail = robust_anomaly(
                    values, float(item.metric_value),
                    threshold=settings.telemetry_anomaly_zscore,
                    min_samples=settings.telemetry_baseline_min_samples,
                )
                anomaly = anomaly_detail["anomalous"]
        severity = "warning" if anomaly and item.severity.lower() == "info" else item.severity
        row = TelemetrySignal(application_id=item.application_id, deployment_id=item.deployment_id,
            service=item.service, signal_type=item.signal_type, severity=severity,
            metric_name=item.metric_name, metric_value=item.metric_value, message=item.message,
            attributes=item.attributes, fingerprint=fingerprint, observed_at=observed)
        db.add(row); db.flush()
        inserted.append(row.id)
        if anomaly:
            anomaly_item = {"signal_id": row.id, "service": item.service, "metric_name": item.metric_name,
                            "value": item.metric_value, "severity": severity,
                            "reason": "Metric deviated from its robust rolling baseline.",
                            "detection": anomaly_detail}
            anomalous.append(anomaly_item)
            anomaly_rows.append((row, anomaly_item))
    # Automatically open/update an incident for detected anomalies so the
    # monitoring loop does not depend on an operator manually pressing Investigate.
    incidents_created = []
    grouped = {}
    for signal, anomaly_item in anomaly_rows:
        grouped.setdefault(signal.service, []).append((signal, anomaly_item))
    for service, group in grouped.items():
        title = f"Telemetry anomaly: {service}"
        incident = db.scalar(select(IncidentRecord).where(
            IncidentRecord.application_id == group[0][0].application_id,
            IncidentRecord.title == title,
            IncidentRecord.status.in_(["open", "investigating"]),
        ).order_by(desc(IncidentRecord.last_seen_at)).limit(1))
        evidence = [{
            "type": "anomaly", "signal_id": signal.id, "service": signal.service,
            "metric_name": signal.metric_name, "metric_value": signal.metric_value,
            "severity": signal.severity, "detection": detail.get("detection"),
            "message": signal.message[:500],
        } for signal, detail in group]
        source_ids = [signal.id for signal, _ in group]
        first_seen = min(signal.observed_at for signal, _ in group)
        last_seen = max(signal.observed_at for signal, _ in group)
        severity = "high" if any((item.get("detection") or {}).get("score", 0) >= 6 for _, item in group) else "medium"
        if incident:
            incident.evidence = (incident.evidence or []) + evidence
            incident.source_signal_ids = sorted(set((incident.source_signal_ids or []) + source_ids))
            incident.last_seen_at = max(incident.last_seen_at, last_seen)
            if severity == "high":
                incident.severity = "high"
            incident.summary = f"Automatically correlated {len(incident.source_signal_ids)} anomaly signal(s) for {service}."
            incidents_created.append({"incident_id": incident.id, "updated": True})
        else:
            incident = IncidentRecord(
                application_id=group[0][0].application_id,
                title=title, severity=severity, status="open",
                summary=f"Automatically detected {len(group)} anomalous telemetry signal(s) for {service}.",
                root_cause_hypothesis="A telemetry metric deviated from its robust rolling baseline. Correlation with a deployment is required before assigning causality.",
                impacted_components=[], evidence=evidence, source_signal_ids=source_ids,
                first_seen_at=first_seen, last_seen_at=last_seen,
            )
            db.add(incident)
            db.flush()
            incidents_created.append({"incident_id": incident.id, "updated": False})
    if commit:
        db.commit()
    return {"accepted": len(inserted), "signal_ids": inserted, "anomalies": anomalous,
            "incidents_created": incidents_created}


def _ingest_otlp_batches(signals: list[SignalIn], db: Session, cosmos_item_id: str | None = None):
    """Process all OTLP signals atomically, including batches larger than the API limit."""
    batch_size = min(settings.telemetry_max_batch_size, 500)
    if batch_size < 1:
        raise RuntimeError("telemetry_max_batch_size must be at least 1")
    result = {"accepted": 0, "signal_ids": [], "anomalies": [], "incidents_created": []}

    def ingest():
        try:
            if cosmos_item_id:
                from app.models.cosmos_telemetry import CosmosTelemetryProcessed
                if db.get(CosmosTelemetryProcessed, cosmos_item_id):
                    return result
                db.add(CosmosTelemetryProcessed(id=cosmos_item_id))
                db.flush()
            for offset in range(0, len(signals), batch_size):
                batch = SignalBatch(signals=signals[offset:offset + batch_size])
                part = _ingest_signals(batch, db, commit=False)
                result["accepted"] += part["accepted"]
                for key in ("signal_ids", "anomalies", "incidents_created"):
                    result[key].extend(part[key])
            db.commit()
        except Exception:
            db.rollback()
            raise
        return result

    if db.get_bind().dialect.name == "sqlite":
        with _sqlite_telemetry_lock:
            return ingest()
    return ingest()



class DeploymentWebhookIn(BaseModel):
    application_id: str
    repository: str | None = None
    environment: str
    version: str
    commit_sha: str | None = None
    status: str
    deployed_by: str | None = None
    provider: str = "generic"
    pipeline_id: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    metadata: dict = Field(default_factory=dict)
    change_analysis_id: str | None = None
    pr_number: int | None = None
    strategy: str | None = Field(default=None, max_length=40)


@router.post("/webhooks/deployment", status_code=202)
def deployment_webhook(payload: DeploymentWebhookIn, request: Request,
                       x_changeradar_secret: str | None = Header(default=None),
                       db: Session = Depends(get_db)):
    """CI/CD deployment events. Authenticated by an ingestion API token (Authorization: Bearer crk_…) or by the
    shared X-ChangeRadar-Secret header (CICD_WEBHOOK_SECRET)."""
    if getattr(request.state, "principal", None) is None:
        secret = settings.cicd_webhook_secret
        if not secret:
            raise HTTPException(503, "CICD_WEBHOOK_SECRET is not configured and no API token was supplied.")
        import hmac
        if not x_changeradar_secret or not hmac.compare_digest(secret, x_changeradar_secret):
            raise HTTPException(401, "Invalid deployment webhook secret.")
    if not db.get(Application, payload.application_id):
        raise HTTPException(404, "Application not found.")
    row = DeploymentRecord(
        application_id=payload.application_id, repository=payload.repository,
        environment=payload.environment, version=payload.version,
        commit_sha=payload.commit_sha, status=payload.status,
        deployed_by=payload.deployed_by,
        metadata_json={**payload.metadata, "provider": payload.provider, "pipeline_id": payload.pipeline_id},
        change_analysis_id=_resolve_analysis(db, payload.change_analysis_id, payload.repository, payload.pr_number), strategy=payload.strategy,
        started_at=_utc(payload.started_at),
        finished_at=_utc(payload.finished_at) if payload.finished_at else None,
    )
    db.add(row); db.commit(); db.refresh(row)
    return {"accepted": True, "deployment_id": row.id, "provider": payload.provider,
            "status": row.status}


def _otlp_attributes(attributes: list[dict]) -> dict:
    result = {}
    for item in attributes or []:
        key = item.get("key")
        value = item.get("value") or {}
        if not key:
            continue
        result[key] = next((value[k] for k in ("stringValue", "intValue", "doubleValue", "boolValue")
                            if k in value), value)
    return result


def _otlp_time(nanos):
    if not nanos:
        return datetime.now(timezone.utc)
    try:
        return datetime.fromtimestamp(int(nanos) / 1_000_000_000, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return datetime.now(timezone.utc)


@router.post("/otlp/v1/metrics", status_code=202)
async def ingest_otlp_metrics(request: Request, application_id: str | None = None,
                              db: Session = Depends(get_db)):
    """Accept OTLP/HTTP JSON metrics from an OpenTelemetry Collector."""
    payload = await request.json()
    signals = []
    for resource_metric in payload.get("resourceMetrics", []):
        resource = _otlp_attributes((resource_metric.get("resource") or {}).get("attributes", []))
        app_id = resource.get("changeradar.application_id", application_id)
        if not app_id:
            raise HTTPException(422, "Set changeradar.application_id as an OTLP resource attribute or supply application_id query parameter.")
        service = resource.get("service.name", "unknown-service")
        for scope in resource_metric.get("scopeMetrics", []):
            for metric in scope.get("metrics", []):
                name = metric.get("name", "unknown_metric")
                data = metric.get("gauge") or metric.get("sum") or metric.get("histogram") or {}
                for point in data.get("dataPoints", []):
                    value = point.get("asDouble", point.get("asInt"))
                    attrs = _otlp_attributes(point.get("attributes", []))
                    values = [(str(name), value)] if value is not None else []
                    if metric.get("histogram"):
                        values.extend((f"{name}.{suffix}", point[suffix]) for suffix in ("count", "sum") if suffix in point)
                    for metric_name, metric_value in values:
                        signals.append(SignalIn(
                            application_id=app_id, service=str(service),
                            signal_type="metric", metric_name=metric_name,
                            metric_value=float(metric_value), attributes=attrs,
                            observed_at=_otlp_time(point.get("timeUnixNano")),
                        ))
    if not signals:
        return {"accepted": 0, "message": "No numeric OTLP metric data points found."}
    return await run_in_threadpool(_ingest_otlp_batches, signals, db, getattr(request, "cosmos_item_id", None))


@router.post("/otlp/v1/logs", status_code=202)
async def ingest_otlp_logs(request: Request, application_id: str | None = None,
                           db: Session = Depends(get_db)):
    """Accept OTLP/HTTP JSON logs from an OpenTelemetry Collector."""
    payload = await request.json()
    signals = []
    for resource_logs in payload.get("resourceLogs", []):
        resource = _otlp_attributes((resource_logs.get("resource") or {}).get("attributes", []))
        app_id = resource.get("changeradar.application_id", application_id)
        if not app_id:
            raise HTTPException(422, "Set changeradar.application_id as an OTLP resource attribute or supply application_id query parameter.")
        service = resource.get("service.name", "unknown-service")
        for scope in resource_logs.get("scopeLogs", []):
            for record in scope.get("logRecords", []):
                severity_number = int(record.get("severityNumber") or 0)
                severity = "critical" if severity_number >= 21 else "error" if severity_number >= 17 else "warning" if severity_number >= 13 else "info"
                body = record.get("body") or {}
                message = body.get("stringValue", str(body))
                signals.append(SignalIn(
                    application_id=app_id, service=str(service), signal_type="log",
                    severity=severity, message=message[:4000],
                    attributes=_otlp_attributes(record.get("attributes", [])),
                    observed_at=_otlp_time(record.get("timeUnixNano")),
                ))
    if not signals:
        return {"accepted": 0, "message": "No OTLP log records found."}
    return await run_in_threadpool(_ingest_otlp_batches, signals, db, getattr(request, "cosmos_item_id", None))


@router.post("/otlp/v1/traces", status_code=202)
async def ingest_otlp_traces(request: Request, application_id: str | None = None,
                             db: Session = Depends(get_db)):
    """Accept OTLP/HTTP JSON spans and retain span identity as trace attributes."""
    payload = await request.json()
    signals = []
    for resource_spans in payload.get("resourceSpans", []):
        resource = _otlp_attributes((resource_spans.get("resource") or {}).get("attributes", []))
        app_id = resource.get("changeradar.application_id", application_id)
        if not app_id:
            raise HTTPException(422, "Set changeradar.application_id as an OTLP resource attribute or supply application_id query parameter.")
        service = resource.get("service.name", "unknown-service")
        for scope in resource_spans.get("scopeSpans", []):
            for span in scope.get("spans", []):
                status_code = (span.get("status") or {}).get("code", 0)
                severity = "error" if status_code == 2 else "info"
                try:
                    duration_ms = round((int(span.get("endTimeUnixNano") or 0) - int(span.get("startTimeUnixNano") or 0)) / 1e6, 3)
                except (TypeError, ValueError):
                    duration_ms = None
                signals.append(SignalIn(
                    application_id=app_id, service=str(service), signal_type="trace",
                    severity=severity, message=f"Span {span.get('name', 'unnamed')} ({span.get('traceId', '')}/{span.get('spanId', '')})",
                    attributes={"trace_id": span.get("traceId"), "span_id": span.get("spanId"),
                                "parent_span_id": span.get("parentSpanId"), "span.kind": span.get("kind"),
                                "duration_ms": duration_ms if duration_ms is not None and duration_ms >= 0 else None,
                                **_otlp_attributes(span.get("attributes", []))},
                    observed_at=_otlp_time(span.get("startTimeUnixNano")),
                ))
    if not signals:
        return {"accepted": 0, "message": "No OTLP spans found."}
    return await run_in_threadpool(_ingest_otlp_batches, signals, db, getattr(request, "cosmos_item_id", None))


@router.get("/telemetry")
def query_telemetry(application_id: str, limit: int = 100, db: Session = Depends(get_db)):
    rows = db.scalars(select(TelemetrySignal).where(TelemetrySignal.application_id == application_id)
        .order_by(desc(TelemetrySignal.observed_at)).limit(max(1, min(limit, 500)))).all()
    return [{"id": r.id, "service": r.service, "signal_type": r.signal_type, "severity": r.severity,
             "metric_name": r.metric_name, "metric_value": r.metric_value, "message": r.message,
             "observed_at": r.observed_at, "deployment_id": r.deployment_id} for r in rows]

@router.get("/incidents")
def list_incidents(application_id: str, limit: int = 50, db: Session = Depends(get_db)):
    rows = db.scalars(select(IncidentRecord).where(IncidentRecord.application_id == application_id)
        .order_by(desc(IncidentRecord.last_seen_at)).limit(max(1, min(limit, 200)))).all()
    return [{"id": r.id, "title": r.title, "severity": r.severity, "status": r.status,
             "summary": r.summary, "root_cause_hypothesis": r.root_cause_hypothesis,
             "impacted_components": r.impacted_components, "evidence": r.evidence,
             "first_seen_at": r.first_seen_at, "last_seen_at": r.last_seen_at} for r in rows]

@router.post("/incidents/investigate", status_code=201)
def investigate_incident(application_id: str, window_minutes: int = 60, db: Session = Depends(get_db)):
    app = db.get(Application, application_id)
    if not app: raise HTTPException(404, "Application not found.")
    since = datetime.now(timezone.utc) - timedelta(minutes=max(5, min(window_minutes, 1440)))
    signals = db.scalars(select(TelemetrySignal).where(
        TelemetrySignal.application_id == application_id,
        TelemetrySignal.observed_at >= since,
        TelemetrySignal.severity.in_(["critical", "error", "warning"])
    ).order_by(desc(TelemetrySignal.observed_at)).limit(200)).all()
    if not signals:
        return {"created": False, "message": "No warning/error/critical telemetry signals in the selected window."}
    services = sorted({s.service for s in signals})
    deployments = db.scalars(select(DeploymentRecord).where(
        DeploymentRecord.application_id == application_id,
        DeploymentRecord.started_at >= since
    ).order_by(desc(DeploymentRecord.started_at)).limit(20)).all()
    graph = get_application_graph(application_id)
    name_to_id = {n["name"].lower(): n["id"] for n in graph["nodes"]}
    impacted = []
    for service in services:
        cid = name_to_id.get(service.lower())
        if cid:
            blast = get_blast_radius(application_id, [cid])
            impacted.extend(blast.get("components", []))
    unique_impacted = {x["component_id"]: x for x in impacted}
    failed = [d for d in deployments if d.status.lower() in {"failed", "failure", "rolled_back"}]
    evidence = [{"type": "telemetry", "signal_id": s.id, "service": s.service, "severity": s.severity,
                 "message": s.message[:500], "metric_name": s.metric_name, "metric_value": s.metric_value} for s in signals[:50]]
    evidence.extend({"type": "deployment", "deployment_id": d.id, "environment": d.environment,
                     "version": d.version, "status": d.status} for d in deployments[:10])
    severity = "critical" if any(s.severity == "critical" for s in signals) else ("high" if failed or any(s.severity == "error" for s in signals) else "medium")
    title = f"Operational incident affecting {', '.join(services[:3])}"
    hypothesis = ("A failed or rolled-back deployment occurred in the investigation window." if failed
                  else "Correlated warning/error telemetry was observed. Root cause is unconfirmed; inspect recent changes and traces.")
    row = IncidentRecord(application_id=application_id, title=title, severity=severity,
        summary=f"{len(signals)} elevated telemetry signals across {len(services)} service(s) in the last {window_minutes} minutes.",
        root_cause_hypothesis=hypothesis, impacted_components=list(unique_impacted.values()),
        evidence=evidence, source_signal_ids=[s.id for s in signals],
        first_seen_at=min(s.observed_at for s in signals), last_seen_at=max(s.observed_at for s in signals))
    db.add(row); db.commit(); db.refresh(row)
    return {"created": True, "incident_id": row.id, "severity": row.severity,
            "impacted_components": row.impacted_components, "evidence_count": len(evidence),
            "root_cause_hypothesis": row.root_cause_hypothesis}

@router.post("/incidents/{incident_id}/ai-investigate")
def ai_investigate_incident(incident_id: str, db: Session = Depends(get_db)):
    incident = db.get(IncidentRecord, incident_id)
    if not incident:
        raise HTTPException(404, "Incident not found.")
    # Rules rank the hypotheses against the evidence; the model (when available) explains them. Without a model the
    # rule-based investigation still runs, so the button always works.
    from app.core.security import actor_name
    from app.services.incident_service import investigate
    detail = investigate(db, incident_id, actor=actor_name())
    ai = next((e for e in reversed(detail.get("evidence") or []) if isinstance(e, dict) and e.get("type") == "ai_explanation"), None)
    return {"incident_id": incident.id, "root_cause_hypothesis": detail.get("root_cause_hypothesis"), "summary": detail.get("summary"),
            "mode": "ai_explained" if ai else "rules_only", "model": ai.get("model") if ai else None,
            "note": ai.get("note") if ai else "No model available: rule-based investigation only.", "incident": detail}

@router.get("/incidents/{incident_id}/remediations")
def list_remediations(incident_id: str, db: Session = Depends(get_db)):
    rows = db.scalars(select(RemediationProposal).where(RemediationProposal.incident_id == incident_id)
        .order_by(desc(RemediationProposal.created_at))).all()
    return [{"id": r.id, "proposal": r.proposal, "rationale": r.rationale, "status": r.status,
             "approved_by": r.approved_by, "approved_at": r.approved_at} for r in rows]

@router.post("/incidents/{incident_id}/remediations", status_code=201)
def propose_remediation(incident_id: str, payload: RemediationIn, db: Session = Depends(get_db)):
    if not db.get(IncidentRecord, incident_id): raise HTTPException(404, "Incident not found.")
    row = RemediationProposal(incident_id=incident_id, proposal=payload.proposal, rationale=payload.rationale)
    db.add(row); db.commit(); db.refresh(row)
    return {"id": row.id, "incident_id": row.incident_id, "proposal": row.proposal,
            "rationale": row.rationale, "status": row.status, "execution_enabled": False}

@router.post("/remediations/{proposal_id}/decision")
def decide_remediation(proposal_id: str, payload: ApprovalIn, db: Session = Depends(get_db)):
    row = db.get(RemediationProposal, proposal_id)
    if not row: raise HTTPException(404, "Remediation proposal not found.")
    if row.status != "pending_approval": raise HTTPException(409, "This proposal already has a decision.")
    row.status = "approved" if payload.decision == "approve" else "rejected"
    row.approved_by = payload.approved_by
    row.approved_at = datetime.now(timezone.utc)
    db.commit()
    return {"id": row.id, "status": row.status, "approved_by": row.approved_by,
            "execution_enabled": False, "message": "Approval is recorded only; no production action is executed."}


@router.get("/prometheus", include_in_schema=True)
def prometheus_metrics(db: Session = Depends(get_db)):
    """Prometheus text exposition for ChangeRadar's own operational counters."""
    deployment_count = db.scalar(select(func.count()).select_from(DeploymentRecord)) or 0
    telemetry_count = db.scalar(select(func.count()).select_from(TelemetrySignal)) or 0
    incident_count = db.scalar(select(func.count()).select_from(IncidentRecord)) or 0
    active_incidents = db.scalar(select(func.count()).select_from(IncidentRecord).where(
        IncidentRecord.status.in_(["open", "investigating"])
    )) or 0
    body = "\\n".join([
        "# HELP changeradar_deployments_total Deployment records stored by ChangeRadar",
        "# TYPE changeradar_deployments_total gauge",
        f"changeradar_deployments_total {deployment_count}",
        "# HELP changeradar_telemetry_signals_total Telemetry signals ingested by ChangeRadar",
        "# TYPE changeradar_telemetry_signals_total gauge",
        f"changeradar_telemetry_signals_total {telemetry_count}",
        "# HELP changeradar_incidents_total Incident records stored by ChangeRadar",
        "# TYPE changeradar_incidents_total gauge",
        f"changeradar_incidents_total {incident_count}",
        "# HELP changeradar_active_incidents Active incidents in ChangeRadar",
        "# TYPE changeradar_active_incidents gauge",
        f"changeradar_active_incidents {active_incidents}",
        "",
    ])
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")
