import pytest
from app.core.config import settings
from app.services.mcp_service import validate_mcp_url


def test_mcp_requires_https_by_default(monkeypatch):
    monkeypatch.setattr(settings, "mcp_allow_insecure_http", False)
    assert validate_mcp_url("https://example.com/mcp") == "https://example.com/mcp"
    with pytest.raises(ValueError):
        validate_mcp_url("http://example.com/mcp")


def test_mcp_rejects_embedded_credentials(monkeypatch):
    monkeypatch.setattr(settings, "mcp_allow_insecure_http", False)
    with pytest.raises(ValueError):
        validate_mcp_url("https://user:password@example.com/mcp")
