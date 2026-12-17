import sys
import types
from datetime import datetime, timezone

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.application import Application
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.services import knowledge_service as service


class FakeDocument:
    def __init__(self, page_content, metadata=None):
        self.page_content = page_content
        self.metadata = metadata or {}


class FakeSplitter:
    def __init__(self, chunk_size=1000, chunk_overlap=0, separators=None):
        self.chunk_size = chunk_size

    def split_text(self, text):
        return [text[i:i + self.chunk_size] for i in range(0, len(text), self.chunk_size)] or [text]


class FakeVectorStore:
    def __init__(self):
        self.docs = {}
        self.last_filter = None

    def delete(self, ids):
        for item in ids:
            self.docs.pop(item, None)

    def add_documents(self, documents, ids):
        for doc, item in zip(documents, ids):
            self.docs[item] = doc

    def similarity_search(self, query, k=10, filter=None):
        self.last_filter = filter
        return list(self.docs.values())[:k]


class FakeBM25:
    @classmethod
    def from_documents(cls, docs, preprocess_func=None):
        instance = cls()
        instance.docs = docs
        instance.k = 5
        return instance

    def invoke(self, query):
        return self.docs[:self.k]


def install_langchain_stubs(monkeypatch):
    core = types.ModuleType("langchain_core")
    core.__path__ = []
    documents = types.ModuleType("langchain_core.documents")
    documents.Document = FakeDocument
    splitters = types.ModuleType("langchain_text_splitters")
    splitters.RecursiveCharacterTextSplitter = FakeSplitter
    community = types.ModuleType("langchain_community")
    community.__path__ = []
    retrievers = types.ModuleType("langchain_community.retrievers")
    retrievers.BM25Retriever = FakeBM25
    for name, module in {
        "langchain_core": core,
        "langchain_core.documents": documents,
        "langchain_text_splitters": splitters,
        "langchain_community": community,
        "langchain_community.retrievers": retrievers,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)


def make_session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return Session(engine)


def test_document_ingestion_versions_and_upserts_chunks(monkeypatch):
    install_langchain_stubs(monkeypatch)
    store = FakeVectorStore()
    monkeypatch.setattr(service, "_get_store", lambda: store)
    db = make_session()

    first = service.ingest_document(
        db, document_id="runbook-checkout", title="Checkout Runbook",
        text="The checkout service retries payment requests safely.",
        source="internal://runbooks/checkout", source_type="runbook",
    )
    assert first["version"] == 1
    assert first["status"] == "indexed"
    assert db.get(KnowledgeDocument, "runbook-checkout").indexing_status == "indexed"
    assert db.query(KnowledgeChunk).filter_by(document_id="runbook-checkout").count() == 1

    second = service.ingest_document(
        db, document_id="runbook-checkout", title="Checkout Runbook",
        text="The checkout service retries payment requests with idempotency keys.",
        source="internal://runbooks/checkout", source_type="runbook",
    )
    assert second["version"] == 2
    assert len(store.docs) == 1
    assert "idempotency" in next(iter(store.docs.values())).page_content
    db.close()


def test_hybrid_search_scopes_results_and_returns_source_attribution(monkeypatch):
    install_langchain_stubs(monkeypatch)
    store = FakeVectorStore()
    monkeypatch.setattr(service, "_get_store", lambda: store)
    db = make_session()
    app_a = Application(name="Checkout", slug="checkout", technology="Python", criticality="High", owner="team")
    app_b = Application(name="Billing", slug="billing", technology="Java", criticality="Medium", owner="team")
    db.add_all([app_a, app_b]); db.flush()

    for doc_id, app_id, text in [
        ("global-doc", None, "global idempotency guidance"),
        ("checkout-doc", app_a.id, "checkout payment timeout runbook"),
        ("billing-doc", app_b.id, "billing ledger runbook"),
    ]:
        doc = KnowledgeDocument(
            id=doc_id, application_id=app_id, title=doc_id, source=f"source:{doc_id}",
            source_type="runbook", content=text, content_hash="hash", version=1,
            metadata_json={}, indexing_status="indexed",
        )
        chunk = KnowledgeChunk(
            id=f"chunk-{doc_id}", document_id=doc_id, application_id=app_id,
            version=1, chunk_index=0, content=text,
            metadata_json={"document_id": doc_id, "chunk_id": f"chunk-{doc_id}",
                           "application_id": app_id or "", "title": doc_id,
                           "source": f"source:{doc_id}", "source_type": "runbook",
                           "version": 1, "chunk_index": 0},
        )
        db.add_all([doc, chunk])
        store.docs[chunk.id] = FakeDocument(text, chunk.metadata_json)
    db.commit()

    results = service.hybrid_search(db, "payment timeout", top_k=5, application_id=app_a.id)
    result_ids = {row["document_id"] for row in results}
    assert result_ids == {"global-doc", "checkout-doc"}
    assert all(row["source"].startswith("source:") for row in results)
    assert store.last_filter == {"$or": [{"application_id": ""}, {"application_id": app_a.id}]}
    extra = KnowledgeChunk(id="chunk-checkout-extra", document_id="checkout-doc", application_id=app_a.id,
                           version=1, chunk_index=1, content="checkout payment timeout extra details",
                           metadata_json={"document_id": "checkout-doc", "chunk_id": "chunk-checkout-extra",
                                          "application_id": app_a.id, "title": "checkout-doc", "source": "source:checkout-doc",
                                          "source_type": "runbook", "version": 1, "chunk_index": 1})
    db.add(extra)
    store.docs[extra.id] = FakeDocument(extra.content, extra.metadata_json)
    db.commit()
    chunks = service.hybrid_search(db, "payment timeout", top_k=5, application_id=app_a.id)
    documents = service.hybrid_search(db, "payment timeout", top_k=5, application_id=app_a.id, unique_documents=True)
    assert len(chunks) == 3
    assert len(documents) == 2
    assert len({row["document_id"] for row in documents}) == 2
    assert "billing-doc" not in {row["document_id"] for row in documents}
    db.close()


def test_hybrid_document_search_matches_content_and_semantic_results(monkeypatch):
    install_langchain_stubs(monkeypatch)

    class KeywordBM25(FakeBM25):
        def invoke(self, query):
            return [doc for doc in self.docs if query.lower() in doc.page_content.lower()][:self.k]

    class SemanticStore(FakeVectorStore):
        def similarity_search(self, query, k=10, filter=None):
            if query == "sluggish checkout":
                return [doc for doc in self.docs.values() if "payment" in doc.page_content.lower()][:k]
            return []

    monkeypatch.setattr(sys.modules["langchain_community.retrievers"], "BM25Retriever", KeywordBM25)
    store = SemanticStore()
    monkeypatch.setattr(service, "_get_store", lambda: store)
    db = make_session()
    service.ingest_document(db, document_id="guide-a", title="Guide A", text="Resolve citrus failures.", source="manual", source_type="document")
    service.ingest_document(db, document_id="guide-b", title="Guide B", text="Payment requests time out.", source="manual", source_type="document")

    keyword = service.hybrid_search(db, "citrus", top_k=10, unique_documents=True)
    assert [match["document_id"] for match in keyword] == ["guide-a"]
    assert keyword[0]["keyword_rank"] == 1
    semantic = service.hybrid_search(db, "sluggish checkout", top_k=10, unique_documents=True)
    assert [match["document_id"] for match in semantic] == ["guide-b"]
    assert semantic[0]["vector_rank"] == 1
    assert semantic[0]["keyword_rank"] is None
    db.close()


def test_hybrid_search_preserves_scope_when_vector_search_fails(monkeypatch, caplog):
    import pytest

    install_langchain_stubs(monkeypatch)
    db = make_session()
    app_a = Application(name="Checkout", slug="checkout-fallback", technology="Python", criticality="High", owner="team")
    app_b = Application(name="Billing", slug="billing-fallback", technology="Python", criticality="High", owner="team")
    db.add_all([app_a, app_b])
    db.flush()
    for doc_id, app in [("checkout-doc", app_a), ("billing-doc", app_b)]:
        db.add(KnowledgeDocument(id=doc_id, application_id=app.id, title=doc_id, source=doc_id,
                                 source_type="runbook", content="payment timeout", content_hash="hash",
                                 version=1, metadata_json={}, indexing_status="indexed"))
        db.add(KnowledgeChunk(id="chunk-" + doc_id, document_id=doc_id, application_id=app.id,
                              version=1, chunk_index=0, content="payment timeout",
                              metadata_json={"title": doc_id, "application_id": app.id}))
    db.commit()

    def unavailable():
        raise RuntimeError("vector unavailable")

    monkeypatch.setattr(service, "_get_store", unavailable)
    rows = service.hybrid_search(db, "payment timeout", application_id=app_a.id)
    assert [row["document_id"] for row in rows] == ["checkout-doc"]
    assert "Vector retrieval failed" in caplog.text
    assert service.hybrid_search(db, "payment timeout", application_id=app_a.id, mode="keyword")
    with pytest.raises(RuntimeError, match="vector unavailable"):
        service.hybrid_search(db, "payment timeout", application_id=app_a.id, mode="vector")
    db.close()