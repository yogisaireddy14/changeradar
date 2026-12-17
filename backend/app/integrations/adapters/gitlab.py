import base64
from urllib.parse import quote
import httpx

from app.core.config import settings

from app.integrations.adapters.base import SourceControlAdapter
from app.integrations.schemas import ChangedFile, PullRequestListItem, PullRequestSnapshot, RepositorySnapshot


class GitLabAdapter(SourceControlAdapter):
    provider = "gitlab"

    def __init__(self, token: str, base_url: str = "https://gitlab.com"):
        if not token:
            raise ValueError("GITLAB_TOKEN is not configured.")
        self.token = token
        self.base_url = base_url.rstrip("/")

    def _client(self):
        return httpx.Client(
            base_url=f"{self.base_url}/api/v4",
            headers={"PRIVATE-TOKEN": self.token},
            timeout=20.0,
            verify=(
                settings.source_control_ca_bundle
                if settings.source_control_ca_bundle
                else settings.source_control_verify_tls
            ),
        )

    def test_connection(self) -> dict:
        with self._client() as client:
            response = client.get("/user")
            response.raise_for_status()
            user = response.json()
        return {"ok": True, "account": user.get("username"), "provider": self.provider}

    def list_repositories(self, limit: int = 50) -> list[RepositorySnapshot]:
        with self._client() as client:
            response = client.get(
                "/projects",
                params={"membership": True, "per_page": min(limit, 100), "order_by": "last_activity_at"},
            )
            response.raise_for_status()
            rows = response.json()
        return [
            RepositorySnapshot(
                provider=self.provider,
                external_id=str(row["id"]),
                name=row["name"],
                full_name=row.get("path_with_namespace", row["name"]),
                url=row["web_url"],
                default_branch=row.get("default_branch"),
                primary_language=None,
                private=row.get("visibility") == "private",
            )
            for row in rows
        ]

    def list_pull_requests(
        self, repository: str, state: str = "open", limit: int = 50
    ) -> list[PullRequestListItem]:
        provider_state = {"open": "opened", "closed": "closed", "merged": "merged", "all": "all"}.get(state.lower())
        if not provider_state:
            raise ValueError("GitLab state must be open, closed, merged, or all.")
        encoded_repository = repository.replace("/", "%2F")
        with self._client() as client:
            response = client.get(
                f"/projects/{encoded_repository}/merge_requests",
                params={"state": provider_state, "per_page": min(max(limit, 1), 100), "order_by": "updated_at", "sort": "desc"},
            )
            response.raise_for_status()
            rows = response.json()
        return [
            PullRequestListItem(
                provider=self.provider,
                number=row["iid"],
                title=row["title"],
                state=row["state"],
                author=(row.get("author") or {}).get("username", "unknown"),
                source_branch=row.get("source_branch", ""),
                target_branch=row.get("target_branch", ""),
                url=row["web_url"],
                repository=repository,
                draft=bool(row.get("draft", row.get("work_in_progress", False))),
                updated_at=row.get("updated_at"),
            )
            for row in rows
        ]

    def get_pull_request(self, repository: str, number: int, include_diff: bool = True):
        with self._client() as client:
            response = client.get(f"/projects/{repository.replace('/', '%2F')}/merge_requests/{number}")
            response.raise_for_status()
            mr = response.json()
            files = []
            if include_diff:
                diff_response = client.get(
                    f"/projects/{repository.replace('/', '%2F')}/merge_requests/{number}/changes"
                )
                diff_response.raise_for_status()
                changes = diff_response.json().get("changes", [])
                files = [
                    ChangedFile(
                        filename=item.get("new_path") or item.get("old_path") or "unknown",
                        status="renamed" if item.get("renamed_file") else (
                            "added" if item.get("new_file") else (
                                "deleted" if item.get("deleted_file") else "modified"
                            )
                        ),
                        patch=item.get("diff"),
                        previous_filename=item.get("old_path") if item.get("renamed_file") else None,
                    )
                    for item in changes
                ]
        return PullRequestSnapshot(
            provider=self.provider,
            external_id=str(mr["id"]),
            number=mr["iid"],
            title=mr["title"],
            description=mr.get("description") or "",
            state=mr["state"],
            author=((mr.get("author") or {}).get("username", "unknown")),
            source_branch=mr.get("source_branch", ""),
            target_branch=mr.get("target_branch", ""),
            url=mr["web_url"],
            repository=repository,
            created_at=mr.get("created_at"),
            updated_at=mr.get("updated_at"),
            changed_files=files,
            changed_file_count=len(files),
        )


    def list_repository_files(self, repository: str, ref: str, limit: int = 5000) -> list[str]:
        project = repository.replace("/", "%2F")
        paths: list[str] = []
        page = 1
        with self._client() as client:
            while len(paths) < max(1, min(limit, 10000)):
                response = client.get(
                    f"/projects/{project}/repository/tree",
                    params={"ref": ref, "recursive": "true", "per_page": 100, "page": page},
                )
                response.raise_for_status()
                rows = response.json()
                paths.extend(row["path"] for row in rows if row.get("type") == "blob")
                if len(rows) < 100:
                    break
                page += 1
        return paths[:max(1, min(limit, 10000))]

    def get_file_content(self, repository: str, path: str, ref: str, max_bytes: int = 20000) -> str:
        project = repository.replace("/", "%2F")
        encoded_path = quote(path, safe="")
        with self._client() as client:
            response = client.get(
                f"/projects/{project}/repository/files/{encoded_path}/raw",
                params={"ref": ref},
            )
            response.raise_for_status()
            return response.content[:max_bytes].decode("utf-8", errors="replace")
