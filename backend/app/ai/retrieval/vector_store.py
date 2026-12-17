from pathlib import Path

from langchain_chroma import Chroma

from app.ai.models.embeddings import get_embedding_model
from app.core.config import settings

_vector_store = None


def get_vector_store() -> Chroma:
    global _vector_store
    if _vector_store is None:
        persist_path = Path(settings.chroma_persist_directory)
        persist_path.mkdir(parents=True, exist_ok=True)
        _vector_store = Chroma(
            collection_name=settings.chroma_collection_name,
            persist_directory=str(persist_path),
            embedding_function=get_embedding_model(),
            collection_metadata={
                "hnsw:space": "cosine",
                "embedding_provider": settings.embedding_provider,
                "embedding_model": settings.embedding_model,
            },
        )
        metadata = _vector_store._collection.metadata or {}
        stored_provider = metadata.get("embedding_provider")
        stored_model = metadata.get("embedding_model")
        if stored_provider and stored_provider != settings.embedding_provider:
            _vector_store = None
            raise RuntimeError(
                "The configured Chroma collection was created with a different embedding provider. "
                "Use a new CHROMA_COLLECTION_NAME and re-index the documents."
            )
        if stored_model and stored_model != settings.embedding_model:
            _vector_store = None
            raise RuntimeError(
                "The configured Chroma collection was created with a different embedding model. "
                "Use a new CHROMA_COLLECTION_NAME and re-index the documents."
            )
    return _vector_store


def reset_vector_store_for_tests() -> None:
    global _vector_store
    _vector_store = None


def get_vector_store_status() -> dict:
    try:
        store = get_vector_store()
        return {
            "status": "ok",
            "provider": "LangChain Chroma",
            "collection": settings.chroma_collection_name,
            "document_count": store._collection.count(),
            "persist_directory": settings.chroma_persist_directory,
            "embedding_provider": settings.embedding_provider,
            "embedding_model": settings.embedding_model,
            "reranker_enabled": settings.rag_reranker_enabled,
        }
    except Exception as exc:
        return {
            "status": "error",
            "provider": "LangChain Chroma",
            "collection": settings.chroma_collection_name,
            "embedding_provider": settings.embedding_provider,
            "embedding_model": settings.embedding_model,
            "error": str(exc),
        }
