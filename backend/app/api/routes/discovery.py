import httpx

from app.core.errors import UpstreamError, upstream_message
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.core.config import settings
from app.models.application import Application
from app.models.digital_twin import Component, DiscoveryRun
from app.models.integration import IntegrationConnection
from app.schemas.intelligence import RepositoryDiscoveryRequest, ComponentRead, DiscoveryRunRead
from app.services.discovery_service import build_digital_twin, discover_repository

router = APIRouter(prefix="/discovery", tags=["application discovery and digital twin"])


@router.post("/repositories", response_model=DiscoveryRunRead)
def discover_repository_endpoint(payload: RepositoryDiscoveryRequest, db: Session = Depends(get_db)):
    integration = db.get(IntegrationConnection, payload.integration_id)
    if not integration or not integration.enabled:
        raise HTTPException(status_code=404, detail="Enabled integration not found")
    if not db.get(Application, payload.application_id):
        raise HTTPException(status_code=404, detail="Application not found")
    try:
        return discover_repository(
            db,
            application_id=payload.application_id,
            provider=integration.provider,
            repository=payload.repository,
            base_url=integration.base_url or {"github": settings.github_api_url, "local_git": settings.local_git_roots}.get(integration.provider, settings.gitlab_base_url),
            branch=payload.branch,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except UpstreamError:
        db.rollback()
        raise
    except httpx.HTTPStatusError as exc:
        db.rollback()
        up = upstream_message(exc, {"github": "GitHub", "gitlab": "GitLab", "bitbucket": "Bitbucket", "azure_repos": "Azure DevOps"}.get(integration.provider, "The source-control provider"))
        raise HTTPException(status_code=up.status_code, detail=f"{up} (during discovery)") from exc
    except httpx.HTTPError as exc:
        db.rollback()
        raise HTTPException(status_code=502, detail=f"Repository discovery could not reach provider: {exc}") from exc


@router.get("/applications/{application_id}/digital-twin")
def get_digital_twin(application_id: str, db: Session = Depends(get_db)):
    if not db.get(Application, application_id):
        raise HTTPException(status_code=404, detail="Application not found")
    return build_digital_twin(db, application_id)


@router.get("/applications/{application_id}/components", response_model=list[ComponentRead])
def list_components(application_id: str, db: Session = Depends(get_db)):
    if not db.get(Application, application_id):
        raise HTTPException(status_code=404, detail="Application not found")
    return list(db.scalars(select(Component).where(Component.application_id == application_id).order_by(Component.name)).all())


@router.get("/applications/{application_id}/runs", response_model=list[DiscoveryRunRead])
def list_discovery_runs(application_id: str, db: Session = Depends(get_db)):
    if not db.get(Application, application_id):
        raise HTTPException(status_code=404, detail="Application not found")
    return list(db.scalars(select(DiscoveryRun).where(DiscoveryRun.application_id == application_id).order_by(DiscoveryRun.created_at.desc())).all())


@router.get("/applications/{application_id}/dependency-graph")
def get_dependency_graph(application_id: str, db: Session = Depends(get_db)):
    if not db.get(Application, application_id):
        raise HTTPException(status_code=404, detail="Application not found")
    try:
        from app.services.dependency_graph import get_application_graph
        return get_application_graph(application_id)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Dependency graph unavailable: {type(exc).__name__}: {exc}") from exc


@router.post("/applications/{application_id}/runtime-topology/refresh")
def refresh_runtime_topology(application_id: str, db: Session = Depends(get_db)):
    """Derive runtime-verified service calls from ingested trace spans (OTLP) and update the graph."""
    from app.models.application import Application
    from app.services.runtime_topology import derive_runtime_topology
    if not db.get(Application, application_id):
        raise HTTPException(status_code=404, detail="Application not found")
    return derive_runtime_topology(db, application_id)


@router.get("/applications/{application_id}/runtime-topology")
def get_runtime_topology(application_id: str):
    from app.services.runtime_topology import runtime_report
    return runtime_report(application_id)
