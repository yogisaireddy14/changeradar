"""Application-scoped assistant PR lookup and evidence-based answers."""
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.db.session import import_all_models
from app.models.application import Application, ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.services import assistant


@pytest.fixture
def context(monkeypatch):
    from app.services import deployment_strategy, knowledge_service
    import_all_models()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = Session(engine)
    app = Application(name="Shop", slug="shop", technology="Python", criticality="High", owner="team")
    other = Application(name="Other", slug="other", technology="Python", criticality="High", owner="team")
    db.add_all([app, other]); db.flush()

    def add_pr(application, number, repo="team/shop", summary="Payment timeout change"):
        change = ChangeRecord(title=summary, application_id=application.id, description=summary)
        db.add(change); db.flush()
        row = ChangeIntelligenceAnalysis(change_record_id=change.id, provider="github", repository=repo,
            external_number=number, external_url="https://example.invalid", model_provider="test", model_name="test",
            heuristic_risk_score=60, heuristic_risk_level="High", summary=summary, semantic_change="",
            change_categories=[], affected_components=[], potential_impacts=[], risk_signals=[], test_recommendations=[],
            open_questions=[], evidence=[{"type": "pr_fact", "id": "F1", "kind": "endpoint_modified", "file": "api.py", "detail": "Payment timeout changed."}], confidence=0.5, limitations=[])
        db.add(row); db.flush()
        return row

    first = add_pr(app, 48)
    wrong_app = add_pr(other, 48, "other/repo", "Private other application change")
    db.commit()
    plan = {"summary": "Fix payment timeout", "strategy": "canary", "reasons": [], "deploy_order": [], "gates": [],
        "rollback": {"trigger": "error", "target_version": "old"}, "blockers": [{"title": "Fix timeout", "fact": "F1", "fix": ["Restore the payment timeout"]}], "prerequisites": [], "solutions": []}
    monkeypatch.setattr(deployment_strategy, "build_deployment_plan", lambda *args: plan)
    monkeypatch.setattr(knowledge_service, "hybrid_search", lambda *args, **kwargs: [])
    monkeypatch.setattr(assistant, "complete", lambda *args, **kwargs: (None, None))
    monkeypatch.setattr(assistant.llm_gateway, "llm_status", lambda *args, **kwargs: {"configured": False})
    yield db, app, other, first, wrong_app, add_pr
    db.close(); engine.dispose()


def test_compact_pr_number_resolves_selected_application(context):
    db, app, other, first, wrong, _ = context
    result = assistant.ask(db, "how to fix pr48", application_id=app.id)
    assert result["analysis_id"] == first.id
    assert "Restore the payment timeout" in result["answer"]
    assert any(source["type"] == "pr_fact" for source in result["sources"])
    assert "Private other" not in str(result)


def test_followup_resolves_prior_user_pr(context):
    db, app, _, first, _, _ = context
    result = assistant.ask(db, "How do I fix it?", application_id=app.id,
        history=[{"role": "user", "content": "Tell me about PR48"}])
    assert result["analysis_id"] == first.id
    assert "Restore the payment timeout" in result["answer"]


def test_analysis_id_cannot_bypass_application_scope(context):
    db, app, _, _, wrong, _ = context
    result = assistant.ask(db, "How can I fix this?", application_id=app.id, analysis_id=wrong.id)
    assert result["analysis_id"] is None
    assert not result["sources"]
    assert "selected application" in result["answer"]


def test_missing_or_ambiguous_pr_does_not_use_other_sources(context):
    db, app, _, _, _, add_pr = context
    missing = assistant.ask(db, "how to fix PR99", application_id=app.id)
    assert "PR #99" in missing["answer"] and missing["sources"] == []
    add_pr(app, 48, "team/other")
    ambiguous = assistant.ask(db, "how to fix PR48", application_id=app.id)
    assert ambiguous["analysis_id"] is None and "repository" in ambiguous["answer"]
    selected = assistant.ask(db, "how to fix PR48 in team/shop", application_id=app.id)
    assert selected["analysis_id"] is not None


def test_recent_prs_are_application_scoped(context):
    db, app, _, first, wrong, _ = context
    result = assistant.ask(db, "show previous PRs", application_id=app.id)
    assert "team/shop#48" in result["answer"]
    assert "other/repo" not in result["answer"]
    assert result["sources"][0]["ref"]["analysis_id"] == first.id


def test_invalid_model_citation_is_rejected(context, monkeypatch):
    db, app, _, _, _, _ = context
    monkeypatch.setattr(assistant, "complete", lambda *args, **kwargs: ("Invented fix [S999]", "model"))
    result = assistant.ask(db, "how to fix PR48", application_id=app.id)
    assert result["mode"] == "extractive"
    assert "Invented" not in result["answer"]


def test_failed_plan_is_reported_instead_of_claiming_no_fixes(context, monkeypatch):
    from app.services import deployment_strategy
    db, app, _, _, _, _ = context
    def fail(*args):
        raise RuntimeError("plan unavailable")
    monkeypatch.setattr(deployment_strategy, "build_deployment_plan", fail)
    result = assistant.ask(db, "How do I fix PR48?", application_id=app.id)
    assert "could not be loaded" in result["answer"]
    assert result["analysis_id"] is not None


def test_application_overview_uses_selected_application(context):
    db, app, _, _, _, _ = context
    result = assistant.ask(db, "Tell me about this application", application_id=app.id)
    assert "Application Shop" in result["answer"]
    assert result["sources"][0]["ref"]["application_id"] == app.id
