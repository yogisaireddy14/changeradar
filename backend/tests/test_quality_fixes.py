"""Regression tests for evaluation retrieval and history selection."""
from contextlib import nullcontext

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.models.benchmark import BenchmarkRun
from app.services import ai_runs, assistant, quality_eval


def test_qa_context_recall_counts_retrieved_uncited_sources(monkeypatch):
    case = {"id": "case", "question": "What happened?", "ground_truth": "service healthy",
            "required_facts": ["healthy"], "relevant_document_ids": ["doc-required"]}
    cited = {"id": "S1", "type": "knowledge", "title": "other", "excerpt": "The service is healthy",
             "ref": {"document_id": "doc-other"}}
    uncited = {"id": "S2", "type": "knowledge", "title": "required", "excerpt": "Service details",
               "ref": {"document_id": "doc-required"}}
    monkeypatch.setattr(quality_eval, "cases", lambda *a: [case])
    monkeypatch.setattr(quality_eval, "_store", lambda db, suite, results, dataset, **kwargs: results)
    monkeypatch.setattr(quality_eval, "semantic_similarity", lambda *a: None)
    monkeypatch.setattr(ai_runs, "current", lambda: None)
    monkeypatch.setattr(ai_runs, "case_step", lambda *a: nullcontext({}))
    def ask(*a, **kwargs):
        assert kwargs["include_retrieved"] is True
        return {"answer": "The service is healthy [S1].", "mode": "extractive",
                "sources": [cited], "retrieved_sources": [cited, uncited]}
    monkeypatch.setattr(assistant, "ask", ask)
    result = quality_eval.evaluate_qa(None, "app", use_judge=False)[0]
    assert result["metrics"]["context_recall"] == 1.0


def test_qa_history_filters_application_and_case_split():
    engine = create_engine("sqlite:///:memory:")
    BenchmarkRun.__table__.create(engine)
    with Session(engine) as db:
        metric = [{"id": "x", "category": "a", "passed": True, "metrics": {}}]
        app_a_dev = quality_eval._store(db, "qa", metric, "sample", application_id="a", case_split="dev")
        quality_eval._store(db, "qa", metric, "sample", application_id="b", case_split="dev")
        quality_eval._store(db, "qa", metric, "sample", application_id="a", case_split="holdout")
        quality_eval._store(db, "qa", metric, "sample", application_id="a", case_split=None)
        rows = quality_eval.history(db, "qa", dataset="sample", application_id="a", case_split="dev")
        assert [r["run_id"] for r in rows] == [app_a_dev["run_id"]]
        assert len(quality_eval.history(db, "qa", dataset="sample", application_id="a", case_split=None)) == 1

def test_readiness_detects_missing_sources_and_accepts_alternative(monkeypatch):
    from app.db.base import Base
    from app.models.knowledge import KnowledgeDocument

    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(KnowledgeDocument(id="inc-2401", title="Cart incident", source="test",
                                 source_type="incident", content="details", content_hash="hash",
                                 version=1, indexing_status="indexed", application_id=None, metadata_json={}))
        db.commit()
        monkeypatch.setattr(quality_eval, "cases", lambda *a: [
            {"id": "missing", "relevant_sources": ["inc-201-payment-timeouts"]},
            {"id": "alternative", "relevant_document_ids": ["absent", "inc-2401"]},
            {"id": "unlabelled"},
        ])
        result = quality_eval.qa_readiness(db, None, "reference")
        assert result["checked_cases"] == 2
        assert result["missing_cases"] == 1
        assert result["missing"] == [{"id": "missing", "sources": ["inc-201-payment-timeouts"]}]