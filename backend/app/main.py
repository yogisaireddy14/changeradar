from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.db.session import create_db_and_tables
from app.api.routes.health import router as health_router
from app.api.routes.organizations import router as organizations_router
from app.api.routes.knowledge import router as knowledge_router
from app.api.routes.applications import router as applications_router
from app.api.routes.changes import router as changes_router
from app.api.routes.dashboard import router as dashboard_router
from app.api.routes.models import router as models_router
from app.api.routes.integrations import router as integrations_router
from app.api.routes.webhooks import router as webhooks_router
from app.api.routes.benchmarks import router as benchmarks_router
from app.api.routes.discovery import router as discovery_router
from app.api.routes.change_intelligence import router as change_intelligence_router
from app.api.routes.risk_intelligence import router as risk_intelligence_router
from app.api.routes.mcp import router as mcp_router
from app.api.routes.operations import router as operations_router
from app.api.routes.release_intelligence import router as release_intelligence_router
from app.api.routes.auth import router as auth_router
from app.api.routes.intelligence_ops import router as intelligence_ops_router
from app.api.routes.work import router as work_router
from app.services.ai_runs import track_ai_run
from app.core.middleware import HardeningMiddleware
from app.core.security import authenticate
from app.core.tenancy import TenantIsolationError, system_context


@asynccontextmanager
async def lifespan(app: FastAPI):
    create_db_and_tables()
    from app.services.vector_store import get_vector_collection
    get_vector_collection()
    from app.services.dependency_graph import initialize_graph_store, close_graph_store
    initialize_graph_store()  # Create/validate SQLite graph schema at startup.
    from app.db.session import SessionLocal
    from app.api.routes.release_intelligence import recover_interrupted_runs
    from app.api.routes.auth import bootstrap_admin_from_env
    with SessionLocal() as db, system_context():
        recover_interrupted_runs(db)
        bootstrap_admin_from_env(db)
    detector = None
    if settings.incident_auto_detect_minutes > 0:
        import asyncio
        import logging

        async def _detect_loop():
            from app.services.incident_service import auto_detect_all
            while True:
                await asyncio.sleep(settings.incident_auto_detect_minutes * 60)
                try:
                    out = await asyncio.to_thread(auto_detect_all, settings.incident_detect_window_minutes)
                    if any(v.get("opened") or v.get("error") for v in out.values()):
                        logging.getLogger("changeradar.incidents").warning("incident detection: %s", out)
                except Exception:
                    logging.getLogger("changeradar.incidents").exception("incident detection failed")
        detector = asyncio.create_task(_detect_loop())
    grafana_worker = None
    if settings.grafana_sync_seconds > 0:
        import asyncio
        from app.services.grafana_cloud import sync_all

        async def _grafana_loop():
            while True:
                try:
                    await asyncio.to_thread(sync_all)
                except Exception:
                    # Credentials and response bodies must never enter background logs.
                    import logging
                    logging.getLogger("changeradar.grafana").warning("Grafana Cloud sync failed; check source status.")
                await asyncio.sleep(max(15, settings.grafana_sync_seconds))

        grafana_worker = asyncio.create_task(_grafana_loop())
    cosmos_worker = None
    if settings.cosmos_telemetry_enabled:
        import asyncio
        from app.services.cosmos_telemetry import run as consume_cosmos_telemetry
        cosmos_worker = asyncio.create_task(consume_cosmos_telemetry())
    try:
        yield
    finally:
        if detector:
            detector.cancel()
        if grafana_worker:
            grafana_worker.cancel()
        if cosmos_worker:
            cosmos_worker.cancel()
        close_graph_store()


app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)
import logging as _logging  # noqa: E402
import sys as _sys  # noqa: E402

if _sys.platform == "win32" and not _sys.flags.utf8_mode:
    _logging.getLogger("changeradar").warning(
        "Python is not in UTF-8 mode on Windows. ChangeRadar reads and writes UTF-8 explicitly, but third-party code may not: "
        "start the API with `set PYTHONUTF8=1` (cmd) or `$env:PYTHONUTF8=1` (PowerShell), or `python -X utf8 -m uvicorn ...`.")

from app.core.errors import CatchErrorsMiddleware  # noqa: E402

app.add_middleware(CatchErrorsMiddleware)
app.add_middleware(HardeningMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.frontend_origin, "http://127.0.0.1:3000"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

for router in (
    health_router, organizations_router, knowledge_router,
    applications_router, changes_router, dashboard_router, models_router,
    integrations_router, webhooks_router, benchmarks_router, discovery_router,
    change_intelligence_router, risk_intelligence_router, mcp_router, operations_router, release_intelligence_router,
    auth_router, intelligence_ops_router, work_router,
):
    app.include_router(router, prefix="/api/v1", dependencies=[Depends(authenticate), Depends(track_ai_run)])


from app.core.errors import UpstreamError, unhandled_error_handler, upstream_error_handler  # noqa: E402

app.add_exception_handler(UpstreamError, upstream_error_handler)
app.add_exception_handler(Exception, unhandled_error_handler)


@app.exception_handler(TenantIsolationError)
async def _tenant_violation(request: Request, exc: TenantIsolationError):
    return JSONResponse({"detail": str(exc)}, status_code=403)


@app.get("/")
def root():
    return {"name": settings.app_name, "status": "running", "docs": "/docs"}
