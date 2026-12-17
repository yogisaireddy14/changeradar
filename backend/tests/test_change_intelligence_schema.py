from app.schemas.intelligence import ChangeIntelligenceOutput, AffectedComponentFinding


def test_structured_change_output_validates_confidence_and_component_evidence():
    result = ChangeIntelligenceOutput(
        summary="Checkout validation changed.",
        semantic_change="A new validation branch is applied before order creation.",
        change_categories=["business_logic", "api"],
        affected_components=[AffectedComponentFinding(component_name="Order Service", reason="Changed order handler", confidence=0.8)],
        potential_impacts=[],
        risk_signals=["New validation may reject previously accepted payloads."],
        test_recommendations=["Add valid and invalid checkout payload tests."],
        open_questions=[],
        confidence=0.75,
        limitations=[],
    )
    assert result.confidence == 0.75
    assert result.affected_components[0].component_name == "Order Service"


def test_structured_change_output_normalizes_percent_confidence_from_local_models():
    result = ChangeIntelligenceOutput(
        summary="A checkout endpoint changed.", semantic_change="Validates a cart before checkout.",
        confidence=95,
        affected_components=[AffectedComponentFinding(component_name="Cart Service", reason="Changed route", confidence=80)],
    )
    assert result.confidence == 0.95
    assert result.affected_components[0].confidence == 0.8


def test_repository_inputs_reject_urls_and_path_traversal():
    import pytest
    from pydantic import ValidationError
    from app.schemas.intelligence import ChangeAnalysisRequest

    with pytest.raises(ValidationError):
        ChangeAnalysisRequest(integration_id="i", repository="https://example.com/owner/repo", number=1)
    with pytest.raises(ValidationError):
        ChangeAnalysisRequest(integration_id="i", repository="owner/../repo", number=1)


def test_change_intelligence_redacts_common_secrets_before_model_context():
    from app.services.change_intelligence_service import _redact_sensitive_text

    raw = 'API_KEY=super-secret-value Authorization: Bearer abc.def.ghi ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456'
    cleaned = _redact_sensitive_text(raw)
    assert 'super-secret-value' not in cleaned
    assert 'abc.def.ghi' not in cleaned
    assert 'ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456' not in cleaned
    assert '[REDACTED]' in cleaned


def test_pr_analysis_prefers_repository_application_and_falls_back_to_selection():
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.db.base import Base
    from app.models.application import Application
    from app.services.change_intelligence_service import _resolve_application

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        matching = Application(name="Commerce", slug="owner-commerce", technology="Java", criticality="High", owner="team")
        unrelated = Application(name="Project", slug="project1", technology="Python", criticality="Low", owner="team")
        db.add_all([matching, unrelated])
        db.commit()

        # A repository-specific application wins over an unrelated selection.
        assert _resolve_application(db, "owner/commerce", unrelated.id).id == matching.id
        assert _resolve_application(db, "owner/commerce", None).id == matching.id
        assert _resolve_application(db, "other/repo", unrelated.id).id == unrelated.id
    engine.dispose()


def test_grounding_keeps_specific_model_sections_without_template_backfill():
    from app.services.pr_analysis_builder import ground_output
    result = ChangeIntelligenceOutput(
        summary="payment.py changes PAYMENT_TIMEOUT.", semantic_change="payment.py reads PAYMENT_TIMEOUT.",
        test_recommendations=["Test payment.py with PAYMENT_TIMEOUT unset."],
        risk_signals=["payment.py may time out while connecting."], confidence=0.8,
    )
    facts = [{"id": "F1", "kind": "config_read_added", "file": "payment.py", "symbol": "PAYMENT_TIMEOUT", "detail": "Reads PAYMENT_TIMEOUT", "data": {"key": "PAYMENT_TIMEOUT"}}]
    result, _ = ground_output(result, number=1, title="Timeout", facts=facts, changed_paths=["payment.py"])
    assert result.test_recommendations == ["Test payment.py with PAYMENT_TIMEOUT unset."]
    assert result.risk_signals == ["payment.py may time out while connecting."]
