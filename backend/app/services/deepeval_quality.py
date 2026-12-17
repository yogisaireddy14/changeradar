"""DeepEval metrics backed by ChangeRadar's configured general-purpose model."""
from __future__ import annotations


def evaluate_answer(question: str, answer: str, sources: list[dict], expected: str | None = None, retrieved_sources: list[dict] | None = None, required_facts: list[str] | None = None) -> dict:
    """Return independent judge scores; unavailable metrics are never treated as passes."""
    from app.ai.llm_gateway import complete, llm_status
    status = llm_status()
    if not status.get("available"):
        return {"metrics": {}, "reasons": {}, "error": "Configured evaluation model is unavailable."}
    try:
        from deepeval.models import DeepEvalBaseLLM
        from deepeval.metrics import AnswerRelevancyMetric, FaithfulnessMetric, ContextualRecallMetric, GEval
        from deepeval.test_case import LLMTestCase, LLMTestCaseParams

        class Judge(DeepEvalBaseLLM):
            def load_model(self, *args, **kwargs):
                return None

            def generate(self, prompt, *args, **kwargs):
                text, _ = complete("Follow the evaluation instructions and return the requested JSON.", prompt, purpose="quality_deepeval")
                if not text:
                    raise RuntimeError("Evaluation model returned no response.")
                schema = kwargs.get("schema")
                if schema is not None:
                    from deepeval.metrics.utils import trimAndLoadJson
                    return schema.model_validate(trimAndLoadJson(text))
                return text

            async def a_generate(self, prompt, *args, **kwargs):
                return self.generate(prompt, *args, **kwargs)

            def get_model_name(self, *args, **kwargs):
                return status.get("model") or "configured model"

        context = [str(s.get("excerpt") or "") for s in sources if s.get("excerpt")]
        case = LLMTestCase(input=question, actual_output=answer, retrieval_context=context or None)
        retrieved = [str(s.get("excerpt") or "") for s in (retrieved_sources if retrieved_sources is not None else sources) if s.get("excerpt")]
        judge = Judge()
        metrics = [("deepeval_relevancy", AnswerRelevancyMetric(model=judge, async_mode=False), case)]
        if context:
            metrics.append(("faithfulness", FaithfulnessMetric(model=judge, async_mode=False), case))
        if expected and retrieved:
            recall_case = LLMTestCase(input=question, actual_output=answer, expected_output=expected, retrieval_context=retrieved)
            metrics.append(("context_recall", ContextualRecallMetric(model=judge, async_mode=False), recall_case))
        if expected:
            reference_case = LLMTestCase(input=question, actual_output=answer, expected_output=expected)
            metrics.append(("answer_correctness", GEval(name="Correctness", criteria="Compare the answer to the reference for factual correctness. Accept equivalent wording and penalize contradictions and omitted key facts.", evaluation_params=[LLMTestCaseParams.INPUT, LLMTestCaseParams.ACTUAL_OUTPUT, LLMTestCaseParams.EXPECTED_OUTPUT], model=judge, async_mode=False), reference_case))
        if required_facts:
            facts_case = LLMTestCase(input=question, actual_output=answer, expected_output="\n".join(required_facts))
            metrics.append(("fact_recall", GEval(name="Fact recall", criteria="Measure how many required facts in the expected output are conveyed by the answer. Give the maximum score when all required facts are present, even if the answer includes additional relevant information. Accept paraphrases and reduce the score for missing facts.", evaluation_params=[LLMTestCaseParams.ACTUAL_OUTPUT, LLMTestCaseParams.EXPECTED_OUTPUT], model=judge, async_mode=False), facts_case))
        scores, reasons, errors = {}, {}, []
        for name, metric, metric_case in metrics:
            try:
                metric.measure(metric_case, _show_indicator=False)
                scores[name] = metric.score
                reasons[name] = metric.reason
            except Exception as exc:
                errors.append(f"{name}: {type(exc).__name__}")
        if expected and not retrieved:
            errors.append("Context recall unavailable: no retrieved source excerpts.")
        if not context:
            errors.append("Faithfulness unavailable: no source excerpts.")
        return {"metrics": scores, "reasons": reasons, "error": "; ".join(errors) or None}
    except Exception as exc:
        return {"metrics": {}, "reasons": {}, "error": f"DeepEval unavailable: {type(exc).__name__}"}
