"""Generate docs/API_ENTITY_MATRIX.md from the running code (FastAPI routes + SQLAlchemy tables).

    python scripts/generate_api_entity_matrix.py          # write the file
    python scripts/generate_api_entity_matrix.py --check  # exit 1 if the committed file is stale

tests/test_phase1_documentation.py runs the same check so documentation cannot drift from the code.
"""
from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))
TARGET = BACKEND.parent / "docs" / "API_ENTITY_MATRIX.md"

PHASE_BY_PREFIX = [
    ("/api/v1/health", "2"), ("/api/v1/ai", "2"), ("/api/v1/organizations", "2"), ("/api/v1/applications", "2"), ("/api/v1/dashboard", "2"),
    ("/api/v1/changes", "2"), ("/api/v1/models", "2"), ("/api/v1/integrations", "3"), ("/api/v1/webhooks", "3"),
    ("/api/v1/benchmarks", "4"), ("/api/v1/discovery", "5"), ("/api/v1/change-intelligence", "6"),
    ("/api/v1/risk-intelligence", "7"), ("/api/v1/knowledge", "8"), ("/api/v1/release-intelligence", "9"),
    ("/api/v1/mcp", "9"), ("/api/v1/operations", "10"), ("/api/v1/ai-runs", "9"), ("/api/v1/tasks", "11"),
    ("/api/v1/assistant", "10"), ("/api/v1/observability", "10"), ("/api/v1/incidents", "11"), ("/api/v1/lessons", "11"), ("/api/v1/quality", "4"),
    ("/api/v1/overview", "2"), ("/api/v1/auth", "12"), ("/api/v1/audit", "12"), ("/api/v1/admin", "12"), ("/api/v1/enterprise", "12"),
    ("/api/v1/developer-tools", "12"),
]
PHASE_BY_TABLE = {
    "organizations": "2", "applications": "2", "change_records": "2", "integration_connections": "3", "integration_events": "3",
    "golden_dataset_records": "4", "benchmark_runs": "4", "components": "5", "digital_twin_components": "5", "digital_twin_apis": "5", "digital_twin_data_assets": "5",
    "discovery_runs": "5", "change_intelligence_analyses": "6", "risk_assessments": "7", "knowledge_documents": "8",
    "knowledge_chunks": "8", "knowledge_evaluation_runs": "8", "mcp_servers": "9", "release_intelligence_runs": "9",
    "deployment_records": "10", "users": "12", "api_tokens": "12", "audit_log": "12", "mcp_tool_bindings": "9",
    "observability_sources": "10", "generated_documents": "10", "incident_events": "11", "telemetry_signals": "10", "incident_records": "10", "remediation_proposals": "10", "ai_runs": "9", "tasks": "11", "release_outcome_records": "8", "learned_lessons": "11",
    "cosmos_telemetry_processed": "10", "cosmos_telemetry_checkpoints": "10",
}


def phase_for(path: str) -> str:
    if path == "/":
        return "2"
    return next((p for prefix, p in PHASE_BY_PREFIX if path.startswith(prefix)), "-")


def render() -> str:
    from fastapi.routing import APIRoute

    from app.db.base import Base
    from app.db.session import import_all_models
    from app.main import app

    import_all_models()
    routes = sorted(((",".join(sorted(r.methods - {"HEAD"})), r.path, (r.tags or ["-"])[0], phase_for(r.path))
                     for r in app.routes if isinstance(r, APIRoute)), key=lambda x: (x[3].zfill(2), x[1], x[0]))
    lines = ["# ChangeRadar API and entity matrix", "",
             "Generated from the code by `backend/scripts/generate_api_entity_matrix.py`. Do not edit by hand;",
             "`tests/test_phase1_documentation.py` fails when this file is out of date.", "",
             f"## HTTP API ({len(routes)} operations)", "", "| Phase | Method | Path | Tag |", "|---|---|---|---|"]
    lines += [f"| {ph} | {m} | `{p}` | {t} |" for m, p, t, ph in routes]
    tables = sorted(Base.metadata.sorted_tables, key=lambda t: (PHASE_BY_TABLE.get(t.name, "-").zfill(2), t.name))
    lines += ["", f"## Relational entities ({len(tables)} tables, managed by Alembic)", "", "| Phase | Table | Columns |", "|---|---|---|"]
    for t in tables:
        lines.append(f"| {PHASE_BY_TABLE.get(t.name, '-')} | `{t.name}` | {', '.join(c.name for c in t.columns)} |")
    lines += ["", "## Graph store (NetworkX + SQLite, `GRAPH_DATABASE_PATH`)", "",
              "| Table | Purpose |", "|---|---|",
              "| `graph_components` | Digital Twin nodes per application |",
              "| `graph_dependencies` | Static/documented dependency edges (replaced on re-discovery) |",
              "| `graph_runtime_observations` | Runtime-verified service calls derived from OTLP traces (kept across re-discovery) |",
              "", "## LangGraph checkpoints (`LANGGRAPH_CHECKPOINT_PATH`)", "",
              "SqliteSaver tables `checkpoints` and `writes`, one thread per release-intelligence run.", ""]
    return "\n".join(lines)


if __name__ == "__main__":
    content = render()
    if "--check" in sys.argv:
        current = TARGET.read_text(encoding="utf-8") if TARGET.exists() else ""
        if current != content:
            print(f"{TARGET} is stale; run scripts/generate_api_entity_matrix.py")
            sys.exit(1)
        print("API/entity matrix is up to date")
    else:
        TARGET.write_text(content, encoding="utf-8")
        print(f"wrote {TARGET}")
