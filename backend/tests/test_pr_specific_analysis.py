"""PR-specific analysis on a real multi-language git repository (reference commerce, local_git provider).

Every assertion checks a fact that exists only in the given PR: file names, routes, field names, status codes.
"""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REPO = "changeradar-reference/reference-commerce"


@pytest.fixture(scope="module")
def adapter(tmp_path_factory):
    from app.integrations.adapters.local_git import LocalGitAdapter

    root = tmp_path_factory.mktemp("git")
    subprocess.run([sys.executable, str(ROOT / "reference-app" / "scripts" / "create_pr_scenario.py"), str(root)], check=True, capture_output=True)
    return LocalGitAdapter(roots=str(root))


def _facts(adapter, number):
    from app.services.change_intelligence_service import _caller_contract_facts, _collect_pr_fact_inputs
    from app.services.pr_facts import collect_pr_facts

    snapshot = adapter.get_pull_request(REPO, number)
    inputs, _ = _collect_pr_fact_inputs(adapter, REPO, snapshot)
    facts = collect_pr_facts(inputs)
    extra, _ = _caller_contract_facts(adapter, REPO, snapshot, facts, inputs)
    return snapshot, facts + extra


def test_local_git_lists_branch_prs_read_only(adapter):
    prs = {p.number: p for p in adapter.list_pull_requests(REPO)}
    assert {101, 102} <= set(prs)
    snap = adapter.get_pull_request(REPO, 102)
    assert snap.target_branch == "main" and [f.filename for f in snap.changed_files] == ["services/payment/server.js"]
    assert "currency" in snap.changed_files[0].patch
    with pytest.raises(ValueError):
        adapter.get_pull_request("../etc", 1)


def test_provider_only_change_flags_python_caller_contract_gap(adapter):
    _, facts = _facts(adapter, 102)
    kinds = {f["kind"] for f in facts}
    assert "validation_added" in kinds or "error_path_added" in kinds
    gaps = [f for f in facts if f["kind"] == "caller_contract_gap"]
    assert gaps, facts
    gap = gaps[0]
    assert gap["file"] == "services/order/main.py" or "services/order/main.py" in gap["detail"]
    assert "currency" in gap["detail"] and "/api/payments/charge" in gap["detail"]


def test_consistent_cross_language_change_reports_updated_caller(adapter):
    snap, facts = _facts(adapter, 101)
    paths = {f.filename for f in snap.changed_files}
    assert {"services/payment/server.js", "services/order/main.py"} <= paths
    assert not [f for f in facts if f["kind"] == "caller_contract_gap"]
    assert any(f["kind"] == "caller_updated_in_pr" and "currency" in f["detail"] for f in facts)


def test_fact_based_output_is_grounded_in_this_pr(adapter):
    from app.services.pr_analysis_builder import build_fact_based_output
    from app.services.pr_facts import fact_tokens, is_grounded

    snap, facts = _facts(adapter, 102)
    paths = [f.filename for f in snap.changed_files]
    out = build_fact_based_output(number=102, title=snap.title, facts=facts, changed_paths=paths, path_components={}, reason="test")
    tokens = fact_tokens(facts, paths)
    assert "102" in out.summary or "payment" in out.summary
    assert out.test_recommendations and out.risk_signals
    for text in [out.summary, *out.test_recommendations, *out.risk_signals, *out.open_questions]:
        assert is_grounded(text, tokens), text
    assert not is_grounded("Ensure adequate unit test coverage and follow best practices.", tokens)


def test_analyze_endpoint_returns_grounded_fallback_when_model_is_unavailable(adapter, monkeypatch):
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.ai import llm_gateway
    from app.core.config import settings
    from app.db.base import Base
    from app.db.session import get_db, import_all_models
    from app.main import app
    from app.models.integration import IntegrationConnection

    import_all_models()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, expire_on_commit=False)

    def override_db():
        with session_factory() as db:
            yield db

    monkeypatch.setattr(settings, "ai_deterministic_fallback", True)
    monkeypatch.setattr(settings, "ai_review_enabled", False)
    monkeypatch.setattr(settings, "llm_api_key", "")
    monkeypatch.setattr(settings, "coding_llm_api_key", "")
    monkeypatch.setattr(settings, "local_git_roots", str(adapter.roots[0]))
    monkeypatch.setattr(llm_gateway, "llm_status", lambda *a, **k: {"configured": False, "available": False, "model": None, "error": None})
    app.dependency_overrides[get_db] = override_db
    try:
        with session_factory() as db:
            integration = IntegrationConnection(provider="local_git", name="analysis regression", enabled=True,
                                                status="Connected", base_url=str(adapter.roots[0]))
            db.add(integration)
            db.commit()
            integration_id = integration.id
        response = TestClient(app).post("/api/v1/change-intelligence/analyze", json={
            "integration_id": integration_id, "repository": REPO, "number": 102,
        })
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["model_provider"] == "deterministic"
        assert "services/payment/server.js" in result["summary"]
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
