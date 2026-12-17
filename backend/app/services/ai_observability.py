"""Optional Langfuse v4 tracing for the pinned LangChain 0.3 stack."""
from __future__ import annotations

import os
from app.core.config import settings


def _configure_langfuse_environment():
    # Langfuse v4 reads standard environment variables. Do not log or return
    # credential values; this only initializes the in-process SDK client.
    os.environ["LANGFUSE_PUBLIC_KEY"] = settings.langfuse_public_key
    os.environ["LANGFUSE_SECRET_KEY"] = settings.langfuse_secret_key
    os.environ["LANGFUSE_BASE_URL"] = settings.langfuse_host


def get_langfuse_callbacks():
    """Create a per-run LangChain callback; disabled without credentials."""
    if not settings.langfuse_enabled or not settings.langfuse_public_key or not settings.langfuse_secret_key:
        return []
    try:
        _configure_langfuse_environment()
        from langfuse import get_client
        from langfuse.langchain import CallbackHandler
        get_client()  # Initialize the shared Langfuse client once.
        return [CallbackHandler()]
    except (ImportError, TypeError, ValueError):
        return []


def flush_langfuse():
    if not settings.langfuse_enabled:
        return
    try:
        from langfuse import get_client
        get_client().flush()
    except Exception:
        # Observability must never make release analysis fail.
        return
