from types import SimpleNamespace

from app.services.deployment_strategy import enrich_release_plan


def sample():
    plan = {"pr": "shop/repo#12", "summary": "Do not deploy.", "decision": "blocked", "strategy": "canary",
            "blockers": [{"fact": "F1", "file": "payment.py", "problem": "currency required", "fix": ["Keep currency optional"]}],
            "prerequisites": [], "solutions": []}
    analysis = SimpleNamespace(summary="Payment now requires currency", evidence=[{"type": "pr_fact", "id": "F1", "file": "payment.py", "detail": "currency required"}])
    return plan, analysis


def test_release_guidance_keeps_decision_and_adds_specific_suggestion(monkeypatch):
    from app.ai import llm_gateway
    monkeypatch.setattr(llm_gateway, "complete", lambda *a, **kw: ('{"summary":"Payment now requires currency.","suggestions":[{"index":0,"fix":"Default currency for existing callers."},{"index":99,"fix":"ignore"}]}', "test"))
    plan, analysis = sample()
    result = enrich_release_plan(plan, analysis)
    assert result["decision"] == "blocked" and result["strategy"] == "canary"
    assert "Payment now requires currency" in result["summary"]
    assert result["blockers"][0]["fix"] == ["Keep currency optional"]
    assert result["blockers"][0]["ai_fix"] == ["Default currency for existing callers."]
    assert result["guidance_generation"]["mode"] == "llm"


def test_release_guidance_falls_back_when_invalid(monkeypatch):
    from app.ai import llm_gateway
    monkeypatch.setattr(llm_gateway, "complete", lambda *a, **kw: ("not json", "test"))
    plan, analysis = sample()
    result = enrich_release_plan(plan, analysis)
    assert result["summary"] == "Do not deploy."
    assert result["blockers"][0]["fix"] == ["Keep currency optional"]
    assert result["guidance_generation"]["mode"] == "deterministic"


def test_release_guidance_adds_per_finding_ai_summary(monkeypatch):
    from app.ai import llm_gateway
    monkeypatch.setattr(llm_gateway, "complete", lambda *a, **kw: (
        '{"summary":"Payment now requires currency.","suggestions":[{"index":0,'
        '"explanation":"Existing callers may fail if they omit currency.",'
        '"fix":["Allow the old request format."],"verify":["Test an old client."]}]}',
        "openai_compatible:genailab-maas-gpt-5.3-codex"))
    plan, analysis = sample()
    item = enrich_release_plan(plan, analysis)["blockers"][0]
    assert item["ai_explanation"] == "Existing callers may fail if they omit currency."
    assert "codex" in item["ai_explanation_model"]
    assert item["ai_verify"] == ["Test an old client."]


def test_ai_finding_keeps_original_guidance_when_explained(monkeypatch):
    from app.ai import llm_gateway
    monkeypatch.setattr(llm_gateway, "complete", lambda *a, **kw: (
        '{"summary":"Payment change.","suggestions":[{"index":0,"explanation":"Possible compatibility issue.",'
        '"fix":["Overwrite"],"verify":["Overwrite"]}]}', "test-model"))
    plan, analysis = sample()
    plan["blockers"][0].update(source="ai", verify=["Existing check"])
    item = enrich_release_plan(plan, analysis)["blockers"][0]
    assert item["ai_explanation"] == "Possible compatibility issue."
    assert item["fix"] == ["Keep currency optional"] and item["verify"] == ["Existing check"]
    assert item["ai_fix"] == ["Overwrite"] and item["ai_verify"] == ["Overwrite"]


def test_guidance_drops_unsupported_service_and_keeps_rule(monkeypatch):
    from app.ai import llm_gateway
    monkeypatch.setattr(llm_gateway, "complete", lambda *a, **kw: (
        '{"summary":"Payment change.","suggestions":[{"index":0,'
        '"explanation":"billing-service will fail.","fix":["Update billing-service."],'
        '"verify":["Test the existing payment flow."]}]}', "test-model"))
    plan, analysis = sample()
    item = enrich_release_plan(plan, analysis)["blockers"][0]
    assert "ai_explanation" not in item
    assert "ai_fix" not in item
    assert item["fix"] == ["Keep currency optional"]
    assert item["ai_verify"] == ["Test the existing payment flow."]
