import sys
import types

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.application import Application, ChangeRecord
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.risk_assessment import RiskAssessment
from app.services.dependency_risk_service import assess_change_risk


def make_session():
    from app.models.digital_twin import Component  # register digital twin tables before create_all
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return Session(engine)


def test_assessment_uses_networkx_blast_radius_and_persists_weighted_score(monkeypatch):
    fake_graph = types.ModuleType("app.services.dependency_graph")
    fake_graph.get_blast_radius = lambda app_id, changed_ids: {
        "components": [
            {"component_id": "order", "component_name": "Order", "depth": 1, "confidence": 0.8, "relationship": "DEPENDS_ON", "discovery_method": "networkx_dependency_traversal"},
            {"component_id": "web", "component_name": "Web", "depth": 2, "confidence": 0.56, "relationship": "DEPENDS_ON", "discovery_method": "networkx_dependency_traversal"},
        ],
        "evidence": [{"type": "dependency_edge", "source": "Order", "target": "Payment"}],
        "graph_available": True,
    }
    monkeypatch.setitem(sys.modules, "app.services.dependency_graph", fake_graph)

    db = make_session()
    app = Application(name="Checkout", slug="checkout", technology="Python", criticality="High", owner="team")
    db.add(app); db.flush()
    change = ChangeRecord(title="Breaking payment API", application_id=app.id, change_type="Pull Request", description="Breaking API schema migration", risk_score=80, risk_level="Critical", status="AI analyzed")
    db.add(change); db.flush()
    analysis = ChangeIntelligenceAnalysis(
        change_record_id=change.id, provider="github", repository="owner/repo", external_number=12,
        external_url="https://github.com/owner/repo/pull/12", model_provider="ollama", model_name="test",
        heuristic_risk_score=80, heuristic_risk_level="Critical", summary="Payment API change",
        semantic_change="Changes payment contract", change_categories=["api"],
        affected_components=[{"component_id": "payment", "component_name": "Payment"}],
        potential_impacts=[], risk_signals=[], test_recommendations=[], open_questions=[],
        evidence=[{"file":"services/payment/api.py", "additions":20, "deletions":5, "status":"modified"}],
        confidence=0.8, limitations=[],
    )
    db.add(analysis); db.commit()

    result = assess_change_risk(db, analysis.id)
    assert result.risk_score > 0
    assert result.risk_level in {"Low", "Moderate", "High", "Critical"}
    assert result.confidence > 0
    assert result.affected_components[0]["component_name"] == "Order"
    assert result.dimensions["dependency_impact"]["available"] is True
    assert result.dimensions["api_compatibility"]["available"] is True
    assert result.dimensions["change_complexity"]["score"] == 23
    assert result.risk_score >= 30  # No facts must not force the score down to 29.
    assert any("No PR facts" in item for item in result.limitations)
    assert result.scoring_version == "risk-v1.1"
    assert db.get(RiskAssessment, result.id) is not None
    db.close()


def test_missing_graph_history_is_not_reported_as_zero_risk():
    db = make_session()
    change = ChangeRecord(title="Unknown topology", application_id=None, change_type="Pull Request", description="No app context", risk_score=20, risk_level="Low", status="AI analyzed")
    db.add(change); db.flush()
    analysis = ChangeIntelligenceAnalysis(
        change_record_id=change.id, provider="github", repository="owner/repo", external_number=3,
        external_url="https://github.com/owner/repo/pull/3", model_provider="ollama", model_name="test",
        heuristic_risk_score=20, heuristic_risk_level="Low", summary="Small change", semantic_change="Docs",
        change_categories=[], affected_components=[], potential_impacts=[], risk_signals=[],
        test_recommendations=[], open_questions=[], evidence=[{"file":"README.md", "additions":1, "deletions":0}],
        confidence=0.5, limitations=[],
    )
    db.add(analysis); db.commit()
    result = assess_change_risk(db, analysis.id)
    assert result.dimensions["dependency_impact"]["available"] is False
    assert result.dimensions["dependency_impact"]["score"] == 50
    assert result.dimensions["historical_risk"]["available"] is False
    assert result.dimensions["historical_risk"]["score"] == 50
    assert any("No application" in item for item in result.limitations)
    db.close()


def test_pr_facts_and_context_are_not_counted_as_changed_files(monkeypatch):
    monkeypatch.setattr("app.services.dependency_risk_service._ai_risk_interpretation", lambda *args: {"mode": "llm"})
    db = make_session()
    change = ChangeRecord(title="Change", change_type="Pull Request", description="d", risk_score=50, risk_level="High", status="AI analyzed")
    db.add(change); db.flush()
    analysis = ChangeIntelligenceAnalysis(
        change_record_id=change.id, provider="github", repository="owner/repo", external_number=15,
        external_url="https://example.com/15", model_provider="test", model_name="test",
        heuristic_risk_score=50, heuristic_risk_level="High", summary="Change", semantic_change="Change",
        change_categories=[], affected_components=[], potential_impacts=[], risk_signals=[], test_recommendations=[], open_questions=[],
        evidence=[{"file": "api.py", "additions": 8, "deletions": 0},
                  {"type": "pr_fact", "kind": "symbol_modified", "file": "api.py", "data": {}},
                  {"type": "dependent_source_file", "file": "tests/test_consumer.py"}], confidence=0.5, limitations=[])
    db.add(analysis); db.commit()
    result = assess_change_risk(db, analysis.id)
    assert result.dimensions["change_complexity"]["score"] == 21
    assert result.dimensions["test_coverage_risk"]["score"] == 80
    assert result.dimensions["change_complexity"]["source"] == "Saved PR diff"
    assert result.risk_score >= 30  # Compatible facts cannot suppress other risk signals.
    db.close()
