"""Bounded recursive source retrieval across repositories linked in the app graph."""
from __future__ import annotations

from app.services.code_structure import extract_structure, is_source_file
from app.services.dependency_graph import get_blast_radius

MAX_COMPONENTS = 30
MAX_FILES = 150
MAX_FILE_BYTES = 12000
MAX_TOTAL_CHARS = 1800000


def retrieve_dependent_files(adapter, repository: str, target_branch: str,
                             application_id: str, changed_component_ids: list[str],
                             component_rows: list) -> dict:
    if not changed_component_ids:
        return {"files": [], "components": [], "limitations": [
            "No changed files could be mapped to a discovered component."
        ]}
    blast = get_blast_radius(application_id, changed_component_ids, max_depth=6)
    dependents = blast.get("components", [])
    if not dependents:
        return {"files": [], "components": [], "limitations": [
            "No downstream dependent components were found in the persisted graph; dependent-file retrieval was not possible."
        ]}
    by_id = {c.id: c for c in component_rows}
    files, total_chars, limitations = [], 0, []
    # Components in one repository share its tree. Re-fetching the complete
    # recursive tree for every component caused dozens of identical GitHub
    # requests during a single PR analysis.
    tree_cache: dict[tuple[str, str], list[str] | None] = {}
    component_candidates = []
    seen_paths: set[tuple[str, str, str]] = set()
    for item in dependents[:MAX_COMPONENTS]:
        component = by_id.get(item.get("component_id"))
        if not component:
            continue
        component_repo = (getattr(component, "repository", None) or repository).strip()
        component_branch = getattr(component, "default_branch", None) or target_branch
        prefix = (component.path or ".").strip("/")
        tree_key = (component_repo, component_branch)
        if tree_key not in tree_cache:
            try:
                tree_cache[tree_key] = adapter.list_repository_files(
                    component_repo, component_branch, limit=10000
                )
            except Exception as exc:
                tree_cache[tree_key] = None
                limitations.append(
                    f"Repository tree retrieval failed for {component_repo}: {type(exc).__name__}."
                )
        paths = tree_cache[tree_key]
        if paths is None:
            continue
        candidates = [
            path for path in paths if is_source_file(path)
            and (prefix in ("", ".") or path == prefix or path.startswith(prefix + "/"))
        ]
        candidates.sort(key=lambda path: (path.count("/"), len(path), path.lower()))
        unique_candidates = []
        for path in candidates:
            key = (component_repo, component_branch, path)
            if key not in seen_paths:
                seen_paths.add(key)
                unique_candidates.append(path)
        component_candidates.append((component, component_repo, component_branch, unique_candidates))

    files_considered = sum(len(paths) for _, _, _, paths in component_candidates)
    files_attempted = 0
    if len(dependents) > MAX_COMPONENTS:
        limitations.append(f"Dependent traversal reached the {MAX_COMPONENTS}-component limit; some components were not scanned.")

    # Fetch candidates breadth-first across components. The old first-five-per-component
    # slice could miss relevant files in larger services and starve later components.
    budget_reached = False
    max_candidates = max((len(paths) for _, _, _, paths in component_candidates), default=0)
    for candidate_index in range(max_candidates):
        for component, component_repo, component_branch, candidates in component_candidates:
            if candidate_index >= len(candidates):
                continue
            if len(files) >= MAX_FILES or total_chars >= MAX_TOTAL_CHARS:
                budget_reached = True
                break
            path = candidates[candidate_index]
            files_attempted += 1
            if len(files) >= MAX_FILES or total_chars >= MAX_TOTAL_CHARS:
                budget_reached = True
                break
            try:
                content = adapter.get_file_content(
                    component_repo, path, component_branch, max_bytes=MAX_FILE_BYTES
                )[:MAX_FILE_BYTES]
                remaining = MAX_TOTAL_CHARS - total_chars
                content = content[:remaining]
                total_chars += len(content)
                files.append({
                    "component_id": component.id,
                    "component_name": component.name,
                    "repository": component_repo,
                    "branch": component_branch,
                    "path": path,
                    "source": content,
                    "structure": extract_structure(path, content),
                })
            except Exception as exc:
                limitations.append(f"Could not retrieve {component_repo}:{path}: {type(exc).__name__}.")
        if budget_reached:
            break
    if budget_reached and files_considered > files_attempted:
        limitations.append(
            f"Dependent source context reached its configured budget ({MAX_FILES} files or {MAX_TOTAL_CHARS} characters); "
            f"{files_considered - files_attempted} discovered candidate(s) were not attempted."
        )
    if not files:
        limitations.append("No dependent source files could be retrieved from the linked repository paths.")
    return {
        "files": files,
        "components": dependents[:MAX_COMPONENTS],
        "limitations": limitations,
        "files_considered": files_considered,
        "files_attempted": files_attempted,
        "files_retrieved": len(files),
        "target_branch": target_branch,
        "repositories": sorted({row["repository"] for row in files}),
        "traversal_depth": 6,
    }
