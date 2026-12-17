"""Agent review: specialists give their own view, and the conclusion is written, not glued together."""
import json

from app.ai.agents import release_intelligence as ri

EVIDENCE = {"pull_request": 7, "title": "Remove currency from OrderCreated", "summary": "This PR removes the required currency field from the OrderCreated event schema.",
            "semantic_change": "OrderCreated loses currency.", "pr_facts": [{"id": "F1", "kind": "event_field_removed", "file": "contracts/events/OrderCreated.json",
            "symbol": "currency", "line": None, "detail": "OrderCreated event loses currency; consumed by billing-service", "data": {}}],
            "evidence": [{"file": "contracts/events/OrderCreated.json"}]}


def test_restated_description_is_detected():
    assert ri.repeats_description("This PR removes the currency field from the OrderCreated event schema.", EVIDENCE["summary"])
    assert not ri.repeats_description("High: billing-service still reads currency and is not updated in this PR.", EVIDENCE["summary"])


def test_specialist_that_repeats_the_pr_is_asked_again(monkeypatch):
    calls = []

    class Model:
        model_name = "fake:structured"

        def invoke(self, prompt):
            calls.append(str(prompt))
            summary = EVIDENCE["summary"] if len(calls) == 1 else "High: billing-service consumes OrderCreated [F1] and is not updated."
            return ri.SpecialistResult(summary=summary, findings=["contracts/events/OrderCreated.json loses currency [F1]"], confidence=0.8)

    monkeypatch.setattr(ri, "get_structured_output_model", lambda role, schema: Model())
    out = ri._make_specialist("risk")({"evidence": EVIDENCE})
    assert len(calls) == 2 and "previous summary only restated" in calls[1]
    assert out["risk"]["summary"].startswith("High:") and out["modes"]["risk"] == "llm"


def test_conclusion_is_written_by_the_model_from_the_specialists(monkeypatch):
    parts = {"risk": {"summary": "High: billing-service is not updated.", "findings": [], "recommendations": ["Keep currency for one release"], "confidence": 0.8}}
    monkeypatch.setattr("app.ai.llm_gateway.complete", lambda *a, **k: (json.dumps(
        {"summary": "No-go: billing-service still reads currency from OrderCreated. Keep currency for one release, then remove it."}), "fake:model"))
    text, note = ri._overall_summary(parts, EVIDENCE, [])
    assert text.startswith("No-go") and "fake:model" in note


def test_without_a_model_the_conclusion_says_so(monkeypatch):
    parts = {"risk": {"summary": "High: billing-service is not updated.", "confidence": 0.8}}
    monkeypatch.setattr("app.ai.llm_gateway.complete", lambda *a, **k: (None, None))
    text, note = ri._overall_summary(parts, EVIDENCE, [])
    assert text.startswith("risk: High") and "No model available" in note
