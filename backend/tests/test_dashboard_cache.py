"""Dashboard cache: tenant-separated, expires, and computes once for concurrent identical requests."""
import threading
import time

from app.core import cache
from app.core.config import settings
from app.core.tenancy import org_context


def test_cache_is_per_tenant_expires_and_single_flight(monkeypatch):
    monkeypatch.setattr(settings, "dashboard_cache_seconds", 1)
    cache.invalidate()
    calls = []

    def slow():
        calls.append(1)
        time.sleep(0.2)
        return len(calls)

    results = []
    threads = [threading.Thread(target=lambda: results.append(cache.cached(("k", "app-1"), slow))) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(calls) == 1 and set(results) == {1}
    with org_context("org-b"):
        assert cache.cached(("k", "app-1"), lambda: "other tenant") == "other tenant"
    time.sleep(1.1)
    assert cache.cached(("k", "app-1"), slow) == 2
    cache.invalidate("app-1")
    assert cache.cached(("k", "app-1"), slow) == 3


def test_ttl_zero_disables(monkeypatch):
    monkeypatch.setattr(settings, "dashboard_cache_seconds", 0)
    n = []
    cache.cached(("z",), lambda: n.append(1))
    cache.cached(("z",), lambda: n.append(1))
    assert len(n) == 2
