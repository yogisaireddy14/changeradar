"""GitHub: an analysis's many file reads cost one download; rate limits come back as a readable reason."""
import io
import tarfile

import httpx
import pytest

from app.integrations.adapters import github as gh


def _tarball(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"owner-repo-abc123/{name}"); info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _adapter(monkeypatch, handler):
    calls = []

    def wrapped(request):
        calls.append(request.url.path); return handler(request)

    a = gh.GitHubAdapter.__new__(gh.GitHubAdapter)
    a.base_url = "https://api.github.com"
    monkeypatch.setattr(a, "_client", lambda: httpx.Client(base_url=a.base_url, transport=httpx.MockTransport(wrapped)), raising=False)
    gh._SNAPSHOTS.clear()
    return a, calls


def test_one_download_serves_every_file_read(monkeypatch):
    tar = _tarball({"services/a/main.py": "x = 1\n", "services/b/server.js": "const y = 2\n"})
    a, calls = _adapter(monkeypatch, lambda r: httpx.Response(200, content=tar))
    assert a.prefetch("owner/repo", "pr/1-x")
    assert a.get_file_content("owner/repo", "services/a/main.py", "pr/1-x") == "x = 1\n"
    assert a.get_file_content("owner/repo", "services/b/server.js", "pr/1-x") == "const y = 2\n"
    with pytest.raises(FileNotFoundError):
        a.get_file_content("owner/repo", "missing.txt", "pr/1-x")
    assert calls == ["/repos/owner/repo/tarball/pr/1-x"]


def test_rate_limit_is_reported_with_its_reason(monkeypatch):
    from app.core.errors import UpstreamError
    a, _ = _adapter(monkeypatch, lambda r: httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1765000000"}, text="API rate limit exceeded"))
    with pytest.raises(UpstreamError) as err:
        a.get_file_content("owner/repo", "services/a/main.py", "main")
    assert "rate limit reached" in str(err.value) and "GitHub" in str(err.value) and err.value.status_code == 503


def test_unexpected_errors_reach_the_page_with_cors_and_a_reason():
    from fastapi.testclient import TestClient
    from app.main import app

    @app.get("/api/v1/_test_boom")
    def boom():
        raise RuntimeError("something specific broke")

    r = TestClient(app, raise_server_exceptions=False).get("/api/v1/_test_boom", headers={"Origin": "http://localhost:3000"})
    assert r.status_code == 500 and r.headers.get("access-control-allow-origin")
    assert "something specific broke" in r.json()["detail"] and r.json()["error_id"]
