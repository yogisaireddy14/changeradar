import hashlib
import hmac
import json
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.integrations.normalizer import build_change_description
from app.models.application import Application, ChangeRecord
from app.models.integration import IntegrationEvent
from app.services.risk_engine import calculate_change_risk

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def _verify_github_signature(body: bytes, signature: str | None):
    secret = settings.github_webhook_secret
    if not secret:
        raise HTTPException(status_code=503, detail="GITHUB_WEBHOOK_SECRET is not configured")
    if not signature or not signature.startswith("sha256="):
        raise HTTPException(status_code=401, detail="Missing or invalid GitHub signature")
    expected = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=401, detail="GitHub webhook signature verification failed")


def _verify_gitlab_token(token: str | None):
    secret = settings.gitlab_webhook_secret
    if not secret:
        raise HTTPException(status_code=503, detail="GITLAB_WEBHOOK_SECRET is not configured")
    if not token or not hmac.compare_digest(secret, token):
        raise HTTPException(status_code=401, detail="GitLab webhook token verification failed")


def _persist_change(
    provider: str,
    delivery_id: str,
    event_type: str,
    repository: str | None,
    external_url: str | None,
    payload: dict,
    title: str,
    description: str,
    db: Session,
):
    existing = db.scalar(select(IntegrationEvent).where(
        IntegrationEvent.delivery_id == delivery_id
    ))
    if existing:
        return existing, True

    event = IntegrationEvent(
        provider=provider,
        delivery_id=delivery_id,
        event_type=event_type,
        repository=repository,
        external_url=external_url,
        payload=payload,
        processing_status="received",
    )
    db.add(event)
    db.flush()

    app_id = None
    if repository:
        slug = "".join(ch.lower() if ch.isalnum() else "-" for ch in repository).strip("-")
        while "--" in slug:
            slug = slug.replace("--", "-")
        app = db.scalar(select(Application).where(Application.slug == slug))
        if not app:
            app = Application(
                name=repository,
                slug=slug[:190] or f"discovered-{uuid4().hex[:8]}",
                technology="Unknown (auto-discovered)",
                environment="Unknown",
                criticality="Medium",
                owner=provider.title(),
                description=f"Automatically discovered from {provider} webhook.",
            )
            db.add(app)
            db.flush()
        app_id = app.id

    criticality = "Medium"
    if app_id:
        app = db.get(Application, app_id)
        criticality = app.criticality if app else "Medium"
    score, level = calculate_change_risk(title, description, "Code change", criticality)
    change = ChangeRecord(
        title=title[:240],
        application_id=app_id,
        change_type="Pull Request" if provider == "github" else "Merge Request",
        description=description,
        risk_score=score,
        risk_level=level,
        status="Imported",
    )
    db.add(change)
    db.flush()
    event.processing_status = "imported"
    event.change_record_id = change.id
    db.commit()
    db.refresh(event)
    return event, False


@router.post("/github", status_code=status.HTTP_202_ACCEPTED)
async def github_webhook(
    request: Request,
    db: Session = Depends(get_db),
    x_github_event: str | None = Header(default=None),
    x_github_delivery: str | None = Header(default=None),
    x_hub_signature_256: str | None = Header(default=None),
):
    body = await request.body()
    _verify_github_signature(body, x_hub_signature_256)
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Webhook body must be valid JSON") from exc

    if x_github_event != "pull_request":
        return {"accepted": True, "message": f"Ignored event type: {x_github_event}"}

    action = payload.get("action", "")
    if action not in {"opened", "reopened", "synchronize", "ready_for_review"}:
        return {"accepted": True, "message": f"Ignored pull request action: {action}"}

    pr = payload.get("pull_request") or {}
    repo = (payload.get("repository") or {}).get("full_name")
    if not pr or not repo:
        raise HTTPException(status_code=400, detail="Webhook is missing repository or pull_request data")

    delivery = x_github_delivery or hashlib.sha256(body).hexdigest()
    title = pr.get("title") or "GitHub pull request"
    description = "\n".join([
        f"Imported from GitHub pull request: {pr.get('html_url', '')}",
        f"Repository: {repo}",
        f"Author: {(pr.get('user') or {}).get('login', 'unknown')}",
        f"Branch: {(pr.get('head') or {}).get('ref', '')} -> {(pr.get('base') or {}).get('ref', '')}",
        pr.get("body") or "No description supplied.",
        "Full code diff can be retrieved through the integration pull-request endpoint.",
    ])
    event, duplicate = _persist_change(
        "github", delivery, f"pull_request.{action}", repo,
        pr.get("html_url"), payload, title, description, db,
    )
    return {
        "accepted": True,
        "duplicate": duplicate,
        "event_id": event.id,
        "change_record_id": event.change_record_id,
        "message": "Pull request event imported." if not duplicate else "Duplicate delivery ignored.",
    }


@router.post("/gitlab", status_code=status.HTTP_202_ACCEPTED)
async def gitlab_webhook(
    request: Request,
    db: Session = Depends(get_db),
    x_gitlab_token: str | None = Header(default=None),
    x_gitlab_event: str | None = Header(default=None),
    x_gitlab_event_uuid: str | None = Header(default=None),
):
    _verify_gitlab_token(x_gitlab_token)
    body = await request.body()
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="Webhook body must be valid JSON") from exc

    if x_gitlab_event != "Merge Request Hook":
        return {"accepted": True, "message": f"Ignored event type: {x_gitlab_event}"}

    attrs = payload.get("object_attributes") or {}
    action = attrs.get("action") or attrs.get("state")
    if action not in {"open", "update", "reopen", "approved", "approval"}:
        return {"accepted": True, "message": f"Ignored merge request action: {action}"}

    project = payload.get("project") or {}
    repo = project.get("path_with_namespace")
    if not repo:
        raise HTTPException(status_code=400, detail="Webhook is missing project.path_with_namespace")

    delivery = x_gitlab_event_uuid or hashlib.sha256(body).hexdigest()
    title = attrs.get("title") or "GitLab merge request"
    description = "\n".join([
        f"Imported from GitLab merge request: {attrs.get('url', '')}",
        f"Repository: {repo}",
        f"Author: {(payload.get('user') or {}).get('username', 'unknown')}",
        f"Branch: {attrs.get('source_branch', '')} -> {attrs.get('target_branch', '')}",
        attrs.get("description") or "No description supplied.",
        "Full code diff can be retrieved through the integration pull-request endpoint.",
    ])
    event, duplicate = _persist_change(
        "gitlab", delivery, f"merge_request.{action}", repo,
        attrs.get("url"), payload, title, description, db,
    )
    return {
        "accepted": True,
        "duplicate": duplicate,
        "event_id": event.id,
        "change_record_id": event.change_record_id,
        "message": "Merge request event imported." if not duplicate else "Duplicate delivery ignored.",
    }
