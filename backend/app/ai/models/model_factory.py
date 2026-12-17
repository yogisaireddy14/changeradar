"""Role-based, provider-neutral LangChain chat model factory.

Agents request a capability (coding/reasoning/general/vision), never a
hard-coded model name. Provider-specific construction stays in this module.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from app.core.config import settings

ModelRole = Literal["coding", "reasoning", "general", "vision"]


@dataclass(frozen=True)
class ModelConfig:
    role: str
    provider: str
    model: str
    base_url: str
    api_key: str
    temperature: float


_ROLE_PREFIX = {
    "coding": "coding",
    "reasoning": "reasoning",
    "general": "general",
    "vision": "vision",
}


def get_model_config(role: ModelRole | str = "general") -> ModelConfig:
    if role not in _ROLE_PREFIX:
        raise ValueError(
            f"Unknown model role '{role}'. Expected one of: "
            f"{', '.join(_ROLE_PREFIX)}"
        )

    prefix = _ROLE_PREFIX[role]
    provider = getattr(settings, f"{prefix}_llm_provider") or settings.llm_provider
    model = getattr(settings, f"{prefix}_llm_model") or settings.llm_model
    base_url = getattr(settings, f"{prefix}_llm_base_url") or settings.llm_base_url
    api_key = getattr(settings, f"{prefix}_llm_api_key") or settings.llm_api_key
    temperature = getattr(settings, f"{prefix}_llm_temperature")
    if role == "general" and not getattr(settings, "general_llm_temperature"):
        temperature = settings.llm_temperature

    if provider.lower() == "huggingface" and not api_key:
        api_key = settings.huggingface_api_token

    return ModelConfig(
        role=role,
        provider=provider.lower(),
        model=model,
        base_url=base_url,
        api_key=api_key,
        temperature=temperature,
    )


@lru_cache(maxsize=16)
def _build_cached_model(
    role: str,
    provider: str,
    model: str,
    base_url: str,
    api_key: str,
    temperature: float,
    timeout: float,
    max_retries: int,
    num_ctx: int,
    num_gpu: int,
    keep_alive: int,
):
    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=model,
            base_url=base_url or "http://localhost:11434",
            temperature=temperature,
            num_ctx=num_ctx,
            num_gpu=num_gpu,
            keep_alive=keep_alive,
            client_kwargs={"timeout": timeout},
        )

    if provider in {"openai", "openai_compatible", "openrouter", "azure_responses"}:
        from langchain_openai import ChatOpenAI

        if not api_key:
            raise ValueError(
                f"An API key is required for the '{role}' {provider} model."
            )
        kwargs = {
            "model": model,
            "api_key": api_key,
            "temperature": temperature,
            "timeout": timeout,
            "max_retries": max_retries,
        }
        if not settings.llm_verify_tls or settings.llm_use_system_trust:
            import httpx

            if settings.llm_verify_tls:
                import ssl
                import truststore

                verify = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            else:
                verify = False
            kwargs["http_client"] = httpx.Client(verify=verify)
            kwargs["http_async_client"] = httpx.AsyncClient(verify=verify)
        # GPT-5 deployments may reject custom sampling temperatures.
        if "gpt-5" in model.lower():
            kwargs.pop("temperature", None)
        if provider == "azure_responses":
            from app.ai.models.azure_responses import AzureResponsesChatModel

            kwargs["use_responses_api"] = True
            kwargs["base_url"] = base_url.rstrip("/").removesuffix("/responses")
            return AzureResponsesChatModel(**kwargs)
        elif provider == "openrouter":
            kwargs["base_url"] = base_url or "https://openrouter.ai/api/v1"
        elif base_url:
            kwargs["base_url"] = base_url
        return ChatOpenAI(**kwargs)

    if provider == "huggingface":
        from langchain_huggingface import ChatHuggingFace, HuggingFaceEndpoint

        if not api_key:
            raise ValueError(
                f"Set {role.upper()}_LLM_API_KEY or HUGGINGFACE_API_TOKEN "
                "for the Hugging Face provider."
            )
        endpoint = HuggingFaceEndpoint(
            repo_id=model,
            task="text-generation",
            huggingfacehub_api_token=api_key,
            temperature=temperature,
            max_new_tokens=2048,
            timeout=int(timeout),
        )
        return ChatHuggingFace(llm=endpoint)

    raise ValueError(
        f"Unsupported provider '{provider}' for role '{role}'. "
        "Supported providers: ollama, openrouter, openai, openai_compatible, azure_responses, huggingface."
    )


def get_chat_model(role: ModelRole | str = "general"):
    """Return a cached LangChain chat model for the requested capability."""
    cfg = get_model_config(role)
    timeout = settings.coding_llm_timeout if cfg.role == "coding" else settings.llm_timeout
    max_retries = settings.coding_llm_max_retries if cfg.role == "coding" else settings.llm_max_retries
    return _build_cached_model(
        cfg.role,
        cfg.provider,
        cfg.model,
        cfg.base_url,
        cfg.api_key,
        cfg.temperature,
        timeout,
        max_retries,
        getattr(settings, f"{cfg.role}_llm_num_ctx"),
        settings.ollama_num_gpu,
        settings.ollama_keep_alive,
    )


def get_structured_output_model(role: ModelRole | str, schema):
    """Build a schema-bound model using OpenRouter's supported tool-call format."""
    model = get_chat_model(role)
    if get_model_config(role).provider == "openrouter":
        return model.with_structured_output(schema, method="function_calling")
    return model.with_structured_output(schema)

def get_coding_model():
    return get_chat_model("coding")


def get_reasoning_model():
    return get_chat_model("reasoning")


def get_general_model():
    return get_chat_model("general")


def get_vision_model():
    return get_chat_model("vision")


def clear_model_cache() -> None:
    """Clear cached model clients after a runtime configuration change."""
    _build_cached_model.cache_clear()


def get_model_registry():
    """Safe configuration metadata. Secrets are intentionally never returned."""
    registry = {}
    for role in _ROLE_PREFIX:
        cfg = get_model_config(role)
        registry[role] = {
            "provider": cfg.provider,
            "model": cfg.model,
            "base_url": cfg.base_url,
            "temperature": cfg.temperature,
            "configured": bool(cfg.model and cfg.provider),
            "requires_api_key": cfg.provider in {
                "openai", "openai_compatible", "openrouter", "huggingface", "azure_responses"
            },
            "api_key_configured": bool(cfg.api_key),
        }
    return registry



