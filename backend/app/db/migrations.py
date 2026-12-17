"""Alembic-managed schema upgrades (SQLite locally; PostgreSQL-compatible).

* New database: ``alembic upgrade head``.
* Database created by an earlier build with ``create_all`` (no alembic_version table):
  missing tables are created, the baseline revision is stamped, then later revisions apply.
  Existing data is never dropped.
"""
from __future__ import annotations

from pathlib import Path

from sqlalchemy import inspect

BASELINE_REVISION = "0001"
BACKEND_DIR = Path(__file__).resolve().parents[2]


def alembic_config(connection=None):
    from alembic.config import Config

    from app.core.config import settings

    cfg = Config(str(BACKEND_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    cfg.set_main_option("sqlalchemy.url", settings.database_url)
    cfg.attributes["configure_logger"] = False
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def _adopt_legacy(engine) -> None:
    """Pre-migration databases: create any missing baseline tables exactly as revision 0001 defines them
    (built in a scratch in-memory database and reflected), then stamp the baseline so later revisions apply."""
    from alembic import command
    from sqlalchemy import MetaData, create_engine
    from sqlalchemy.pool import StaticPool

    scratch = create_engine("sqlite://", poolclass=StaticPool)
    with scratch.begin() as connection:
        command.upgrade(alembic_config(connection), BASELINE_REVISION)
    baseline = MetaData()
    baseline.reflect(scratch)
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table in baseline.sorted_tables:
            if table.name != "alembic_version" and not inspector.has_table(table.name):
                table.create(connection)
        command.stamp(alembic_config(connection), BASELINE_REVISION)
    scratch.dispose()


def upgrade_database(engine=None) -> str:
    from alembic import command
    from alembic.runtime.migration import MigrationContext

    from app.db.session import engine as default_engine

    engine = engine or default_engine
    inspector = inspect(engine)
    if not inspector.has_table("alembic_version") and inspector.has_table("applications"):
        _adopt_legacy(engine)
    with engine.begin() as connection:
        command.upgrade(alembic_config(connection), "head")
    with engine.connect() as connection:
        return MigrationContext.configure(connection).get_current_revision() or ""
