from types import SimpleNamespace


def test_coding_model_has_bounded_timeout_without_changing_other_roles(monkeypatch):
    from app.ai.models import model_factory
    from app.core.config import settings

    def make_model(**kwargs):
        return SimpleNamespace(kwargs=kwargs)

    monkeypatch.setattr("langchain_openai.ChatOpenAI", make_model)
    monkeypatch.setattr(settings, "coding_llm_provider", "openai")
    monkeypatch.setattr(settings, "coding_llm_model", "coding-test")
    monkeypatch.setattr(settings, "coding_llm_api_key", "test-key")
    monkeypatch.setattr(settings, "general_llm_provider", "openai")
    monkeypatch.setattr(settings, "general_llm_model", "general-test")
    monkeypatch.setattr(settings, "general_llm_api_key", "test-key")
    monkeypatch.setattr(settings, "llm_timeout", 600.0)
    monkeypatch.setattr(settings, "llm_max_retries", 2)
    monkeypatch.setattr(settings, "coding_llm_timeout", 120.0)   # isolate from a local .env
    monkeypatch.setattr(settings, "coding_llm_max_retries", 2)

    model_factory.clear_model_cache()
    try:
        coding = model_factory.get_coding_model()
        general = model_factory.get_general_model()
    finally:
        model_factory.clear_model_cache()

    # the coding role keeps its own bounded settings (a local .env may tune them), not the general 600 s
    assert coding.kwargs["timeout"] == 120.0
    assert coding.kwargs["max_retries"] == 2
    assert general.kwargs["timeout"] == 600.0
    assert general.kwargs["max_retries"] == 2


def test_openrouter_registry_requires_an_api_key(monkeypatch):
    from app.ai.models import model_factory
    from app.core.config import settings

    monkeypatch.setattr(settings, "llm_provider", "openrouter")
    monkeypatch.setattr(settings, "llm_api_key", "")
    for role in ("coding", "reasoning", "general", "vision"):
        monkeypatch.setattr(settings, f"{role}_llm_provider", "")
        monkeypatch.setattr(settings, f"{role}_llm_api_key", "")

    assert model_factory.get_model_registry()["general"]["requires_api_key"] is True
    assert model_factory.get_model_registry()["general"]["api_key_configured"] is False
