from app.core.config import settings
from app.integrations.adapters.github import GitHubAdapter


def test_github_client_disables_tls_verification_for_local_troubleshooting(monkeypatch):
    captured = {}

    class ClientStub:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    monkeypatch.setattr("app.integrations.adapters.github.httpx.Client", ClientStub)
    GitHubAdapter("test-token")._client()
    assert captured["verify"] is False
