from fastapi import APIRouter
from sqlalchemy import text

from app.db.session import engine
from app.ai.retrieval.vector_store import get_vector_store_status

router = APIRouter(tags=["health"])


@router.get("/health")
def health():
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        database_status = "ok"
    except Exception as exc:
        database_status = f"error: {exc}"

    vector_status = get_vector_store_status()
    try:
        from app.services.dependency_graph import verify_graph_store
        graph_status = verify_graph_store()
    except Exception as exc:
        graph_status = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}
    return {
        "status": "ok" if database_status == "ok" and graph_status["status"] == "connected" else "degraded",
        "api": "ok",
        "service": "ChangeRadar API",
        "database": database_status,
        "vector_store": vector_status,
        "dependency_graph": graph_status,
    }
