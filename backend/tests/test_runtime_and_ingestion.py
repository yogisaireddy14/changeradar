"""Runtime-verified topology from trace spans, and PDF/DOCX upload + retrieval strategy comparison."""
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.db.session import import_all_models

BACKEND = Path(__file__).resolve().parents[1]
DOCS = BACKEND / "data" / "knowledge_eval" / "docs"


def _session():
    import_all_models()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return engine, Session(engine)


def test_runtime_topology_verifies_static_edges_and_adds_runtime_only_calls(tmp_path, monkeypatch):
    from app.core.config import settings
    from app.models.application import Application
    from app.models.digital_twin import Component
    from app.models.phase9_10 import TelemetrySignal
    from app.services import dependency_graph
    from app.services.runtime_topology import derive_runtime_topology

    monkeypatch.setattr(settings, "graph_database_path", str(tmp_path / "graph.sqlite"))
    dependency_graph.close_graph_store()
    _, db = _session()
    app = Application(name="Ref", slug="ref", technology="Polyglot", criticality="High", owner="team")
    db.add(app); db.flush()
    comps = {n: Component(application_id=app.id, external_key=n, name=n, component_type="service", repository="r") for n in
             ("order-service", "payment-service", "catalog-service")}
    db.add_all(comps.values()); db.flush()
    dependency_graph.sync_application_graph(app.id, "r",
        [{"component_id": c.id, "name": c.name} for c in comps.values()],
        [{"source_component_id": comps["order-service"].id, "target_component_id": comps["catalog-service"].id, "evidence": "static"}])
    now = datetime.now(timezone.utc)

    def span(service, span_id, parent=None, **attrs):
        return TelemetrySignal(application_id=app.id, service=service, signal_type="trace", fingerprint=span_id, observed_at=now,
                               severity=attrs.pop("severity", "info"), attributes={"span_id": span_id, "parent_span_id": parent, "trace_id": "t1", **attrs})
    db.add_all([
        span("order", "a1"),                                     # order -> catalog via parent/child (static edge)
        span("catalog", "b1", parent="a1", **{"http.method": "GET", "http.route": "/api/products"}),
        span("order", "a2", **{"peer.service": "payment-service", "http.method": "POST", "http.route": "/api/payments/charge", "severity": "error"}),
    ]); db.flush()
    report = derive_runtime_topology(db, app.id)
    assert report["spans_analyzed"] == 3 and report["observed_calls"] == 2 and not report["unmapped_services"]
    assert [(e["source"], e["target"]) for e in report["verified_static_edges"]] == [("order-service", "catalog-service")]
    runtime_only = report["runtime_only_edges"]
    assert [(e["source"], e["target"]) for e in runtime_only] == [("order-service", "payment-service")]
    assert runtime_only[0]["runtime"]["errors"] == 1 and "POST /api/payments/charge" in runtime_only[0]["runtime"]["routes"]
    dependency_graph.close_graph_store()


def test_upload_pdf_and_docx_and_compare_strategies(tmp_path, monkeypatch, knowledge_upload_documents):
    import subprocess, sys
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api.routes.knowledge import router
    from app.core.config import settings
    from app.db.session import get_db
    from app.services import knowledge_service

    subprocess.run([sys.executable, str(BACKEND / "scripts" / "build_knowledge_eval_corpus.py")], check=True, capture_output=True)
    monkeypatch.setattr(settings, "embedding_provider", "hashing")
    monkeypatch.setattr(settings, "chroma_persist_directory", str(tmp_path / "chroma"))
    monkeypatch.setattr(settings, "chroma_collection_name", "test_upload")
    monkeypatch.setattr(settings, "rag_reranker_provider", "lexical")
    for name in ("_store", "_STORE", "_vector_store", "_reranker"):
        if hasattr(knowledge_service, name):
            monkeypatch.setattr(knowledge_service, name, None)
    if hasattr(knowledge_service._get_store, "cache_clear"):
        knowledge_service._get_store.cache_clear()
    _, db = _session()
    api = FastAPI(); api.include_router(router, prefix="/api/v1")
    api.dependency_overrides[get_db] = lambda: (yield db)
    client = TestClient(api)
    for name in ("postmortem-currency-rollout.pdf", "adr-007-inventory-reads-orders.docx", "inc-202-oversell.md"):
        r = client.post("/api/v1/knowledge/documents/upload", files={"file": (name, (knowledge_upload_documents / name).read_bytes())},
                        data={"document_id": Path(name).stem, "source_type": "incident"})
        assert r.status_code == 200, r.text
        assert r.json()["metadata"]["file_type"] in {"pdf", "docx", "md"} and r.json()["chunks"] >= 1
    bad = client.post("/api/v1/knowledge/documents/upload", files={"file": ("fake.pdf", b"not a pdf")})
    assert bad.status_code in (400, 415, 422)
    cases = [{"query": "currency field made every checkout fail with 400", "relevant_document_ids": ["postmortem-currency-rollout"]},
             {"query": "inventory queries the orders database table directly", "relevant_document_ids": ["adr-007-inventory-reads-orders"]}]
    result = client.post("/api/v1/knowledge/evaluate/compare", json={"cases": cases, "top_k": 2}).json()["strategies"]
    assert set(result) == {"vector", "keyword_bm25", "hybrid_rrf", "hybrid_rrf_rerank"}
    assert result["keyword_bm25"]["hit_rate_at_k"] == 1.0 and result["hybrid_rrf_rerank"]["hit_rate_at_k"] == 1.0
