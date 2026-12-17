"""Evidence-based repository discovery for the ChangeRadar Digital Twin.

The scanner reads repository metadata and a bounded set of source/config files.
It never executes repository code and never treats inferred links as verified.
"""
from __future__ import annotations

import base64
import json
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import PurePosixPath
from urllib.parse import quote

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.application import Application
from app.models.digital_twin import (
    Component, DiscoveredAPI, DiscoveredDataAsset, DiscoveryRun,
)

SOURCE_SUFFIXES = {".py", ".java", ".kt", ".js", ".jsx", ".ts", ".tsx", ".cs", ".go", ".rb", ".php"}
CONFIG_SUFFIXES = {".yml", ".yaml", ".json", ".toml", ".xml", ".properties", ".sql", ".gradle", ".md", ".mmd"}
MAX_FILE_BYTES = 45_000
SHARED_COMPONENT_ROOTS = {"shared", "common", "common-lib", "shared-config"}


def _headers(provider: str) -> dict[str, str]:
    if provider == "github":
        return {
            "Authorization": f"Bearer {settings.github_token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
    return {"PRIVATE-TOKEN": settings.gitlab_token}


def _local_git_snapshot(repository: str, base_url: str, branch: str | None):
    from app.integrations.adapters.local_git import LocalGitAdapter
    adapter = LocalGitAdapter(roots=base_url or settings.local_git_roots)
    repo = adapter._repo_path(repository)
    resolved_branch = branch or adapter._default_branch(repo)
    if hasattr(adapter, "prefetch"):  # one download instead of one API call per file (GitHub)
        try:
            adapter.prefetch(repository, resolved_branch)
        except Exception:
            pass
    paths = adapter.list_repository_files(repository, resolved_branch, limit=20000)
    contents, warnings = {}, []
    for path in _select_files(paths):
        try:
            contents[path] = adapter.get_file_content(repository, path, resolved_branch, max_bytes=MAX_FILE_BYTES)
        except FileNotFoundError:
            warnings.append(f"File unavailable during scan: {path}")
    return resolved_branch, paths, contents, warnings


def _get_repository_snapshot(provider: str, repository: str, base_url: str, branch: str | None):
    if provider == "local_git":
        return _local_git_snapshot(repository, base_url, branch)
    token = settings.github_token if provider == "github" else settings.gitlab_token
    if not token:
        raise ValueError(f"{provider.upper()} token is not configured in backend/.env.")
    headers = _headers(provider)
    with httpx.Client(timeout=30.0, headers=headers, follow_redirects=False, verify=settings.source_control_ca_bundle or settings.source_control_verify_tls) as client:
        if provider == "github":
            api = base_url.rstrip("/")
            repo_response = client.get(f"{api}/repos/{repository}")
            repo_response.raise_for_status()
            repo_data = repo_response.json()
            resolved_branch = branch or repo_data.get("default_branch") or "main"
            tree_response = client.get(
                f"{api}/repos/{repository}/git/trees/{quote(resolved_branch, safe='')}",
                params={"recursive": "1"},
            )
            tree_response.raise_for_status()
            tree_data = tree_response.json()
            paths = [row["path"] for row in tree_data.get("tree", []) if row.get("type") == "blob"]
            warnings = ["Provider reports a truncated repository tree; discovery may be incomplete."] if tree_data.get("truncated") else []
            files = _select_files(paths)
            contents: dict[str, str] = {}
            for path in files:
                response = client.get(f"{api}/repos/{repository}/contents/{quote(path, safe='/')}", params={"ref": resolved_branch})
                if response.status_code == 404:
                    warnings.append(f"File unavailable during scan: {path}")
                    continue
                response.raise_for_status()
                item = response.json()
                if item.get("encoding") == "base64" and item.get("content"):
                    raw = base64.b64decode(item["content"])
                    contents[path] = raw[:MAX_FILE_BYTES].decode("utf-8", errors="replace")
            return resolved_branch, paths, contents, warnings

        api = base_url.rstrip("/") + "/api/v4"
        project = quote(repository, safe="")
        repo_response = client.get(f"{api}/projects/{project}")
        repo_response.raise_for_status()
        repo_data = repo_response.json()
        resolved_branch = branch or repo_data.get("default_branch") or "main"
        paths: list[str] = []
        page = 1
        while page <= 20:
            response = client.get(
                f"{api}/projects/{project}/repository/tree",
                params={"recursive": "true", "per_page": 100, "page": page, "ref": resolved_branch},
            )
            response.raise_for_status()
            rows = response.json()
            paths.extend(row["path"] for row in rows if row.get("type") == "blob")
            if len(rows) < 100:
                break
            page += 1
        warnings = ["Repository tree pagination limit reached; discovery may be incomplete."] if page > 20 else []
        contents = {}
        for path in _select_files(paths):
            response = client.get(
                f"{api}/projects/{project}/repository/files/{quote(path, safe='')}/raw",
                params={"ref": resolved_branch},
            )
            if response.status_code == 404:
                warnings.append(f"File unavailable during scan: {path}")
                continue
            response.raise_for_status()
            contents[path] = response.text[:MAX_FILE_BYTES]
        return resolved_branch, paths, contents, warnings


def _select_files(paths: list[str]) -> list[str]:
    priority = ("service.json", "catalog.json", "catalog-info", ".mmd", "pom.xml", "build.gradle", "package.json", "pyproject.toml", "requirements.txt", "go.mod", "*.csproj", "openapi", "swagger", "schema", "migration", "application.yml", "application.yaml", "docker-compose", "README")
    selected = []
    for path in paths:
        lower = path.lower()
        suffix = "." + lower.rsplit(".", 1)[-1] if "." in lower else ""
        if suffix in SOURCE_SUFFIXES or suffix in CONFIG_SUFFIXES or any(token.lower() in lower for token in priority):
            selected.append(path)
    selected.sort(key=lambda p: (0 if any(x in p.lower() for x in priority) else 1, p.count("/"), p))
    return selected[:settings.discovery_max_files]


def _technology(paths: list[str], contents: dict[str, str]) -> str:
    all_text = "\n".join(contents.values()).lower()
    found = []
    checks = [
        ("Java / Spring Boot", [], ["spring-boot", "@restcontroller", "org.springframework"]),
        ("Java", ["pom.xml", "build.gradle"], []),
        ("Python / FastAPI", [], ["from fastapi", "import fastapi"]),
        ("Python / Django", [], ["from django", "import django", "django.conf"]),
        ("TypeScript / React", ["tsconfig.json"], ['from "react"', "from 'react'", '"react-dom"', '"next":']),
        ("JavaScript / Node.js", ["package.json"], ["require('express')", 'require("express")', "from 'express'", 'from "express"', "@nestjs/"]),
        (".NET", [], ["microsoft.aspnetcore", "using microsoft"]),
        ("Go", ["go.mod"], ["package main", "gin-gonic"]),
    ]
    path_lower = [p.lower() for p in paths]
    for label, markers, tokens in checks:
        if any(any(m in p for p in path_lower) for m in markers) or any(t in all_text for t in tokens):
            found.append(label)
    if not found:  # no manifest: infer from source file types (e.g. a Node service with only server.js)
        ext = {".js": "JavaScript / Node.js", ".mjs": "JavaScript / Node.js", ".ts": "TypeScript", ".py": "Python", ".java": "Java",
               ".go": "Go", ".cs": ".NET", ".rb": "Ruby"}
        counts: dict[str, int] = {}
        for p in path_lower:
            for e, label in ext.items():
                if p.endswith(e):
                    counts[label] = counts.get(label, 0) + 1
        if counts:
            found.append(max(counts, key=counts.get))
    return ", ".join(dict.fromkeys(found)) if found else "Unknown"


def _maven_module_paths(paths: list[str], contents: dict[str, str]) -> list[str]:
    """Read declared modules from a root Maven pom.xml without executing Maven."""
    root_poms = [path for path in paths if path.lower() == "pom.xml"]
    module_paths: list[str] = []
    for pom_path in root_poms:
        xml_text = contents.get(pom_path)
        if not xml_text:
            continue
        try:
            document = ET.fromstring(xml_text)
        except ET.ParseError:
            continue
        for modules_node in document.iter():
            if modules_node.tag.rsplit("}", 1)[-1] != "modules":
                continue
            for module_node in list(modules_node):
                if module_node.tag.rsplit("}", 1)[-1] != "module" or not module_node.text:
                    continue
                module_path = str(PurePosixPath(module_node.text.strip()))
                if module_path not in {"", "."} and not module_path.startswith("../"):
                    module_paths.append(module_path)
    # A root POM can omit <modules> while the repository still contains
    # independent top-level Maven modules. Detect those conservatively.
    if not module_paths:
        module_paths = sorted({
            path.rsplit("/", 1)[0]
            for path in paths
            if path.count("/") == 1 and path.lower().endswith("/pom.xml")
        })
    return list(dict.fromkeys(module_paths))


def _component_specs(paths: list[str], contents: dict[str, str], technology: str):
    dirs = {p.split("/", 1)[0] for p in paths if "/" in p}
    service_path_specs: list[tuple[str, str, str]] = []

    # Preserve the existing convention for repositories that group services
    # under services/, apps/, packages/, modules/ or microservices/.
    for root in ("services", "apps", "packages", "modules", "microservices"):
        for path in paths:
            parts = path.split("/")
            if len(parts) > 2 and parts[0] == root:
                module_path = f"{root}/{parts[1]}"
                item = (parts[1], module_path, "service")
                if item not in service_path_specs:
                    service_path_specs.append(item)

    # Also support Maven multi-module repositories whose service directories
    # are direct children of the repository root (e.g. order-service/pom.xml).
    for module_path in _maven_module_paths(paths, contents):
        name = PurePosixPath(module_path).name
        module_files = [p for p in paths if p.startswith(module_path.rstrip("/") + "/")]
        module_text = "\n".join(contents.get(p, "") for p in module_files)
        is_service = (
            name.endswith(("-service", "-gateway", "-api"))
            or "@springbootapplication" in module_text.lower()
            or "springapplication.run" in module_text.lower()
        )
        item = (name, module_path, "service" if is_service else "module")
        if item not in service_path_specs:
            service_path_specs.append(item)

    specs = [{"key": ".", "name": "Repository application", "type": "application", "technology": technology, "path": "."}]
    if service_path_specs:
        for name, module_path, component_type in sorted(service_path_specs, key=lambda row: row[1]):
            subpaths = [p for p in paths if p.startswith(module_path.rstrip("/") + "/")]
            tech = _technology(subpaths, {p: contents[p] for p in subpaths if p in contents})
            specs.append({
                "key": module_path,
                "name": name.replace("-", " ").replace("_", " ").title(),
                "type": component_type,
                "technology": tech or "Unknown",
                "path": module_path,
                "content": "\n".join(contents.get(p, "") for p in subpaths),
            })
        for folder in sorted(dirs & SHARED_COMPONENT_ROOTS):
            subpaths = [p for p in paths if p.startswith(folder + "/")]
            specs.append({
                "key": folder,
                "name": folder.replace("-", " ").replace("_", " ").title(),
                "type": "module",
                "technology": _technology(subpaths, {p: contents[p] for p in subpaths if p in contents}),
                "path": folder,
                "content": "\n".join(contents.get(p, "") for p in subpaths),
            })
    else:
        # Infer coarse top-level components without inventing a microservice boundary.
        for folder in sorted(dirs):
            if folder.startswith((".git", ".github", ".gitlab")) or folder in {"node_modules", "venv", "tests", "test", "docs"}:
                continue
            relevant = [p for p in paths if p.startswith(folder + "/")]
            if len(relevant) >= 2:
                specs.append({"key": folder, "name": folder.replace("-", " ").replace("_", " ").title(), "type": "module", "technology": "Unknown", "path": folder})
    return specs


def _normalized_component_alias(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "", value.lower())
    for suffix in ("microservice", "service"):
        if value.endswith(suffix):
            value = value[:-len(suffix)]
            break
    return value


def _extract_documented_dependencies(contents: dict[str, str], components: list[Component]) -> list[dict]:
    """Extract explicitly documented `A -> B, C` architecture edges from Markdown.

    These edges are labelled as documented architecture evidence, not runtime
    calls. The parser only resolves names that match discovered service nodes.
    """
    services = [component for component in components if component.component_type == "service"]
    aliases: dict[str, Component] = {}
    for component in services:
        for alias in (component.name, component.path.rsplit("/", 1)[-1]):
            normalized = _normalized_component_alias(alias)
            if normalized:
                aliases[normalized] = component

    edges: dict[tuple[str, str], dict] = {}
    for path, content in contents.items():
        lower = path.lower()
        if lower.endswith("service.json") or lower.endswith("catalog-info.json"):
            # declared dependencies in a service manifest: {"service": "a", "dependencies": ["b", "c"]}
            try:
                manifest = json.loads(content)
            except ValueError:
                manifest = None
            if isinstance(manifest, dict) and isinstance(manifest.get("dependencies"), list):
                source = aliases.get(_normalized_component_alias(str(manifest.get("service") or manifest.get("name") or path.rsplit("/", 2)[-2])))
                for dep in manifest["dependencies"]:
                    target = aliases.get(_normalized_component_alias(str(dep))) if isinstance(dep, str) else None
                    if source is not None and target is not None and target.id != source.id:
                        edges[(source.id, target.id)] = {
                            "source_component_id": source.id, "target_component_id": target.id, "relationship_type": "DEPENDS_ON",
                            "evidence": f"Declared dependency in {path}: {dep}", "confidence": 0.8, "discovery_method": "declared_manifest"}
            continue
        from app.services.ownership import is_event_catalog, parse_catalog
        if is_event_catalog(lower):  # consumers of an integration event depend on its producer
            for event, spec in parse_catalog(content).items():
                producer = aliases.get(_normalized_component_alias(str(spec["producer"])))
                for consumer_name in spec.get("consumers") or []:
                    consumer = aliases.get(_normalized_component_alias(str(consumer_name)))
                    if producer is None or consumer is None or consumer.id == producer.id or (consumer.id, producer.id) in edges:
                        continue
                    edges[(consumer.id, producer.id)] = {
                        "source_component_id": consumer.id, "target_component_id": producer.id, "relationship_type": "CONSUMES_EVENT",
                        "evidence": f"{consumer_name} consumes {event} published by {spec['producer']} ({path})", "confidence": 0.85,
                        "discovery_method": "event_catalog"}
            continue
        if not lower.endswith((".md", ".markdown", ".mdx", ".mmd")):
            continue
        for raw_line in content.splitlines():
            line = raw_line.strip().lstrip("*- ").strip()
            mermaid = re.match(r"^([A-Za-z][A-Za-z0-9_-]*)(?:\[[^\]]*\]|\([^)]*\))?\s*-[-.]+>(?:\|[^|]*\|)?\s*([A-Za-z][A-Za-z0-9_-]*)", line)
            if mermaid:  # Mermaid flowchart edge: a --> b, a -.-> b, a -->|label| b
                line = f"{mermaid.group(1)} -> {mermaid.group(2)}"
            match = re.match(r"^([A-Za-z][A-Za-z0-9 _-]*?)\s*->\s*(.+?)\s*$", line)
            if not match:
                continue
            source = aliases.get(_normalized_component_alias(match.group(1)))
            if source is None:
                continue
            for target_label in match.group(2).split(","):
                target = aliases.get(_normalized_component_alias(target_label.strip()))
                if target is None or target.id == source.id or (source.id, target.id) in edges:
                    continue  # keep the first (manifest) evidence for a pair
                edges[(source.id, target.id)] = {
                    "source_component_id": source.id,
                    "target_component_id": target.id,
                    "relationship_type": "DEPENDS_ON",
                    "evidence": f"Documented architecture relationship in {path}: {raw_line.strip()}",
                    "confidence": 0.72,
                    "discovery_method": "documented_architecture",
                }
    return list(edges.values())


def _component_for_path(path: str, components: list[Component]) -> Component:
    candidates = [c for c in components if c.path != "." and (path == c.path or path.startswith(c.path.rstrip("/") + "/"))]
    return max(candidates, key=lambda c: len(c.path)) if candidates else next(c for c in components if c.component_type == "application")


def _shared_file_dependencies(paths: list[str], components: list[Component],
                              content_by_component: dict[str, str], contents: dict[str, str]) -> list[dict]:
    services = [c for c in components if c.component_type == "service"]
    shared = [c for c in components if c.component_type == "module" and c.path in SHARED_COMPONENT_ROOTS]
    basename_counts: dict[str, int] = defaultdict(int)
    shared_paths: dict[str, list[str]] = {}
    for component in shared:
        files = [p for p in paths if p.startswith(component.path.rstrip("/") + "/")]
        shared_paths[component.id] = files
        for path in files:
            basename_counts[PurePosixPath(path).name.lower()] += 1

    dependencies = []
    for service in services:
        source_text = content_by_component.get(service.id, "").lower().replace("\\", "/")
        for component in shared:
            evidence = []
            confidence = 0.0
            for path in shared_paths[component.id]:
                normalized_path = path.lower().replace("\\", "/")
                basename = PurePosixPath(path).name.lower()
                if normalized_path in source_text or (
                    len(basename) >= 12 and basename_counts[basename] == 1 and basename in source_text
                ):
                    evidence.append(f"references {path}")
                    confidence = max(confidence, 0.85 if normalized_path in source_text else 0.72)
                for line in contents.get(path, "").splitlines():
                    match = re.match(r"\s*['\"]?([A-Za-z0-9_.-]{16,})['\"]?\s*[:=]", line)
                    if match and re.search(r"(?<![A-Za-z0-9_.-])" + re.escape(match.group(1).lower()) + r"(?![A-Za-z0-9_.-])", source_text):
                        evidence.append(f"references setting {match.group(1)} in {path}")
                        confidence = max(confidence, 0.72)
            if evidence:
                dependencies.append({
                    "source_component_id": service.id,
                    "target_component_id": component.id,
                    "relationship_type": "DEPENDS_ON",
                    "evidence": f"{service.name} " + "; ".join(dict.fromkeys(evidence[:4])),
                    "confidence": confidence,
                    "discovery_method": "shared_file_reference",
                })
    return dependencies


def _extract_apis(path: str, content: str):
    found = []
    patterns = [
        (r"@(?:app|router)\.(get|post|put|patch|delete)\(\s*[\"']([^\"']+)", "FastAPI"),
        (r"@(Get|Post|Put|Patch|Delete)Mapping\(\s*(?:value\s*=\s*)?[\"']([^\"']+)[\"']", "Spring MVC"),
        (r"@(Get|Post|Put|Patch|Delete)\(\s*[\"']([^\"']+)", "NestJS"),
        (r"(?:app|router)\.(get|post|put|patch|delete)\(\s*[\"']([^\"']+)", "Express"),
    ]
    for pattern, framework in patterns:
        for match in re.finditer(pattern, content, flags=re.IGNORECASE):
            groups = match.groups()
            if framework == "Spring MVC":
                method, route = groups[0].upper(), groups[1]
            else:
                method, route = groups[0].upper(), groups[1]
            found.append((method, route, framework))
    # Python Flask route decorator
    for match in re.finditer(r"@(?:app|blueprint)\.route\(\s*[\"']([^\"']+)[\"'](?:,\s*methods\s*=\s*\[([^\]]+)\])?", content, re.I):
        route, methods = match.groups()
        for method in re.findall(r"[\"'](GET|POST|PUT|PATCH|DELETE)[\"']", methods or "'GET'", re.I):
            found.append((method.upper(), route, "Flask"))
    return list(dict.fromkeys(found))


def _extract_assets(path: str, content: str):
    assets = []
    patterns = [
        (r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"']?([\w.]+)", "table"),
        (r"__tablename__\s*=\s*[\"']([^\"']+)", "table"),
        (r"@Table\(\s*name\s*=\s*[\"']([^\"']+)", "table"),
        (r"CREATE\s+INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?[`\"']?([\w]+)", "index"),
    ]
    for pattern, kind in patterns:
        assets.extend((kind, name) for name in re.findall(pattern, content, re.I))
    lower = content.lower()
    engine_markers = [
        ("PostgreSQL", ("postgresql", "psycopg")),
        ("MySQL", ("mysql", "pymysql")),
        ("MongoDB", ("mongodb", "pymongo")),
        ("SQLite", ("sqlite", "sqlite3")),
        ("Oracle Database", ("oracle.jdbc", "oracledb")),
        ("Redis", ("redis://", "redis-py", "redis.asyncio")),
    ]
    for name, markers in engine_markers:
        if any(marker in lower for marker in markers):
            assets.append(("database_or_cache_engine", name))
    broker_markers = [("Kafka", ("kafka", "confluent-kafka")), ("RabbitMQ", ("amqp://", "pika"))]
    for name, markers in broker_markers:
        if any(marker in lower for marker in markers):
            assets.append(("messaging_platform", name))
    return list(dict.fromkeys(assets))


def discover_repository(db: Session, *, application_id: str, provider: str, repository: str, base_url: str, branch: str | None = None):
    resolved_branch, paths, contents, warnings = _get_repository_snapshot(provider, repository, base_url, branch)
    app_technology = _technology(paths, contents)
    application = db.get(Application, application_id)
    if application and app_technology != "Unknown" and application.technology in {"Unknown", "Not specified", ""}:
        application.technology = app_technology
    specs = _component_specs(paths, contents, app_technology)
    now = datetime.now(timezone.utc)
    components: list[Component] = []
    for spec in specs:
        key = spec["key"]
        component = db.scalar(select(Component).where(Component.application_id == application_id, Component.external_key == f"{repository}:{key}"))
        if component is None:
            component = Component(application_id=application_id, external_key=f"{repository}:{key}", name=spec["name"], component_type=spec["type"], technology=spec["technology"], repository=repository, path=spec["path"])
            db.add(component)
        component.name = spec["name"]
        component.component_type = spec["type"]
        component.technology = spec["technology"]
        component.repository = repository
        component.path = spec["path"]
        component.discovery_method = "repository_static_analysis"
        component.confidence = 0.78 if spec["type"] in {"application", "service"} else 0.62
        component.metadata_json = {"branch": resolved_branch, "file_count": sum(1 for p in paths if spec["path"] == "." or p.startswith(spec["path"].rstrip("/") + "/"))}
        component.last_seen_at = now
        components.append(component)
    db.flush()

    api_count = 0
    asset_count = 0
    content_by_component: dict[str, str] = defaultdict(str)
    seen_apis: set[tuple[str, str, str]] = set()
    seen_assets: set[tuple[str, str, str]] = set()
    for path, content in contents.items():
        component = _component_for_path(path, components)
        content_by_component[component.id] += "\n" + content
        for method, route, framework in _extract_apis(path, content):
            key = (component.id, method, route)
            if key in seen_apis:
                continue  # same API declared twice in one component (autoflush is off, so pending rows are invisible to SELECT)
            seen_apis.add(key)
            api_count += 1
            api = db.scalar(select(DiscoveredAPI).where(DiscoveredAPI.application_id == application_id, DiscoveredAPI.component_id == component.id, DiscoveredAPI.method == method, DiscoveredAPI.path == route))
            if api is None:
                db.add(DiscoveredAPI(application_id=application_id, component_id=component.id, method=method, path=route, framework=framework, source_file=path))
        for asset_type, name in _extract_assets(path, content):
            if (component.id, asset_type, name) in seen_assets:
                continue  # the same asset mentioned in several files of one component (pending rows are not visible to SELECT)
            seen_assets.add((component.id, asset_type, name))
            asset_count += 1
            asset = db.scalar(select(DiscoveredDataAsset).where(DiscoveredDataAsset.application_id == application_id, DiscoveredDataAsset.component_id == component.id, DiscoveredDataAsset.asset_type == asset_type, DiscoveredDataAsset.name == name))
            if asset is None:
                db.add(DiscoveredDataAsset(application_id=application_id, component_id=component.id, asset_type=asset_type, name=name, source_file=path))
        lower_path = path.lower()
        is_workflow = (
            ".github/workflows/" in lower_path
            or ".gitlab-ci" in lower_path
            or lower_path.endswith("jenkinsfile")
            or lower_path.endswith("azure-pipelines.yml")
        )
        if is_workflow:
            workflow_name = path.rsplit("/", 1)[-1]
            if (component.id, "workflow", workflow_name) in seen_assets:
                continue
            seen_assets.add((component.id, "workflow", workflow_name))
            asset = db.scalar(select(DiscoveredDataAsset).where(DiscoveredDataAsset.application_id == application_id, DiscoveredDataAsset.component_id == component.id, DiscoveredDataAsset.asset_type == "workflow", DiscoveredDataAsset.name == workflow_name))
            asset_count += 1
            if asset is None:
                db.add(DiscoveredDataAsset(application_id=application_id, component_id=component.id, asset_type="workflow", name=workflow_name, source_file=path))

    service_components = [c for c in components if c.component_type == "service" and c.repository == repository]
    # Start with explicit architecture relationships from repository Markdown.
    # These are documented design relationships, not proof of live network calls.
    edge_by_pair = {
        (edge["source_component_id"], edge["target_component_id"]): edge
        for edge in _extract_documented_dependencies(contents, service_components)
    }
    # Supplement documentation with direct name references found in each
    # service's own source/configuration files. Keep documented evidence when
    # both methods identify the same relationship.
    for source in service_components:
        text = content_by_component.get(source.id, "").lower()
        for target in service_components:
            if source.id == target.id:
                continue
            tokens = {
                target.name.lower(),
                target.name.lower().replace(" ", "-"),
                target.name.lower().replace(" ", "_"),
                target.name.lower().replace("-", "_"),
                target.name.lower().replace("-", ""),
            }
            if any(
                len(token) >= 4
                and re.search(r"(?<![a-z0-9])" + re.escape(token) + r"(?![a-z0-9])", text)
                for token in tokens
            ):
                edge_by_pair.setdefault((source.id, target.id), {
                    "source_component_id": source.id,
                    "target_component_id": target.id,
                    "relationship_type": "DEPENDS_ON",
                    "evidence": f"References to {target.name} found in source/configuration under {source.path}.",
                    "confidence": 0.58,
                    "discovery_method": "static_reference",
                })
    for edge in _shared_file_dependencies(paths, components, content_by_component, contents):
        edge_by_pair.setdefault((edge["source_component_id"], edge["target_component_id"]), edge)
    dependency_edges = list(edge_by_pair.values())

    # The graph adapter persists dependency nodes/edges in SQLite and uses
    # NetworkX for in-process graph algorithms. Application inventory remains
    # in the existing SQLAlchemy models.
    from app.services.dependency_graph import sync_application_graph
    graph_result = sync_application_graph(
        application_id,
        repository,
        [
            {
                "component_id": component.id,
                "name": component.name,
                "component_type": component.component_type,
                "technology": component.technology,
                "repository": component.repository,
                "path": component.path,
                "confidence": component.confidence,
                "discovery_method": component.discovery_method,
            }
            for component in components
        ],
        dependency_edges,
    )
    dependency_count = graph_result["edges"]

    run = DiscoveryRun(application_id=application_id, provider=provider, repository=repository, branch=resolved_branch, status="completed", files_scanned=len(contents), components_discovered=len(components), apis_discovered=api_count, data_assets_discovered=asset_count, dependencies_discovered=dependency_count, warnings=warnings)
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def build_digital_twin(db: Session, application_id: str):
    components = list(db.scalars(select(Component).where(Component.application_id == application_id).order_by(Component.component_type, Component.name)).all())
    graph = __import__("app.services.dependency_graph", fromlist=["get_application_graph"]).get_application_graph(application_id)
    apis = list(db.scalars(select(DiscoveredAPI).where(DiscoveredAPI.application_id == application_id)).all())
    assets = list(db.scalars(select(DiscoveredDataAsset).where(DiscoveredDataAsset.application_id == application_id)).all())
    names = {c.id: c.name for c in components}
    return {
        "application_id": application_id,
        "nodes": graph["nodes"],
        "edges": graph["edges"],
        "apis": [{"id": a.id, "component_id": a.component_id, "component": names.get(a.component_id, "Unknown"), "method": a.method, "path": a.path, "framework": a.framework, "source_file": a.source_file} for a in apis],
        "data_assets": [{"id": a.id, "component_id": a.component_id, "component": names.get(a.component_id, "Unknown"), "asset_type": a.asset_type, "name": a.name, "source_file": a.source_file} for a in assets],
        "discovery_quality": {"components": len(graph["nodes"]), "dependencies": len(graph["edges"]), "apis": len(apis), "data_assets": len(assets), "verified_relationships": 0, "note": "Components and edges are read from NetworkX + SQLite. Dashed documented-architecture edges reflect repository documentation; solid static-reference edges reflect source/configuration evidence. Neither proves runtime communication."},
    }
