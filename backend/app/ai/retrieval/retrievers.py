from app.ai.retrieval.vector_store import get_vector_store

def get_similarity_retriever(top_k: int = 5):
    return get_vector_store().as_retriever(
        search_type="similarity", search_kwargs={"k": top_k}
    )
