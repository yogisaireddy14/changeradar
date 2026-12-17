from fastapi import APIRouter

from app.ai.models.model_factory import get_model_registry

router = APIRouter(prefix="/ai", tags=["AI model registry"])


@router.get("/models")
def list_configured_models():
    """Return role/provider/model configuration without exposing credentials."""
    return {"models": get_model_registry()}
