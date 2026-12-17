"""Read-only developer tools safety status."""
import json

from app.api.routes.intelligence_ops import developer_tools_safety
from app.core.config import settings


def test_safety_status_reflects_settings_without_exposing_credentials(monkeypatch):
    monkeypatch.setattr(settings, "llm_verify_tls", False)
    monkeypatch.setattr(settings, "llm_use_system_trust", True)
    monkeypatch.setattr(settings, "auth_enabled", True)
    monkeypatch.setattr(settings, "llm_api_key", "secret-test-token")
    result = developer_tools_safety()
    assert result["llm_tls_verification"] is False
    assert result["llm_system_trust"] is True
    assert result["authentication_enabled"] is True
    assert len(result["controls"]) >= 4
    assert "secret-test-token" not in json.dumps(result)
    assert "not tested" in result["limits"]