"""Smoke test for NetworkX dependency traversal with SQLite persistence.

Run from backend: python scripts/smoke_test_dependency_graph.py
"""
from __future__ import annotations

import tempfile
import sys
from pathlib import Path

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import settings
from app.services import dependency_graph


def main() -> None:
    original_path = settings.graph_database_path
    with tempfile.TemporaryDirectory(prefix="changeradar-graph-") as temp_dir:
        settings.graph_database_path = str(Path(temp_dir) / "smoke.sqlite3")
        try:
            status = dependency_graph.verify_graph_store()
            assert status["status"] == "connected", status

            app_id = "smoke-app"
            repo = "smoke/commerce"
            nodes = [
                {"component_id": "web", "name": "Web", "component_type": "service", "technology": "React", "repository": repo, "path": "web", "confidence": 0.9},
                {"component_id": "orders", "name": "Orders", "component_type": "service", "technology": "Python", "repository": repo, "path": "orders", "confidence": 0.9},
                {"component_id": "payments", "name": "Payments", "component_type": "service", "technology": "Java", "repository": repo, "path": "payments", "confidence": 0.9},
                {"component_id": "ledger", "name": "Ledger", "component_type": "service", "technology": "Python", "repository": repo, "path": "ledger", "confidence": 0.9},
            ]
            edges = [
                {"source_component_id": "web", "target_component_id": "orders", "relationship_type": "DEPENDS_ON", "evidence": "web calls orders", "confidence": 0.9},
                {"source_component_id": "orders", "target_component_id": "payments", "relationship_type": "DEPENDS_ON", "evidence": "orders calls payments", "confidence": 0.8},
                {"source_component_id": "payments", "target_component_id": "ledger", "relationship_type": "DEPENDS_ON", "evidence": "payments writes ledger", "confidence": 0.7},
            ]
            written = dependency_graph.sync_application_graph(app_id, repo, nodes, edges)
            assert written == {"nodes": 4, "edges": 3}, written

            graph = dependency_graph.get_application_graph(app_id)
            assert len(graph["nodes"]) == 4
            assert len(graph["edges"]) == 3

            blast = dependency_graph.get_blast_radius(app_id, ["ledger"], max_depth=5)
            depths = {row["component_id"]: row["depth"] for row in blast["components"]}
            assert depths == {"payments": 1, "orders": 2, "web": 3}, depths
            assert blast["graph_available"] is True

            # Re-sync is idempotent and repository-scoped.
            written_again = dependency_graph.sync_application_graph(app_id, repo, nodes, edges)
            assert written_again == written
            print("NetworkX + SQLite smoke test passed: persistence, graph reads, and 3-hop blast radius.")
        finally:
            dependency_graph.close_graph_store()
            settings.graph_database_path = original_path


if __name__ == "__main__":
    main()
