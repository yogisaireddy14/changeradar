import re
from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.integrations.factory import build_adapter, provider_configuration
from app.integrations.schemas import IntegrationCreate, IntegrationRead
from app.models.application import Application
from app.models.integration import IntegrationConnection

router = APIRouter(prefix="/integrations", tags=["integrations"])


def _get_connection(connection_id: str, db: Session) -> IntegrationConnection:
    item = db.get(IntegrationConnection, connection_id)
    if not item:
        raise HTTPException(status_code=404, detail="Integration not found")
    if not item.enabled:
        raise HTTPException(status_code=409, detail="Integration is disabled")
    return item


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug[:190] or "discovered-application"


@router.get("/providers")
def list_supported_providers():
    return {
        "providers": provider_configuration(),
        "supported": ["github", "gitlab", "bitbucket", "azure_repos", "local_git"],
        "credential_policy": (
            "Credentials are read from backend environment variables and are "
            "never stored in integration records or returned by this API."
        ),
    }


@router.get("", response_model=list[IntegrationRead])
def list_integrations(db: Session = Depends(get_db)):
    return list(db.scalars(
        select(IntegrationConnection).order_by(IntegrationConnection.created_at.desc())
    ).all())


@router.post("", response_model=IntegrationRead, status_code=status.HTTP_201_CREATED)
def create_integration(payload: IntegrationCreate, db: Session = Depends(get_db)):
    exists = db.scalar(select(IntegrationConnection).where(
        IntegrationConnection.provider == payload.provider,
        IntegrationConnection.name == payload.name,
    ))
    if exists:
        raise HTTPException(status_code=409, detail="An integration with this provider and name already exists")

    configured = provider_configuration()[payload.provider]["configured"]
    item = IntegrationConnection(
        provider=payload.provider,
        name=payload.name,
        base_url=payload.base_url,
        enabled=True,
        status="Configured" if configured else "Missing credentials",
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.post("/{integration_id}/test")
def test_integration(integration_id: str, db: Session = Depends(get_db)):
    item = _get_connection(integration_id, db)
    try:
        result = build_adapter(item.provider, item.base_url).test_connection()
        item.status = "Connected"
        db.commit()
        return {"integration_id": item.id, "status": "Connected", "account": result.get("account")}
    except ValueError as exc:
        item.status = "Missing credentials"
        db.commit()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        item.status = "Authentication failed" if exc.response.status_code in (401, 403) else "Connection failed"
        db.commit()
        raise HTTPException(
            status_code=502,
            detail=f"Provider returned HTTP {exc.response.status_code}. Check credentials and permissions.",
        ) from exc
    except httpx.HTTPError as exc:
        item.status = "Connection failed"
        db.commit()
        raise HTTPException(status_code=502, detail=f"Could not reach provider: {exc}") from exc


@router.get("/{integration_id}/repositories")
def get_repositories(integration_id: str, limit: int = 50, db: Session = Depends(get_db)):
    item = _get_connection(integration_id, db)
    try:
        repositories = build_adapter(item.provider, item.base_url).list_repositories(limit)
        return {"integration_id": item.id, "count": len(repositories), "repositories": [
            repo.model_dump() for repo in repositories
        ]}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Repository discovery failed: {exc}") from exc


@router.post("/{integration_id}/sync")
def sync_repositories(integration_id: str, db: Session = Depends(get_db)):
    """Discover provider repositories and upsert them into the application inventory."""
    item = _get_connection(integration_id, db)
    try:
        repositories = build_adapter(item.provider, item.base_url).list_repositories(100)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Repository synchronization failed: {exc}") from exc

    created, existing = [], []
    for repo in repositories:
        slug = _slugify(repo.full_name)
        application = db.scalar(select(Application).where(Application.slug == slug))
        if application:
            existing.append(application.id)
            continue
        application = Application(
            name=repo.full_name,
            slug=slug,
            technology=repo.primary_language or "Unknown (auto-discovered)",
            environment="Unknown",
            criticality="Medium",
            owner=item.provider.title(),
            description=f"Automatically discovered from {item.provider}: {repo.url}",
        )
        db.add(application)
        db.flush()
        created.append(application.id)

    item.last_sync_at = datetime.now(timezone.utc)
    item.status = "Connected"
    db.commit()
    return {
        "integration_id": item.id,
        "provider": item.provider,
        "repositories_discovered": len(repositories),
        "applications_created": len(created),
        "applications_already_present": len(existing),
        "created_application_ids": created,
    }


@router.get("/{integration_id}/pull-requests/{number}")
def get_pull_request(
    integration_id: str,
    number: int,
    repository: str,
    include_diff: bool = True,
    db: Session = Depends(get_db),
):
    item = _get_connection(integration_id, db)
    try:
        snapshot = build_adapter(item.provider, item.base_url).get_pull_request(
            repository, number, include_diff=include_diff
        )
        from app.integrations.normalizer import normalize_pull_request
        return normalize_pull_request(snapshot)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Provider returned HTTP {exc.response.status_code} while retrieving the PR/MR.",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not retrieve PR/MR: {exc}") from exc


@router.get("/{integration_id}/pull-requests")
def list_pull_requests(
    integration_id: str,
    repository: str,
    state: str = "open",
    limit: int = 50,
    db: Session = Depends(get_db),
):
    """List open PRs/MRs for a selected repository."""
    item = _get_connection(integration_id, db)
    try:
        requests = build_adapter(item.provider, item.base_url).list_pull_requests(
            repository=repository, state=state, limit=min(max(limit, 1), 100)
        )
        return {
            "integration_id": item.id,
            "provider": item.provider,
            "repository": repository,
            "state": state,
            "count": len(requests),
            "pull_requests": [request.model_dump() for request in requests],
        }
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Provider returned HTTP {exc.response.status_code} while listing pull requests / merge requests.",
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Could not list pull requests / merge requests: {exc}") from exc
