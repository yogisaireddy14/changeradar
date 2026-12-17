"""Pure retrieval evaluation metrics; independent of vector/LLM clients."""


def calculate_retrieval_metrics(ranked_cases: list[dict], *, top_k: int = 5) -> dict:
    if not ranked_cases:
        raise ValueError("At least one retrieval evaluation case is required.")
    if top_k < 1:
        raise ValueError("top_k must be positive.")

    reciprocal_ranks = []
    precisions = []
    recalls = []
    hits = 0
    for case in ranked_cases:
        retrieved = case["retrieved_document_ids"][:top_k]
        relevant = set(case["relevant_document_ids"])
        relevant_retrieved = [doc_id for doc_id in retrieved if doc_id in relevant]
        hits += int(bool(relevant_retrieved))
        precisions.append(len(relevant_retrieved) / top_k)
        recalls.append(len(relevant_retrieved) / max(len(relevant), 1))
        first_relevant_rank = next(
            (index for index, doc_id in enumerate(retrieved, start=1) if doc_id in relevant),
            None,
        )
        reciprocal_ranks.append(1.0 / first_relevant_rank if first_relevant_rank else 0.0)

    count = len(ranked_cases)
    return {
        "case_count": count,
        "top_k": top_k,
        "hit_rate_at_k": round(hits / count, 4),
        "precision_at_k": round(sum(precisions) / count, 4),
        "recall_at_k": round(sum(recalls) / count, 4),
        "mrr_at_k": round(sum(reciprocal_ranks) / count, 4),
        "evaluation_note": "Evaluate against a separately curated query set. Do not index locked golden-dataset test records into the retrieval corpus.",
    }
