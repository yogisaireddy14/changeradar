"""Backward-compatible service facade for the LangChain Chroma store."""
from app.ai.retrieval.vector_store import get_vector_store, get_vector_store_status


def get_vector_collection():
    return get_vector_store()


__all__ = ["get_vector_collection", "get_vector_store", "get_vector_store_status"]
