"""Short-lived, tenant-keyed cache for dashboard summaries.

Dashboards poll every 15–30 s and many viewers ask for the same summary; recomputing it per request (tens of thousands
of spans, several release plans) made concurrent requests queue. Results are cached for ``DASHBOARD_CACHE_SECONDS``
(default 10, 0 disables) and concurrent requests for the same key wait for one computation ("single flight").
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

_store: dict[tuple, tuple[float, Any]] = {}
_locks: dict[tuple, threading.Lock] = {}
_guard = threading.Lock()


def cached(key: tuple, compute: Callable[[], Any]) -> Any:
    from app.core.config import settings
    from app.core.tenancy import active_org
    ttl = settings.dashboard_cache_seconds
    if ttl <= 0:
        return compute()
    full = (active_org(),) + key
    hit = _store.get(full)
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    with _guard:
        lock = _locks.setdefault(full, threading.Lock())
    with lock:
        hit = _store.get(full)
        if hit and time.monotonic() - hit[0] < ttl:
            return hit[1]
        value = compute()
        _store[full] = (time.monotonic(), value)
        if len(_store) > 2000:
            cutoff = time.monotonic() - ttl
            for k in [k for k, (t, _) in _store.items() if t < cutoff]:
                _store.pop(k, None)
        return value


def invalidate(application_id: str | None = None) -> None:
    for k in list(_store):
        if application_id is None or application_id in k:
            _store.pop(k, None)
