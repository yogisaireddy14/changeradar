from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session
from sqlalchemy import select

from app.core.config import settings
from app.models.knowledge_evaluation import KnowledgeEvaluationRun

from app.db.session import get_db
from app.schemas.knowledge import (
    KnowledgeDocumentCreate,
    KnowledgeEvaluationRequest,
    KnowledgeQuery,
)
from app.services.knowledge_service import (
    delete_document,
    evaluate_retrieval,
    hybrid_search,
    index_change_analysis,
    ingest_document,
    list_documents,
    compare_retrieval_strategies,
)

router = APIRouter(prefix="/knowledge", tags=["engineering-knowledge"])


@router.post("/documents")
def create_knowledge_document(payload: KnowledgeDocumentCreate, db: Session = Depends(get_db)):
    try:
        return ingest_document(
            db,
            document_id=payload.id,
            title=payload.title,
            text=payload.text,
            source=payload.source,
            source_type=payload.source_type,
            application_id=payload.application_id,
            version=payload.version,
            metadata=payload.metadata,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=f"Knowledge indexing failed: {type(exc).__name__}: {exc}") from exc


@router.get("/documents")
def get_knowledge_documents(
    application_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    return list_documents(db, application_id=application_id, limit=limit)


@router.get("/documents/{document_id}")
def get_knowledge_document(
    document_id: str,
    application_id: str | None = None,
    db: Session = Depends(get_db),
):
    """Read a Knowledge document only within the selected application or shared scope."""
    from app.models.knowledge import KnowledgeDocument
    document = db.get(KnowledgeDocument, document_id)
    if document is None or (document.application_id is not None and document.application_id != application_id):
        raise HTTPException(status_code=404, detail="Knowledge document not found.")
    return {
        "id": document.id, "title": document.title, "source": document.source,
        "source_type": document.source_type, "application_id": document.application_id,
        "version": document.version, "indexing_status": document.indexing_status,
        "content": document.content, "updated_at": document.updated_at,
    }

@router.delete("/documents/{document_id}")
def remove_knowledge_document(document_id: str, db: Session = Depends(get_db)):
    result = delete_document(db, document_id)
    if not result:
        raise HTTPException(status_code=404, detail="Knowledge document not found")
    return {"status": "deleted", "id": document_id, "vector_cleanup_warning": result.get("vector_cleanup_warning")}


@router.post("/index/change-analysis/{analysis_id}")
def index_existing_change_analysis(analysis_id: str, db: Session = Depends(get_db)):
    try:
        return index_change_analysis(db, analysis_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=503, detail=f"Change analysis indexing failed: {type(exc).__name__}: {exc}") from exc


@router.post("/search")
def query_knowledge(payload: KnowledgeQuery, db: Session = Depends(get_db)):
    try:
        matches = hybrid_search(
            db,
            payload.query,
            top_k=payload.top_k,
            application_id=payload.application_id,
            source_types=payload.source_types,
            unique_documents=payload.unique_documents,
        )
        return {
            "query": payload.query,
            "matches": matches,
            "retrieval": "Chroma semantic + LangChain BM25 + Reciprocal Rank Fusion",
            "reranker_enabled": settings.rag_reranker_enabled,
        }
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Knowledge retrieval failed: {type(exc).__name__}: {exc}") from exc


@router.post("/evaluate")
def evaluate_knowledge_retrieval(payload: KnowledgeEvaluationRequest, db: Session = Depends(get_db)):
    try:
        metrics = evaluate_retrieval(
            db,
            [case.model_dump() for case in payload.cases],
            top_k=payload.top_k,
            application_id=payload.application_id,
        )
        run = KnowledgeEvaluationRun(
            application_id=payload.application_id,
            case_count=metrics["case_count"],
            top_k=metrics["top_k"],
            metrics_json=metrics,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return {"run_id": run.id, **metrics, "created_at": run.created_at}
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Retrieval evaluation failed: {type(exc).__name__}: {exc}") from exc


@router.get("/evaluations")
def list_knowledge_evaluations(
    application_id: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    stmt = select(KnowledgeEvaluationRun).order_by(KnowledgeEvaluationRun.created_at.desc()).limit(limit)
    if application_id:
        stmt = stmt.where(KnowledgeEvaluationRun.application_id == application_id)
    else:
        stmt = stmt.where(KnowledgeEvaluationRun.application_id.is_(None))
    rows = db.scalars(stmt).all()
    return [
        {
            "id": row.id,
            "application_id": row.application_id,
            "case_count": row.case_count,
            "top_k": row.top_k,
            "metrics": row.metrics_json,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.post("/documents/upload")
async def upload_knowledge_document(
    file: UploadFile = File(...),
    source_type: str = Form("document"),
    application_id: str | None = Form(None),
    document_id: str | None = Form(None),
    title: str | None = Form(None),
    category: str | None = Form(None),
    db: Session = Depends(get_db),
):
    """Ingest a PDF, DOCX, Markdown, text or source file. ``category`` labels the knowledge area (architecture, api, incidents…)."""
    import re
    from app.ai.document_processing.loaders import MAX_UPLOAD_BYTES, UnsupportedDocument, extract_text
    if source_type not in {"document", "code", "incident", "runbook", "architecture"}:
        raise HTTPException(status_code=422, detail="Invalid source_type.")
    data = await file.read(MAX_UPLOAD_BYTES + 1)
    try:
        text, meta = extract_text(file.filename or "upload.txt", data)
    except UnsupportedDocument as exc:
        raise HTTPException(status_code=415, detail=str(exc)) from exc
    doc_id = document_id or re.sub(r"[^A-Za-z0-9_.-]", "-", file.filename or "upload")[:200]
    if category:
        if not re.fullmatch(r"[a-z][a-z0-9-]{1,40}", category):
            raise HTTPException(status_code=422, detail="Invalid category.")
        meta = {**meta, "category": category}
    try:
        result = ingest_document(db, document_id=doc_id, title=title or (file.filename or doc_id), text=text,
                                 source=f"upload:{file.filename}", source_type=source_type, application_id=application_id or None, metadata=meta)
        return {**result, "metadata": meta, "characters": len(text)}
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/evaluate/compare")
def compare_knowledge_strategies(payload: KnowledgeEvaluationRequest, db: Session = Depends(get_db)):
    """Evaluate the same labelled cases with vector, BM25, hybrid RRF and hybrid RRF + reranking; store each run."""
    results = compare_retrieval_strategies(db, [c.model_dump() for c in payload.cases], top_k=payload.top_k, application_id=payload.application_id)
    for name, metrics in results.items():
        db.add(KnowledgeEvaluationRun(application_id=payload.application_id, case_count=metrics["case_count"], top_k=metrics["top_k"],
                                      metrics_json={**metrics, "strategy_name": name}))
    db.commit()
    return {"strategies": results}
