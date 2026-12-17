"""Phase 1/2 documentation and schema acceptance checks (machine-verified)."""
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"


def test_api_entity_matrix_matches_code():
    result = subprocess.run([sys.executable, str(BACKEND / "scripts" / "generate_api_entity_matrix.py"), "--check"],
                            cwd=str(BACKEND), capture_output=True, text=True)
    assert result.returncode == 0, result.stdout + result.stderr


def test_every_route_and_table_is_assigned_to_a_phase():
    text = (ROOT / "docs" / "API_ENTITY_MATRIX.md").read_text()
    unassigned = [line for line in text.splitlines() if line.startswith("| - |")]
    assert not unassigned, unassigned


def test_phase01_specification_covers_required_sections():
    spec = (ROOT / "PHASE_01.md").read_text(encoding="utf-8")
    for heading in ("Functional Requirements", "Non-Functional Requirements", "Canonical Application Model",
                    "Risk Intelligence Design", "Golden Dataset and Evaluation Architecture", "Universal Application Adapter Framework"):
        assert re.search(rf"^#+ .*{re.escape(heading)}", spec, re.M), heading


def test_markdown_links_resolve():
    broken = []
    for doc in [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]:
        if not doc.exists():
            continue
        for target in re.findall(r"\]\(([^)#:]+)(?:#[^)]*)?\)", doc.read_text(encoding="utf-8")):
            if not (doc.parent / target).exists():
                broken.append(f"{doc.name} -> {target}")
    assert not broken, broken


def test_alembic_migrations_build_the_full_schema(tmp_path):
    from sqlalchemy import create_engine, inspect

    from app.db.base import Base
    from app.db.migrations import upgrade_database
    from app.db.session import import_all_models

    engine = create_engine(f"sqlite:///{tmp_path / 'fresh.db'}")
    revision = upgrade_database(engine)
    import_all_models()
    insp = inspect(engine)
    for table in Base.metadata.sorted_tables:
        assert insp.has_table(table.name), table.name
        assert {c.name for c in table.columns} <= {c["name"] for c in insp.get_columns(table.name)}, table.name
    assert revision == "0007"


def test_legacy_create_all_database_is_adopted_without_data_loss(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    from app.db.migrations import upgrade_database

    engine = create_engine(f"sqlite:///{tmp_path / 'legacy.db'}")
    with engine.begin() as conn:  # schema as created by the pre-migration build (create_all), with one row
        conn.execute(text("CREATE TABLE applications (id VARCHAR(36) PRIMARY KEY, name VARCHAR(180) NOT NULL, slug VARCHAR(200) NOT NULL, "
                          "technology VARCHAR(120) NOT NULL, environment VARCHAR(80) NOT NULL, criticality VARCHAR(40) NOT NULL, "
                          "owner VARCHAR(160) NOT NULL, description TEXT, created_at DATETIME NOT NULL)"))
        conn.execute(text("INSERT INTO applications VALUES ('a1','Shop','shop','Java','Production','High','team',NULL,'2026-12-01')"))
        conn.execute(text("CREATE TABLE release_intelligence_runs (id VARCHAR(36) PRIMARY KEY, change_analysis_id VARCHAR(36) NOT NULL, "
                          "application_id VARCHAR(36), status VARCHAR(30) NOT NULL, specialist_results JSON NOT NULL, overall_summary TEXT NOT NULL, "
                          "recommendations JSON NOT NULL, limitations JSON NOT NULL, created_at DATETIME NOT NULL)"))
    assert upgrade_database(engine) == "0007"
    cols = {c["name"] for c in inspect(engine).get_columns("release_intelligence_runs")}
    assert {"thread_id", "decision", "decided_by", "completed_specialists"} <= cols
    with engine.connect() as conn:
        assert conn.execute(text("SELECT name FROM applications WHERE id='a1'")).scalar() == "Shop"


def test_task_dedupe_migration_keeps_the_latest_existing_row(tmp_path):
    from alembic import command
    from sqlalchemy import create_engine, inspect, select
    from sqlalchemy.orm import Session

    from app.db.migrations import alembic_config, upgrade_database
    from app.models.phase10_12 import Task

    url = f"sqlite:///{tmp_path / 'duplicate-tasks.db'}"
    cfg = alembic_config()
    cfg.set_main_option("sqlalchemy.url", url)
    command.upgrade(cfg, "0005")
    engine = create_engine(url)
    older = Task(id="older-task", title="Older", detail="", source_kind="release_plan", priority="P1", status="todo",
                 dedupe_key="plan:repo#104:blocker:one", created_by="ChangeRadar")
    latest = Task(id="latest-task", title="Latest", detail="", source_kind="release_plan", priority="P1", status="todo",
                  dedupe_key="plan:repo#104:blocker:one", created_by="ChangeRadar")
    with Session(engine) as db:
        db.add_all([older, latest])
        db.flush()
        older.updated_at = older.created_at
        latest.updated_at = latest.created_at.replace(year=older.created_at.year + 1)
        db.commit()

    assert upgrade_database(engine) == "0007"
    with Session(engine) as db:
        rows = db.scalars(select(Task).where(Task.dedupe_key == "plan:repo#104:blocker:one")).all()
        assert [(row.id, row.title) for row in rows] == [("latest-task", "Latest")]
    index = next(item for item in inspect(engine).get_indexes("tasks") if item["name"] == "ix_tasks_dedupe_key")
    assert index["unique"]
