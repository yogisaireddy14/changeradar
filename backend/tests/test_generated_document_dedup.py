"""Generated report history reuses a Knowledge entry for each PR and report type."""
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.db.session import import_all_models
from app.models.application import ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.knowledge import KnowledgeDocument
from app.models.phase10_12 import GeneratedDocument
from app.services import assistant, knowledge_service


def test_regeneration_reuses_knowledge_across_pr_analyses(monkeypatch):
    import_all_models()
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    monkeypatch.setattr(assistant, "render_document", lambda db, doc_type, analysis_id, incident_id: (doc_type, "Report", None))
    counter = iter(["Report version one", "Report version two", "Test report"])
    monkeypatch.setattr(assistant, "_model_written_document", lambda *a: next(counter))
    class MemoryStore:
        def __init__(self):
            self.vectors = {}
        def delete(self, ids):
            for item in ids:
                self.vectors.pop(item, None)
        def add_documents(self, docs, ids):
            self.vectors.update(zip(ids, docs))
    store = MemoryStore()
    monkeypatch.setattr(knowledge_service, "_get_store", lambda: store)
    with Session(engine) as db:
        change = ChangeRecord(title="Change", description="PR", application_id=None)
        db.add(change)
        db.flush()
        common = dict(change_record_id=change.id, provider="github", repository="shop/repo", external_number=3,
                      external_url="https://example.test/pr/3", model_provider="test", model_name="test",
                      heuristic_risk_score=1, heuristic_risk_level="Low", summary="Summary", semantic_change="change")
        a1 = ChangeIntelligenceAnalysis(**common)
        a2 = ChangeIntelligenceAnalysis(**common)
        db.add_all([a1, a2])
        db.commit()
        first = assistant.generate_document(db, "deployment_plan", analysis_id=a1.id)
        second = assistant.generate_document(db, "deployment_plan", analysis_id=a2.id)
        test_plan = assistant.generate_document(db, "test_plan", analysis_id=a2.id)
        assert first.id != second.id
        assert first.knowledge_document_id == second.knowledge_document_id
        assert test_plan.knowledge_document_id != first.knowledge_document_id
        assert len(db.scalars(select(GeneratedDocument)).all()) == 3
        docs = db.scalars(select(KnowledgeDocument)).all()
        assert len(docs) == 2
        assert db.get(KnowledgeDocument, first.knowledge_document_id).content == "Report version two"
        assert len(store.vectors) == 2
        assert all("version one" not in doc.page_content for doc in store.vectors.values())