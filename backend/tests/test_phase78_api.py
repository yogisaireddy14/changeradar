import sys
import types

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.db.session import get_db
from app.api.routes.knowledge import router as knowledge_router
from app.api.routes.risk_intelligence import router as risk_router
from app.models.application import Application, ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.services import knowledge_service


class Doc:
    def __init__(self, page_content, metadata=None):
        self.page_content = page_content
        self.metadata = metadata or {}


class Splitter:
    def __init__(self, chunk_size=1000, chunk_overlap=0, separators=None):
        self.chunk_size = chunk_size

    def split_text(self, text):
        return [text[i:i + self.chunk_size] for i in range(0, len(text), self.chunk_size)] or [text]


class Vector:
    def __init__(self):
        self.docs = {}

    def delete(self, ids):
        for item in ids:
            self.docs.pop(item, None)

    def add_documents(self, docs, ids):
        for doc, item in zip(docs, ids):
            self.docs[item] = doc

    def similarity_search(self, query, k=10, filter=None):
        return list(self.docs.values())[:k]


class BM25:
    @classmethod
    def from_documents(cls, docs, preprocess_func=None):
        obj = cls(); obj.docs = docs; obj.k = 10; return obj

    def invoke(self, query):
        return self.docs[:self.k]


def install_stubs(monkeypatch):
    core = types.ModuleType("langchain_core"); core.__path__ = []
    documents = types.ModuleType("langchain_core.documents"); documents.Document = Doc
    splitters = types.ModuleType("langchain_text_splitters"); splitters.RecursiveCharacterTextSplitter = Splitter
    community = types.ModuleType("langchain_community"); community.__path__ = []
    retrievers = types.ModuleType("langchain_community.retrievers"); retrievers.BM25Retriever = BM25
    for name, module in {
        "langchain_core": core, "langchain_core.documents": documents,
        "langchain_text_splitters": splitters, "langchain_community": community,
        "langchain_community.retrievers": retrievers,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)


def make_client(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session = Session(engine)
    app = FastAPI()
    app.include_router(knowledge_router, prefix="/api/v1")
    app.include_router(risk_router, prefix="/api/v1")

    def override_db():
        yield session

    app.dependency_overrides[get_db] = override_db
    vector = Vector()
    monkeypatch.setattr(knowledge_service, "_get_store", lambda: vector)
    return TestClient(app), session, vector


def test_knowledge_ingestion_and_hybrid_search_api(monkeypatch):
    install_stubs(monkeypatch)
    client, db, vector = make_client(monkeypatch)

    response = client.post("/api/v1/knowledge/documents", json={
        "id": "incident-payment-timeout", "title": "Payment timeout incident",
        "text": "Payment provider timed out and the retry handler used an idempotency key.",
        "source": "incident-system/INC-42", "source_type": "incident",
    })
    assert response.status_code == 200
    assert response.json()["status"] == "indexed"

    search = client.post("/api/v1/knowledge/search", json={"query": "payment timeout retry", "top_k": 5})
    assert search.status_code == 200
    matches = search.json()["matches"]
    assert matches and matches[0]["document_id"] == "incident-payment-timeout"
    assert matches[0]["source"] == "incident-system/INC-42"

    deleted = client.delete("/api/v1/knowledge/documents/incident-payment-timeout")
    assert deleted.status_code == 200
    assert client.get("/api/v1/knowledge/documents").json() == []
    db.close()


def test_risk_assessment_api_persists_assessment(monkeypatch):
    client, db, _ = make_client(monkeypatch)
    app = Application(name="Checkout", slug="checkout", technology="Python", criticality="High", owner="team")
    db.add(app); db.flush()
    change = ChangeRecord(title="Change payment API", application_id=app.id, change_type="Pull Request", description="Schema change", risk_score=65, risk_level="High", status="AI analyzed")
    db.add(change); db.flush()
    analysis = ChangeIntelligenceAnalysis(
        change_record_id=change.id, provider="github", repository="owner/repo", external_number=7,
        external_url="https://github.com/owner/repo/pull/7", model_provider="ollama", model_name="test",
        heuristic_risk_score=65, heuristic_risk_level="High", summary="Payment change", semantic_change="Changes API contract",
        change_categories=["api"], affected_components=[], potential_impacts=[], risk_signals=[],
        test_recommendations=[], open_questions=[], evidence=[{"file":"api/payment.py", "additions":4, "deletions":1}],
        confidence=0.7, limitations=[],
    )
    db.add(analysis); db.commit()

    response = client.post("/api/v1/risk-intelligence/assessments", json={"change_analysis_id": analysis.id})
    assert response.status_code == 200
    body = response.json()
    assert body["change_analysis_id"] == analysis.id
    assert body["risk_score"] >= 0
    assert body["confidence"] > 0
    saved = client.get(f"/api/v1/risk-intelligence/assessments/{body['id']}")
    assert saved.status_code == 200
    db.close()


def test_knowledge_document_detail_respects_application_scope(monkeypatch):
    install_stubs(monkeypatch)
    client, db, _ = make_client(monkeypatch)
    app_a = Application(name="A", slug="a", technology="Python", criticality="High", owner="team")
    app_b = Application(name="B", slug="b", technology="Python", criticality="High", owner="team")
    db.add_all([app_a, app_b])
    db.commit()
    for doc_id, app_id in (("app-doc", app_a.id), ("shared-doc", None)):
        response = client.post("/api/v1/knowledge/documents", json={
            "id": doc_id, "title": doc_id, "text": "Document content",
            "source": "test", "source_type": "document", "application_id": app_id,
        })
        assert response.status_code == 200
    path = "/api/v1/knowledge/documents/app-doc"
    assert client.get(path).status_code == 404
    assert client.get(path, params={"application_id": app_b.id}).status_code == 404
    response = client.get(path, params={"application_id": app_a.id})
    assert response.status_code == 200 and response.json()["content"] == "Document content"
    assert client.get("/api/v1/knowledge/documents/shared-doc", params={"application_id": app_b.id}).status_code == 200
    assert client.get("/api/v1/knowledge/documents/missing", params={"application_id": app_a.id}).status_code == 404
    db.close()
