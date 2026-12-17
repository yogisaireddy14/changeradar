"""NetworkX graph algorithms with SQLite persistence for ChangeRadar.

NetworkX is the in-process graph/algorithm layer. SQLite is the persistent
source of truth for graph nodes and edges. No native graph engine, database
server, Java runtime, Docker daemon, or third-party DLL is required.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import networkx as nx

from app.core.config import settings

_LOCK = threading.RLock()


def _database_path() -> Path:
    path = Path(settings.graph_database_path).expanduser()
    if not path.is_absolute():
        path = (Path.cwd() / path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    connection = sqlite3.connect(str(_database_path()), timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_graph_store() -> None:
    """Create the persistent graph schema if it does not already exist."""
    with _LOCK, _connect() as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS graph_components (
                application_id TEXT NOT NULL,
                component_id TEXT NOT NULL,
                name TEXT NOT NULL,
                component_type TEXT NOT NULL,
                technology TEXT NOT NULL,
                repository TEXT NOT NULL,
                path TEXT NOT NULL,
                confidence REAL NOT NULL DEFAULT 0,
                discovery_method TEXT NOT NULL DEFAULT 'repository_static_analysis',
                PRIMARY KEY (application_id, component_id)
            );
            CREATE TABLE IF NOT EXISTS graph_dependencies (
                application_id TEXT NOT NULL,
                repository TEXT NOT NULL,
                source_component_id TEXT NOT NULL,
                target_component_id TEXT NOT NULL,
                relationship_type TEXT NOT NULL DEFAULT 'DEPENDS_ON',
                evidence TEXT NOT NULL DEFAULT '',
                confidence REAL NOT NULL DEFAULT 0,
                discovery_method TEXT NOT NULL DEFAULT 'static_reference',
                PRIMARY KEY (application_id, repository, source_component_id, target_component_id),
                FOREIGN KEY (application_id, source_component_id)
                    REFERENCES graph_components(application_id, component_id) ON DELETE CASCADE,
                FOREIGN KEY (application_id, target_component_id)
                    REFERENCES graph_components(application_id, component_id) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS idx_graph_components_application
                ON graph_components(application_id);
            CREATE INDEX IF NOT EXISTS idx_graph_components_repository
                ON graph_components(application_id, repository);
            CREATE INDEX IF NOT EXISTS idx_graph_dependencies_application
                ON graph_dependencies(application_id);
            CREATE INDEX IF NOT EXISTS idx_graph_dependencies_target
                ON graph_dependencies(application_id, target_component_id);
            -- Runtime evidence is kept separately so repository re-discovery never erases it.
            CREATE TABLE IF NOT EXISTS graph_runtime_observations (
                application_id TEXT NOT NULL,
                source_component_id TEXT NOT NULL,
                target_component_id TEXT NOT NULL,
                observation_count INTEGER NOT NULL DEFAULT 0,
                error_count INTEGER NOT NULL DEFAULT 0,
                routes TEXT NOT NULL DEFAULT '[]',
                sample_trace_id TEXT NOT NULL DEFAULT '',
                first_seen TEXT NOT NULL,
                last_seen TEXT NOT NULL,
                PRIMARY KEY (application_id, source_component_id, target_component_id)
            );
            """
        )


def verify_graph_store() -> dict:
    initialize_graph_store()
    with _LOCK, _connect() as connection:
        components = connection.execute("SELECT COUNT(*) FROM graph_components").fetchone()[0]
        edges = connection.execute("SELECT COUNT(*) FROM graph_dependencies").fetchone()[0]
    return {
        "status": "connected",
        "provider": "NetworkX + SQLite",
        "database_path": str(_database_path()),
        "mode": "embedded",
        "components": int(components),
        "dependencies": int(edges),
    }


def sync_application_graph(application_id: str, repository: str, nodes: list[dict], edges: list[dict]) -> dict:
    """Upsert nodes and replace edges/nodes owned by one repository atomically."""
    app_id, repo = str(application_id), str(repository)
    normalized_nodes: dict[str, dict[str, Any]] = {}
    for row in nodes:
        component_id = str(row["component_id"])
        normalized_nodes[component_id] = {
            "application_id": app_id,
            "component_id": component_id,
            "name": str(row.get("name") or component_id),
            "component_type": str(row.get("component_type") or "unknown"),
            "technology": str(row.get("technology") or "Unknown"),
            "repository": str(row.get("repository") or repo),
            "path": str(row.get("path") or "."),
            "confidence": float(row.get("confidence", 0.0)),
            "discovery_method": str(row.get("discovery_method") or "repository_static_analysis"),
        }

    normalized_edges: dict[tuple[str, str], dict[str, Any]] = {}
    for row in edges:
        relationship = row.get("relationship_type", "DEPENDS_ON")
        if relationship not in ("DEPENDS_ON", "CONSUMES_EVENT"):  # CONSUMES_EVENT: consumer → producer of an integration event
            continue
        source_id, target_id = str(row["source_component_id"]), str(row["target_component_id"])
        normalized_edges[(source_id, target_id)] = {
            "application_id": app_id,
            "repository": repo,
            "source_component_id": source_id,
            "target_component_id": target_id,
            "relationship_type": relationship,
            "evidence": str(row.get("evidence") or ""),
            "confidence": float(row.get("confidence", 0.0)),
            "discovery_method": str(row.get("discovery_method") or "static_reference"),
        }

    initialize_graph_store()
    with _LOCK, _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        for row in normalized_nodes.values():
            connection.execute(
                """INSERT INTO graph_components (
                    application_id, component_id, name, component_type, technology,
                    repository, path, confidence, discovery_method
                ) VALUES (
                    :application_id, :component_id, :name, :component_type, :technology,
                    :repository, :path, :confidence, :discovery_method
                ) ON CONFLICT(application_id, component_id) DO UPDATE SET
                    name=excluded.name, component_type=excluded.component_type,
                    technology=excluded.technology, repository=excluded.repository,
                    path=excluded.path, confidence=excluded.confidence,
                    discovery_method=excluded.discovery_method""",
                row,
            )

        connection.execute(
            "DELETE FROM graph_dependencies WHERE application_id=? AND repository=?",
            (app_id, repo),
        )
        current_ids = list(normalized_nodes)
        if current_ids:
            placeholders = ",".join("?" for _ in current_ids)
            connection.execute(
                f"DELETE FROM graph_components WHERE application_id=? AND repository=? AND component_id NOT IN ({placeholders})",
                [app_id, repo, *current_ids],
            )
        else:
            connection.execute(
                "DELETE FROM graph_components WHERE application_id=? AND repository=?",
                (app_id, repo),
            )

        inserted_edges = 0
        for row in normalized_edges.values():
            source_exists = connection.execute(
                "SELECT 1 FROM graph_components WHERE application_id=? AND component_id=?",
                (app_id, row["source_component_id"]),
            ).fetchone()
            target_exists = connection.execute(
                "SELECT 1 FROM graph_components WHERE application_id=? AND component_id=?",
                (app_id, row["target_component_id"]),
            ).fetchone()
            if not source_exists or not target_exists:
                continue
            connection.execute(
                """INSERT INTO graph_dependencies (
                    application_id, repository, source_component_id, target_component_id,
                    relationship_type, evidence, confidence, discovery_method
                ) VALUES (
                    :application_id, :repository, :source_component_id, :target_component_id,
                    :relationship_type, :evidence, :confidence, :discovery_method
                )""",
                row,
            )
            inserted_edges += 1

        node_count = connection.execute(
            "SELECT COUNT(*) FROM graph_components WHERE application_id=? AND repository=?",
            (app_id, repo),
        ).fetchone()[0]
        connection.commit()
    return {"nodes": int(node_count), "edges": inserted_edges}


def _load_application_graph(application_id: str) -> tuple[nx.DiGraph, list[dict], list[dict]]:
    initialize_graph_store()
    app_id = str(application_id)
    with _LOCK, _connect() as connection:
        node_rows = connection.execute(
            """SELECT component_id, name, component_type, technology, repository,
                      path, confidence, discovery_method
               FROM graph_components WHERE application_id=?
               ORDER BY component_type, name""",
            (app_id,),
        ).fetchall()
        edge_rows = connection.execute(
            """SELECT source_component_id, target_component_id, relationship_type,
                      evidence, confidence, discovery_method, repository
               FROM graph_dependencies WHERE application_id=?
               ORDER BY source_component_id, target_component_id""",
            (app_id,),
        ).fetchall()

    with _LOCK, _connect() as connection:
        runtime_rows = {(r["source_component_id"], r["target_component_id"]): dict(r) for r in connection.execute(
            "SELECT * FROM graph_runtime_observations WHERE application_id=?", (app_id,)).fetchall()}

    graph = nx.DiGraph(application_id=app_id)
    nodes: list[dict] = []
    for row in node_rows:
        item = dict(row)
        graph.add_node(item["component_id"], **item)
        nodes.append({
            "id": item["component_id"], "name": item["name"],
            "type": item["component_type"], "technology": item["technology"],
            "path": item["path"], "confidence": float(item["confidence"]),
            "discovery_method": item["discovery_method"],
        })

    edges: list[dict] = []
    for row in edge_rows:
        item = dict(row)
        source, target = item["source_component_id"], item["target_component_id"]
        runtime = runtime_rows.pop((source, target), None)
        if runtime:
            item["confidence"] = 1.0
        graph.add_edge(source, target, **item)
        edges.append({
            "id": f"{source}->{target}", "source": source, "target": target,
            "label": item["relationship_type"], "evidence": item["evidence"],
            "confidence": float(item["confidence"]),
            "discovery_method": item["discovery_method"],
            "runtime_verified": bool(runtime),
            "runtime": _runtime_summary(runtime) if runtime else None,
        })
    node_ids = {n["id"] for n in nodes}
    for (source, target), runtime in runtime_rows.items():
        if source not in node_ids or target not in node_ids:
            continue
        evidence = f"Observed {runtime['observation_count']} runtime call(s) in traces (sample trace {runtime['sample_trace_id']})."
        graph.add_edge(source, target, relationship_type="CALLS_RUNTIME", evidence=evidence, confidence=1.0, discovery_method="runtime_trace")
        edges.append({
            "id": f"{source}->{target}", "source": source, "target": target, "label": "CALLS_RUNTIME", "evidence": evidence,
            "confidence": 1.0, "discovery_method": "runtime_trace", "runtime_verified": True, "runtime": _runtime_summary(runtime),
        })
    return graph, nodes, edges


def _runtime_summary(row: dict) -> dict:
    import json
    return {"observations": row["observation_count"], "errors": row["error_count"], "routes": json.loads(row["routes"] or "[]"),
            "first_seen": row["first_seen"], "last_seen": row["last_seen"], "sample_trace_id": row["sample_trace_id"]}


def record_runtime_observations(application_id: str, observations: list[dict]) -> int:
    """Upsert runtime call evidence: [{source_component_id, target_component_id, count, errors, routes, trace_id, first_seen, last_seen}]."""
    import json
    initialize_graph_store()
    with _LOCK, _connect() as connection:
        connection.execute("BEGIN IMMEDIATE")
        for o in observations:
            existing = connection.execute(
                "SELECT observation_count, error_count, routes, first_seen FROM graph_runtime_observations WHERE application_id=? AND source_component_id=? AND target_component_id=?",
                (str(application_id), o["source_component_id"], o["target_component_id"])).fetchone()
            routes = sorted(set(o.get("routes", [])) | set(json.loads(existing["routes"]) if existing else []))[:50]
            connection.execute(
                """INSERT INTO graph_runtime_observations VALUES (?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(application_id, source_component_id, target_component_id) DO UPDATE SET
                   observation_count=excluded.observation_count, error_count=excluded.error_count, routes=excluded.routes,
                   sample_trace_id=excluded.sample_trace_id, last_seen=excluded.last_seen""",
                (str(application_id), o["source_component_id"], o["target_component_id"], int(o["count"]), int(o.get("errors", 0)),
                 json.dumps(routes), o.get("trace_id", ""), existing["first_seen"] if existing else o["first_seen"], o["last_seen"]))
        connection.commit()
    return len(observations)


def get_application_graph(application_id: str) -> dict:
    _graph, nodes, edges = _load_application_graph(application_id)
    return {"nodes": nodes, "edges": edges}


def get_blast_radius(application_id: str, changed_component_ids: list[str], max_depth: int = 10) -> dict:
    """Find direct/transitive dependents by traversing incoming dependency edges."""
    changed_ids = list(dict.fromkeys(str(value) for value in changed_component_ids if value))
    if not changed_ids:
        return {"components": [], "evidence": [], "graph_available": False}

    graph, _nodes, _edges = _load_application_graph(application_id)
    changed_present = [component_id for component_id in changed_ids if component_id in graph]
    if not changed_present:
        return {"components": [], "evidence": [], "graph_available": False}

    depth_limit = max(1, min(int(max_depth), 10))
    reverse_graph = graph.reverse(copy=False)
    grouped: dict[str, dict] = {}
    evidence: list[dict] = []

    for changed_id in changed_present:
        paths = nx.single_source_shortest_path(reverse_graph, changed_id, cutoff=depth_limit)
        for dependent_id, reverse_path in paths.items():
            depth = len(reverse_path) - 1
            if dependent_id == changed_id or dependent_id in changed_present:
                continue
            path_confidence = 1.0
            path_edges: list[dict] = []
            for index in range(len(reverse_path) - 1):
                dependency, dependent = reverse_path[index], reverse_path[index + 1]
                edge = graph.edges[dependent, dependency]
                edge_confidence = float(edge.get("confidence") or 0.0)
                path_confidence *= edge_confidence
                path_edges.append({
                    "component": graph.nodes[dependent].get("name", dependent),
                    "changed_component": graph.nodes[dependency].get("name", dependency),
                    "relationship": "DEPENDS_ON",
                    "confidence": edge_confidence,
                    "discovery_method": edge.get("discovery_method", "unknown"),
                    "evidence": str(edge.get("evidence") or "")[:500],
                })

            candidate = {
                "component_id": dependent_id,
                "component_name": graph.nodes[dependent_id].get("name", dependent_id),
                "depth": int(depth),
                "confidence": round(path_confidence, 3),
                "relationship": "DEPENDS_ON",
                "discovery_method": "networkx_dependency_traversal",
            }
            previous = grouped.get(dependent_id)
            if previous is None or (candidate["depth"], -candidate["confidence"]) < (
                previous["depth"], -previous["confidence"]
            ):
                grouped[dependent_id] = candidate
                evidence = [row for row in evidence if row.get("component_id") != dependent_id]
                evidence.extend({"type": "dependency_edge", "component_id": dependent_id, **row} for row in path_edges)

    components = sorted(grouped.values(), key=lambda item: (item["depth"], -item["confidence"], item["component_name"]))
    return {"components": components, "evidence": evidence, "graph_available": True}


def close_graph_store() -> None:
    """Compatibility lifecycle hook; SQLite connections are operation-scoped."""
    return None
