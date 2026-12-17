from app.integrations.schemas import PullRequestSnapshot


def normalize_pull_request(snapshot: PullRequestSnapshot) -> dict:
    """Convert provider-specific PR/MR data into a provider-neutral contract."""
    files = [
        {
            "path": item.filename,
            "status": item.status,
            "additions": item.additions,
            "deletions": item.deletions,
            "changes": item.changes,
            "patch": item.patch,
            "previous_path": item.previous_filename,
        }
        for item in snapshot.changed_files
    ]
    return {
        "source_control": snapshot.provider,
        "external_id": snapshot.external_id,
        "number": snapshot.number,
        "title": snapshot.title,
        "description": snapshot.description,
        "state": snapshot.state,
        "author": snapshot.author,
        "source_branch": snapshot.source_branch,
        "target_branch": snapshot.target_branch,
        "url": snapshot.url,
        "repository": snapshot.repository,
        "created_at": snapshot.created_at,
        "updated_at": snapshot.updated_at,
        "changed_files": files,
        "changed_file_count": snapshot.changed_file_count,
        "additions": snapshot.additions,
        "deletions": snapshot.deletions,
    }


def build_change_description(normalized: dict) -> str:
    file_lines = [
        f"- {item['path']} ({item['status']}, +{item['additions']}/-{item['deletions']})"
        for item in normalized["changed_files"][:100]
    ]
    return "\n".join([
        f"Imported from {normalized['source_control'].upper()}",
        f"Repository: {normalized['repository']}",
        f"PR/MR: {normalized['url']}",
        f"Author: {normalized['author']}",
        f"Branch: {normalized['source_branch']} -> {normalized['target_branch']}",
        f"State: {normalized['state']}",
        f"Diff summary: {normalized['changed_file_count']} files, "
        f"+{normalized['additions']}/-{normalized['deletions']} lines",
        "",
        normalized["description"] or "No description supplied.",
        "",
        "Changed files:",
        *file_lines,
    ])
