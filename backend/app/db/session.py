from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.db.base import Base

if settings.database_url.startswith("sqlite:///"):
    db_path = settings.database_url.removeprefix("sqlite:///")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
_pool = {} if settings.database_url.startswith("sqlite:///:memory:") or settings.database_url == "sqlite://" else {
    "pool_size": settings.db_pool_size, "max_overflow": settings.db_max_overflow, "pool_timeout": 30}
engine = create_engine(settings.database_url, connect_args=connect_args, pool_pre_ping=True, **_pool)

if settings.database_url.startswith("sqlite"):
    from sqlalchemy import event

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):
        # WAL lets screens keep reading while an analysis writes; busy_timeout makes a second writer wait instead of
        # failing at once with "database is locked" (which surfaced as HTTP 500 on unrelated screens).
        cursor = dbapi_connection.cursor()
        try:
            if not settings.database_url.startswith("sqlite:///:memory:") and settings.database_url != "sqlite://":
                cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA busy_timeout=30000")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def import_all_models() -> None:
    """Register every ORM model on Base.metadata (used by create_all and Alembic)."""
    from app.models.application import Application, ChangeRecord  # noqa: F401
    from app.models.cosmos_telemetry import CosmosTelemetryProcessed, CosmosTelemetryCheckpoint  # noqa: F401
    from app.models.organization import Organization  # noqa: F401
    from app.models.integration import IntegrationConnection, IntegrationEvent  # noqa: F401
    from app.models.benchmark import GoldenDatasetRecord, BenchmarkRun  # noqa: F401
    from app.models.digital_twin import Component, DiscoveredAPI, DiscoveredDataAsset, DiscoveryRun  # noqa: F401
    from app.models.change_intelligence import ChangeIntelligenceAnalysis  # noqa: F401
    from app.models.risk_assessment import RiskAssessment  # noqa: F401
    from app.models.knowledge import KnowledgeDocument, KnowledgeChunk  # noqa: F401
    from app.models.knowledge_evaluation import KnowledgeEvaluationRun  # noqa: F401
    from app.models.phase9_10 import MCPServer, DeploymentRecord, TelemetrySignal, IncidentRecord, RemediationProposal, ReleaseIntelligenceRun  # noqa: F401
    from app.models.phase10_12 import User, ApiToken, AuditLog, MCPToolBinding, ObservabilitySource, GeneratedDocument, IncidentEvent, AIRun, Task, ReleaseOutcomeRecord, LearnedLesson  # noqa: F401


def create_db_and_tables():
    """Bring the database schema to the latest Alembic revision."""
    from app.db.migrations import upgrade_database
    upgrade_database()
