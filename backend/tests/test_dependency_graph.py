from app.services import dependency_graph


def _nodes(repo="org/shop"):
    return [
        {"component_id": "web", "name": "Web", "component_type": "service", "technology": "React", "repository": repo, "path": "web", "confidence": 0.9},
        {"component_id": "orders", "name": "Orders", "component_type": "service", "technology": "Python", "repository": repo, "path": "orders", "confidence": 0.9},
        {"component_id": "payments", "name": "Payments", "component_type": "service", "technology": "Java", "repository": repo, "path": "payments", "confidence": 0.9},
        {"component_id": "ledger", "name": "Ledger", "component_type": "service", "technology": "Python", "repository": repo, "path": "ledger", "confidence": 0.9},
    ]


def _edges():
    return [
        {"source_component_id": "web", "target_component_id": "orders", "relationship_type": "DEPENDS_ON", "evidence": "web calls orders", "confidence": 0.9},
        {"source_component_id": "orders", "target_component_id": "payments", "relationship_type": "DEPENDS_ON", "evidence": "orders calls payments", "confidence": 0.8},
        {"source_component_id": "payments", "target_component_id": "ledger", "relationship_type": "DEPENDS_ON", "evidence": "payments writes ledger", "confidence": 0.7},
    ]


def test_graph_persists_and_finds_transitive_dependents(tmp_path, monkeypatch):
    monkeypatch.setattr(dependency_graph.settings, "graph_database_path", str(tmp_path / "graph.sqlite3"))
    dependency_graph.initialize_graph_store()
    written = dependency_graph.sync_application_graph("app-1", "org/shop", _nodes(), _edges())
    assert written == {"nodes": 4, "edges": 3}

    graph = dependency_graph.get_application_graph("app-1")
    assert len(graph["nodes"]) == 4
    assert len(graph["edges"]) == 3

    blast = dependency_graph.get_blast_radius("app-1", ["ledger"], max_depth=5)
    assert {row["component_id"]: row["depth"] for row in blast["components"]} == {
        "payments": 1, "orders": 2, "web": 3
    }
    assert blast["graph_available"] is True
    assert next(row for row in blast["components"] if row["component_id"] == "web")["confidence"] == 0.504


def test_sync_is_idempotent_and_repository_scoped(tmp_path, monkeypatch):
    monkeypatch.setattr(dependency_graph.settings, "graph_database_path", str(tmp_path / "graph.sqlite3"))
    dependency_graph.sync_application_graph("app-1", "org/shop", _nodes(), _edges())
    dependency_graph.sync_application_graph("app-1", "org/shop", _nodes(), _edges())

    other_nodes = [{"component_id": "catalog", "name": "Catalog", "repository": "org/catalog", "path": "catalog"}]
    dependency_graph.sync_application_graph("app-1", "org/catalog", other_nodes, [])
    graph = dependency_graph.get_application_graph("app-1")
    assert {node["id"] for node in graph["nodes"]} == {"web", "orders", "payments", "ledger", "catalog"}
    assert len(graph["edges"]) == 3


def test_unknown_component_and_depth_limit_are_safe(tmp_path, monkeypatch):
    monkeypatch.setattr(dependency_graph.settings, "graph_database_path", str(tmp_path / "graph.sqlite3"))
    dependency_graph.sync_application_graph("app-1", "org/shop", _nodes(), _edges())
    missing = dependency_graph.get_blast_radius("app-1", ["missing"])
    assert missing["graph_available"] is False
    shallow = dependency_graph.get_blast_radius("app-1", ["ledger"], max_depth=1)
    assert {row["component_id"] for row in shallow["components"]} == {"payments"}
