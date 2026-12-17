import pytest

from app.services.retrieval_metrics import calculate_retrieval_metrics


def test_retrieval_metrics_are_calculated_from_relevant_ranks():
    result = calculate_retrieval_metrics(
        [
            {"retrieved_document_ids": ["doc-a", "doc-b", "doc-c"], "relevant_document_ids": ["doc-b", "doc-c"]},
            {"retrieved_document_ids": ["doc-x", "doc-y"], "relevant_document_ids": ["doc-z"]},
        ],
        top_k=3,
    )
    assert result["case_count"] == 2
    assert result["hit_rate_at_k"] == 0.5
    assert result["precision_at_k"] == pytest.approx(1 / 3, abs=0.0001)
    assert result["recall_at_k"] == 0.5
    assert result["mrr_at_k"] == 0.25


def test_retrieval_metrics_reject_empty_evaluation_set():
    with pytest.raises(ValueError):
        calculate_retrieval_metrics([], top_k=5)
