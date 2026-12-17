"""Which service owns a changed file, and who consumes an integration event.

Path-prefix matching (``services/order-service/...``) misses files that live outside a service folder but belong to
one: ``database/postgresql/migrations/order-service/V2.sql``, ``database/mongodb/migrations/review-service.js``,
``contracts/events/OrderCreated.json``. This resolver adds:

1. a path segment or file stem equal to a service's folder name (``order-service``);
2. integration-event schemas → the event's producer, from a declared event catalog
   (``contracts/events/catalog.json`` or ``**/event-catalog.json``: {"events": {"OrderCreated": {"producer", "consumers", "schema"}}}).
"""
from __future__ import annotations

import json
import re
from pathlib import PurePosixPath

CATALOG_NAMES = ("contracts/events/catalog.json", "event-catalog.json", "events/catalog.json")


def _norm(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "", value.lower())
    return value[:-7] if value.endswith("service") else value


def is_event_catalog(path: str) -> bool:
    p = path.lower()
    return p.endswith(CATALOG_NAMES) or p.endswith("/event-catalog.json")


def parse_catalog(text: str) -> dict:
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    events = data.get("events") if isinstance(data, dict) else None
    return {k: v for k, v in (events or {}).items() if isinstance(v, dict) and v.get("producer")}


def event_for_path(path: str, catalog: dict) -> str | None:
    for name, spec in catalog.items():
        schema = str(spec.get("schema") or "")
        if (schema and path.endswith(schema)) or PurePosixPath(path).stem == name and "/events/" in f"/{path}":
            return name
    return None


def owner(path: str, components: list, catalog: dict | None = None):
    """The component that owns ``path`` (longest path prefix, else a service-named segment, else the event producer)."""
    prefix = [c for c in components if c.path not in ("", ".") and (path == c.path or path.startswith(c.path.rstrip("/") + "/"))]
    if prefix:
        return max(prefix, key=lambda c: len(c.path))
    services = [c for c in components if c.component_type == "service"]
    by_alias = {}
    for c in services:
        for alias in (c.name, c.path.rsplit("/", 1)[-1]):
            if alias and alias != ".":
                by_alias[_norm(alias)] = c
    p = PurePosixPath(path)
    for segment in [p.stem, *reversed(p.parts[:-1])]:
        hit = by_alias.get(_norm(segment))
        if hit is not None and _norm(segment):
            return hit
    if catalog:
        event = event_for_path(path, catalog)
        if event:
            return by_alias.get(_norm(catalog[event]["producer"]))
    return None


def event_consumers(path: str, catalog: dict) -> tuple[str | None, list[str]]:
    event = event_for_path(path, catalog)
    return (event, list(catalog[event].get("consumers") or [])) if event else (None, [])
