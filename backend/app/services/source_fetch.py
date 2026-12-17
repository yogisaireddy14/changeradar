"""Bounded concurrent reads from source-control adapters."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

FETCH_WORKERS = 8


def fetch_sources(adapter, repository: str, requests: list[tuple[str, str]], max_bytes: int) -> tuple[dict[tuple[str, str], str], dict[tuple[str, str], str]]:
    """Fetch (path, ref) pairs concurrently; return content and per-file exception types."""
    unique = list(dict.fromkeys(requests))
    if not unique:
        return {}, {}

    def fetch(key):
        path, ref = key
        try:
            return key, adapter.get_file_content(repository, path, ref, max_bytes=max_bytes), None
        except Exception as exc:
            return key, "", type(exc).__name__

    content, errors = {}, {}
    with ThreadPoolExecutor(max_workers=min(FETCH_WORKERS, len(unique))) as pool:
        futures = [pool.submit(fetch, key) for key in unique]
        for future in as_completed(futures):
            key, text, error = future.result()
            if error:
                errors[key] = error
            else:
                content[key] = text
    return content, errors
