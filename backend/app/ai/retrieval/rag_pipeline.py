"""LangChain-native Chroma ingestion and similarity retrieval helpers."""
from app.ai.retrieval.retrievers import get_similarity_retriever
from app.ai.retrieval.vector_store import get_vector_store


def add_knowledge(document_id: str, text: str, source: str) -> None:
    store = get_vector_store()
    # Idempotent document ID: remove an earlier copy, then use LangChain's
    # VectorStore API (never call the native Chroma collection directly).
    try:
        store.delete(ids=[document_id])
    except Exception:
        pass
    store.add_texts(
        texts=[text],
        metadatas=[{"source": source, "document_id": document_id, "chunk_id": document_id, "application_id": ""}],
        ids=[document_id],
    )


def search_knowledge(query: str, top_k: int = 5) -> list[dict]:
    docs = get_similarity_retriever(top_k).invoke(query)
    return [
        {
            "id": doc.metadata.get("document_id"),
            "text": doc.page_content,
            "metadata": doc.metadata,
        }
        for doc in docs
    ]
