from app.services.deepeval_quality import evaluate_answer


def test_deepeval_scores_using_configured_model(monkeypatch):
    from app.ai import llm_gateway
    from deepeval import metrics
    monkeypatch.setattr(llm_gateway, "llm_status", lambda: {"available": True, "model": "test"})
    class Metric:
        def __init__(self, **kwargs):
            self.score, self.reason = 0.75, "supported"
        def measure(self, case, **kwargs):
            assert case.input == "Question"
            assert case.actual_output == "Answer"
            assert case.retrieval_context == ["Source"]
    monkeypatch.setattr(metrics, "AnswerRelevancyMetric", Metric)
    monkeypatch.setattr(metrics, "FaithfulnessMetric", Metric)
    result = evaluate_answer("Question", "Answer", [{"excerpt": "Source"}])
    assert result["metrics"] == {"deepeval_relevancy": 0.75, "faithfulness": 0.75}
    assert result["error"] is None


def test_deepeval_unavailable_does_not_invent_scores(monkeypatch):
    from app.ai import llm_gateway
    monkeypatch.setattr(llm_gateway, "llm_status", lambda: {"available": False})
    result = evaluate_answer("Question", "Answer", [])
    assert result["metrics"] == {}
    assert result["error"]


def test_deepeval_context_recall_uses_all_retrieved_sources(monkeypatch):
    from app.ai import llm_gateway
    from deepeval import metrics
    monkeypatch.setattr(llm_gateway, "llm_status", lambda: {"available": True, "model": "test"})
    class Basic:
        def __init__(self, **kwargs):
            self.score, self.reason = 0.8, "supported"
        def measure(self, case, **kwargs):
            pass
    class Recall(Basic):
        def measure(self, case, **kwargs):
            assert case.expected_output == "Expected"
            assert case.retrieval_context == ["Cited", "Uncited"]
    monkeypatch.setattr(metrics, "AnswerRelevancyMetric", Basic)
    monkeypatch.setattr(metrics, "FaithfulnessMetric", Basic)
    monkeypatch.setattr(metrics, "ContextualRecallMetric", Recall)
    monkeypatch.setattr(metrics, "GEval", Basic)
    result = evaluate_answer("Question", "Answer", [{"excerpt": "Cited"}], "Expected", [{"excerpt": "Cited"}, {"excerpt": "Uncited"}])
    assert result["metrics"]["context_recall"] == 0.8


def test_geval_uses_reference_and_required_facts(monkeypatch):
    from app.ai import llm_gateway
    from deepeval import metrics
    monkeypatch.setattr(llm_gateway, "llm_status", lambda: {"available": True, "model": "test"})
    captured = {}
    class Basic:
        def __init__(self, **kwargs):
            self.name = kwargs.get("name", "other")
            self.score, self.reason = 0.8, "reason"
        def measure(self, case, **kwargs):
            captured[self.name] = case.expected_output
    monkeypatch.setattr(metrics, "AnswerRelevancyMetric", Basic)
    monkeypatch.setattr(metrics, "FaithfulnessMetric", Basic)
    monkeypatch.setattr(metrics, "ContextualRecallMetric", Basic)
    monkeypatch.setattr(metrics, "GEval", Basic)
    result = evaluate_answer("Question", "Answer", [{"excerpt": "Source"}], "Reference", required_facts=["Fact one", "Fact two"])
    assert captured["Correctness"] == "Reference"
    assert captured["Fact recall"] == "Fact one\nFact two"
    assert result["metrics"]["answer_correctness"] == 0.8
    assert result["metrics"]["fact_recall"] == 0.8