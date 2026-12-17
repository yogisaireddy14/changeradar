"""Persistent engineering knowledge ingestion and hybrid retrieval.

PostgreSQL stores document/chunk metadata and content. Chroma stores vectors.
Chroma is not an authorization system; every search is scoped using the
application_id filter before content is returned.
"""
from __future__ import annotations

import hashlib
from datetime import datetime, timezone

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.application import Application
from app.models.change_intelligence import ChangeIntelligenceAnalysis
from app.models.knowledge import KnowledgeChunk, KnowledgeDocument
from app.services.retrieval_metrics import calculate_retrieval_metrics


def _sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _get_store():
    from app.ai.retrieval.vector_store import get_vector_store
    return get_vector_store()


def _chunker():
    from langchain_text_splitters import RecursiveCharacterTextSplitter
    return RecursiveCharacterTextSplitter(
        chunk_size=settings.rag_chunk_size,
        chunk_overlap=settings.rag_chunk_overlap,
        separators=["\n\n", "\n", ". ", " ", ""],
    )


def ingest_document(
    db: Session,
    *,
    document_id: str,
    title: str,
    text: str,
    source: str,
    source_type: str = "document",
    application_id: str | None = None,
    version: int | None = None,
    metadata: dict | None = None,
) -> dict:
    if application_id and not db.get(Application, application_id):
        raise ValueError("Application not found.")

    content_hash = _sha256(text)
    existing = db.get(KnowledgeDocument, document_id)
    if existing and existing.content_hash == content_hash and existing.application_id == application_id and existing.source_type == source_type and existing.title == title and existing.source == source and (existing.metadata_json or {}) == (metadata or {}):
        if existing.indexing_status == "indexed":
            return {"id": existing.id, "version": existing.version, "chunks": db.query(KnowledgeChunk).filter_by(document_id=document_id, version=existing.version).count(), "status": "unchanged"}

    now = datetime.now(timezone.utc)
    new_version = version or ((existing.version + 1) if existing else 1)
    if existing:
        old_chunks = list(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id)).all())
        old_ids = [row.id for row in old_chunks]
        if old_ids:
            try:
                _get_store().delete(ids=old_ids)
            except Exception:
                # The document remains marked pending and can be reindexed.
                pass
        db.query(KnowledgeChunk).filter(KnowledgeChunk.document_id == document_id).delete(synchronize_session=False)
        existing.title = title
        existing.content = text
        existing.source = source
        existing.source_type = source_type
        existing.application_id = application_id
        existing.content_hash = content_hash
        existing.version = new_version
        existing.metadata_json = metadata or {}
        existing.indexing_status = "pending"
        existing.updated_at = now
        document = existing
    else:
        document = KnowledgeDocument(
            id=document_id,
            application_id=application_id,
            title=title,
            source=source,
            source_type=source_type,
            content=text,
            content_hash=content_hash,
            version=new_version,
            metadata_json=metadata or {},
            indexing_status="pending",
            created_at=now,
            updated_at=now,
        )
        db.add(document)

    from langchain_core.documents import Document
    pieces = _chunker().split_text(text)
    chunk_rows = []
    langchain_docs = []
    chunk_ids = []
    for index, piece in enumerate(pieces):
        chunk_id = _sha256(f"{document_id}:{new_version}:{index}")[:64]
        meta = {
            "document_id": document_id,
            "chunk_id": chunk_id,
            "application_id": application_id or "",
            "title": title,
            "source": source,
            "source_type": source_type,
            "version": new_version,
            "chunk_index": index,
            "content_hash": content_hash,
        }
        chunk_rows.append(KnowledgeChunk(
            id=chunk_id,
            document_id=document_id,
            application_id=application_id,
            version=new_version,
            chunk_index=index,
            content=piece,
            metadata_json=meta,
        ))
        langchain_docs.append(Document(page_content=piece, metadata=meta))
        chunk_ids.append(chunk_id)

    db.add_all(chunk_rows)
    db.commit()

    try:
        # Chroma add is not an upsert contract across all supported versions.
        # Delete deterministic IDs first so retries cannot leave stale vectors.
        if chunk_ids:
            _get_store().delete(ids=chunk_ids)
        _get_store().add_documents(langchain_docs, ids=chunk_ids)
        document.indexing_status = "indexed"
        db.commit()
    except Exception:
        document.indexing_status = "failed"
        db.commit()
        raise

    return {"id": document_id, "version": new_version, "chunks": len(chunk_rows), "status": "indexed"}


def list_documents(db: Session, application_id: str | None = None, limit: int = 100) -> list[dict]:
    stmt = select(KnowledgeDocument).order_by(KnowledgeDocument.updated_at.desc()).limit(limit)
    if application_id:
        stmt = stmt.where(or_(KnowledgeDocument.application_id == application_id, KnowledgeDocument.application_id.is_(None)))
    else:
        stmt = stmt.where(KnowledgeDocument.application_id.is_(None))
    rows = db.scalars(stmt).all()
    return [
        {
            "id": row.id,
            "title": row.title,
            "source": row.source,
            "source_type": row.source_type,
            "application_id": row.application_id,
            "version": row.version,
            "indexing_status": row.indexing_status,
            "metadata": row.metadata_json or {},
            "updated_at": row.updated_at,
        }
        for row in rows
    ]


def delete_document(db: Session, document_id: str) -> dict | bool:
    document = db.get(KnowledgeDocument, document_id)
    if not document:
        return False
    chunks = list(db.scalars(select(KnowledgeChunk).where(KnowledgeChunk.document_id == document_id)).all())
    ids = [row.id for row in chunks]
    vector_delete_warning = None
    if ids:
        try:
            _get_store().delete(ids=ids)
        except Exception as exc:
            # SQL metadata is the authorization/source-of-truth gate. Stale
            # vectors are filtered out of all search results by active chunk IDs.
            vector_delete_warning = type(exc).__name__
    db.query(KnowledgeChunk).filter(KnowledgeChunk.document_id == document_id).delete(synchronize_session=False)
    db.delete(document)
    db.commit()
    return {"deleted": True, "vector_cleanup_warning": vector_delete_warning}


def index_change_analysis(db: Session, analysis_id: str) -> dict:
    analysis = db.get(ChangeIntelligenceAnalysis, analysis_id)
    if not analysis:
        raise ValueError("Change analysis not found.")
    from app.models.application import ChangeRecord
    change = db.get(ChangeRecord, analysis.change_record_id)
    sections = [
        f"Pull request analysis: {analysis.repository} #{analysis.external_number}",
        f"Title: {change.title if change else analysis.repository}",
        f"Summary: {analysis.summary}",
        f"Semantic change: {analysis.semantic_change}",
        "Categories: " + ", ".join(analysis.change_categories or []),
        "Risk signals: " + "\n".join(analysis.risk_signals or []),
        "Test recommendations: " + "\n".join(analysis.test_recommendations or []),
        "Affected components: " + "\n".join(str(item) for item in (analysis.affected_components or [])),
        "Changed-file evidence: " + "\n".join(
            f"{item.get('file')}: {item.get('patch_excerpt') or 'Patch unavailable'}"
            for item in (analysis.evidence or [])
        ),
    ]
    return ingest_document(
        db,
        document_id=f"change-analysis:{analysis.id}",
        title=f"PR/MR {analysis.repository} #{analysis.external_number}",
        text="\n\n".join(sections),
        source=analysis.external_url,
        source_type="change_analysis",
        application_id=change.application_id if change else None,
        metadata={"provider": analysis.provider, "analysis_id": analysis.id},
    )


def _scope_filter(application_id: str | None) -> dict:
    if application_id:
        return {"$or": [{"application_id": ""}, {"application_id": application_id}]}
    return {"application_id": ""}


_ID_TOKEN = None


def bm25_tokens(text: str) -> list[str]:
    """Lowercased tokens without punctuation; compound identifiers (inc-2430, review-analysis-service, V2__x.sql)
    are kept whole *and* split into parts, so "INC-2430?" matches "INC-2430:" and "review-analysis" matches the service."""
    import re
    out = []
    for tok in re.findall(r"[a-z0-9]+(?:[-_./:][a-z0-9]+)*", text.lower()):
        out.append(tok)
        parts = [p for p in re.split(r"[-_./:]+", tok) if p]
        if len(parts) > 1:
            out.extend(parts)
    return out


def _identifiers(query: str) -> set[str]:
    """Exact identifiers in a question: incident/ticket ids, PR numbers, ADRs, file names, hyphenated service names."""
    import re
    ids = {t for t in re.findall(r"[a-z0-9]+(?:[-_./][a-z0-9]+)+", query.lower()) if any(ch.isdigit() for ch in t) or t.count("-") >= 1}
    ids |= {f"pr-{n}" for n in re.findall(r"#(\d{3,6})", query)}
    return {i.strip(".-") for i in ids if len(i) > 3}


def _title_ranking(query: str, docs: list) -> list:
    """Rank chunks by how well the question names their document (title / document id). Identifier hits dominate."""
    q_ids = _identifiers(query)
    q_tokens = {t for t in bm25_tokens(query) if len(t) > 2}
    scored = []
    for doc in docs:
        label = f"{doc.metadata.get('document_id', '')} {doc.metadata.get('title', '')}".lower()
        label_tokens = set(bm25_tokens(label))
        id_hits = sum(1 for i in q_ids if i in label or i.removesuffix("-service") in label_tokens)
        overlap = len(q_tokens & label_tokens)
        if id_hits or overlap >= 2:
            scored.append((3 * id_hits + overlap, -int(doc.metadata.get("chunk_index", 0) or 0), doc))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [d for _, _, d in scored]


def hybrid_search(
    db: Session,
    query: str,
    *,
    top_k: int = 5,
    application_id: str | None = None,
    source_types: list[str] | None = None,
    mode: str = "hybrid",
    rerank: bool | None = None,
    unique_documents: bool = False,
) -> list[dict]:
    """mode: hybrid (vector + BM25 with RRF), vector, keyword. rerank overrides RAG_RERANKER_ENABLED."""
    stmt = select(KnowledgeChunk).join(
        KnowledgeDocument, KnowledgeDocument.id == KnowledgeChunk.document_id
    ).where(KnowledgeDocument.indexing_status == "indexed")
    if application_id:
        stmt = stmt.where(or_(KnowledgeChunk.application_id == application_id, KnowledgeChunk.application_id.is_(None)))
    else:
        stmt = stmt.where(KnowledgeChunk.application_id.is_(None))
    if source_types:
        stmt = stmt.where(KnowledgeDocument.source_type.in_(source_types))
    chunks = list(db.scalars(stmt).all())
    if not chunks:
        return []

    from langchain_core.documents import Document
    docs = [
        Document(
            page_content=row.content,
            metadata={
                **(row.metadata_json or {}),
                "chunk_id": row.id,
                "document_id": row.document_id,
            },
        )
        for row in chunks
    ]

    # LangChain BM25 lexical retriever complements Chroma semantic retrieval.
    from langchain_community.retrievers import BM25Retriever
    bm25 = BM25Retriever.from_documents(docs, preprocess_func=bm25_tokens)
    bm25.k = max(top_k * 4, 20)
    lexical_docs = bm25.invoke(query) if mode in ("hybrid", "keyword") else []

    chroma_filter = _scope_filter(application_id)
    if source_types:
        chroma_filter = {
            "$and": [
                chroma_filter,
                {"source_type": {"$in": source_types}},
            ]
        }
    vector_docs = []
    if mode in ("hybrid", "vector"):
        try:
            vector_docs = _get_store().similarity_search(
                query, k=max(top_k * 4, 20), filter=chroma_filter,
            )
        except Exception:
            if mode == "vector":
                raise
            import logging
            logging.getLogger(__name__).warning(
                "Vector retrieval failed; using keyword retrieval for this search", exc_info=True
            )
    # SQL remains authoritative: stale vectors from interrupted upserts or
    # best-effort deletes are never allowed to surface in search results.
    active_chunk_ids = {row.id for row in chunks}
    vector_docs = [
        doc for doc in vector_docs
        if doc.metadata.get("chunk_id") in active_chunk_ids
    ]

    title_docs = _title_ranking(query, docs)[: max(top_k * 4, 20)] if mode in ("hybrid", "keyword") else []
    # Reciprocal Rank Fusion combines independent vector, lexical and title/identifier rankings.
    fused: dict[str, dict] = {}
    for rank, doc in enumerate(title_docs, start=1):
        key = doc.metadata.get("chunk_id")
        fused.setdefault(key, {"doc": doc, "score": 0.0, "vector_rank": None, "keyword_rank": None})
        fused[key]["score"] += 1.5 / (60 + rank)  # the document the question names is the strongest signal
        fused[key]["title_rank"] = rank
    for rank, doc in enumerate(vector_docs, start=1):
        key = doc.metadata.get("chunk_id")
        if not key:
            continue
        fused.setdefault(key, {"doc": doc, "score": 0.0, "vector_rank": None, "keyword_rank": None})
        fused[key]["score"] += 1.0 / (60 + rank)
        fused[key]["vector_rank"] = rank
    for rank, doc in enumerate(lexical_docs, start=1):
        key = doc.metadata.get("chunk_id")
        if not key:
            continue
        fused.setdefault(key, {"doc": doc, "score": 0.0, "vector_rank": None, "keyword_rank": None})
        fused[key]["score"] += 1.0 / (60 + rank)
        fused[key]["keyword_rank"] = rank

    ranked = sorted(fused.values(), key=lambda item: item["score"], reverse=True)

    use_reranker = settings.rag_reranker_enabled if rerank is None else rerank
    if use_reranker and ranked and settings.rag_reranker_provider == "lexical":
        ranked = _lexical_rerank(query, ranked[:max(top_k * 4, 20)])
    # Optional local cross-encoder reranking; no external/paid service.
    elif use_reranker and ranked:
        try:
            from sentence_transformers import CrossEncoder
            reranker = _get_reranker()
            pairs = [(query, item["doc"].page_content) for item in ranked[:max(top_k * 4, 20)]]
            scores = reranker.predict(pairs)
            ranked = [
                {**item, "rerank_score": float(score)}
                for item, score in zip(ranked[:len(scores)], scores)
            ]
            ranked.sort(key=lambda item: item["rerank_score"], reverse=True)
        except ImportError as exc:
            raise RuntimeError(
                "RAG_RERANKER_ENABLED=true requires the optional sentence-transformers package. "
                "Install it with: python -m pip install sentence-transformers"
            ) from exc

    output = []
    seen_documents = set()
    for item in ranked:
        doc = item["doc"]
        document_id = doc.metadata.get("document_id")
        if unique_documents:
            if document_id in seen_documents:
                continue
            seen_documents.add(document_id)
        if len(output) >= top_k:
            break
        meta = doc.metadata
        output.append({
            "document_id": meta.get("document_id"),
            "chunk_id": meta.get("chunk_id"),
            "title": meta.get("title", "Untitled"),
            "source": meta.get("source", "unknown"),
            "source_type": meta.get("source_type", "document"),
            "application_id": meta.get("application_id") or None,
            "version": meta.get("version", 1),
            "chunk_index": meta.get("chunk_index", 0),
            "rrf_score": round(item["score"], 6),
            "vector_rank": item.get("vector_rank"),
            "keyword_rank": item.get("keyword_rank"),
            "rerank_score": item.get("rerank_score"),
            "text": doc.page_content,
        })
    return output


def _lexical_rerank(query: str, ranked: list[dict]) -> list[dict]:
    """Offline reranker: query-term coverage, bigram overlap and fused rank (used when no cross-encoder is available)."""
    import re
    def toks(t):
        return [w for w in re.findall(r"[a-z0-9]+", t.lower()) if len(w) > 2]
    q = toks(query)
    qs, qb = set(q), {f"{a} {b}" for a, b in zip(q, q[1:])}
    max_score = max((item["score"] for item in ranked), default=1.0) or 1.0
    out = []
    for item in ranked:
        d = toks(item["doc"].page_content + " " + str(item["doc"].metadata.get("title", "")))
        ds, db_ = set(d), {f"{a} {b}" for a, b in zip(d, d[1:])}
        coverage = len(qs & ds) / max(1, len(qs))
        bigrams = len(qb & db_) / max(1, len(qb)) if qb else 0.0
        out.append({**item, "rerank_score": round(0.55 * coverage + 0.2 * bigrams + 0.25 * item["score"] / max_score, 6)})
    out.sort(key=lambda item: item["rerank_score"], reverse=True)
    return out


def evaluate_retrieval(
    db: Session,
    cases: list[dict],
    *,
    top_k: int = 5,
    application_id: str | None = None,
    mode: str = "hybrid",
    rerank: bool | None = None,
) -> dict:
    ranked_cases = []
    for case in cases:
        results = hybrid_search(
            db,
            case["query"],
            top_k=top_k,
            application_id=application_id,
            mode=mode,
            rerank=rerank,
        )
        ranked_cases.append({
            "retrieved_document_ids": [row["document_id"] for row in results],
            "relevant_document_ids": case["relevant_document_ids"],
        })
    metrics = calculate_retrieval_metrics(ranked_cases, top_k=top_k)
    metrics["strategy"] = {"mode": mode, "rerank": settings.rag_reranker_enabled if rerank is None else rerank,
                           "reranker": settings.rag_reranker_provider if (settings.rag_reranker_enabled if rerank is None else rerank) else None,
                           "embedding_provider": settings.embedding_provider, "embedding_model": settings.embedding_model}
    return metrics


def compare_retrieval_strategies(db: Session, cases: list[dict], *, top_k: int = 5, application_id: str | None = None) -> dict:
    strategies = {"vector": ("vector", False), "keyword_bm25": ("keyword", False), "hybrid_rrf": ("hybrid", False), "hybrid_rrf_rerank": ("hybrid", True)}
    return {name: evaluate_retrieval(db, cases, top_k=top_k, application_id=application_id, mode=m, rerank=r) for name, (m, r) in strategies.items()}


_reranker = None


def _get_reranker():
    global _reranker
    if _reranker is None:
        from sentence_transformers import CrossEncoder
        _reranker = CrossEncoder(settings.rag_reranker_model)
    return _reranker
