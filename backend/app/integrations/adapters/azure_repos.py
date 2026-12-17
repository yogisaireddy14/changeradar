import base64
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.integrations.adapters.base import SourceControlAdapter, retry_request
from app.integrations.schemas import ChangedFile, PullRequestListItem, PullRequestSnapshot, RepositorySnapshot


class AzureReposAdapter(SourceControlAdapter):
    provider = "azure_repos"

    def __init__(self, token: str, base_url: str = "https://dev.azure.com"):
        if not token:
            raise ValueError("AZURE_REPOS_TOKEN is not configured.")
        self.token = token
        self.base_url = (base_url or "https://dev.azure.com").rstrip("/")
        self.auth = (":", token)

    def _client(self) -> httpx.Client:
        verify = settings.source_control_ca_bundle or settings.source_control_verify_tls
        return httpx.Client(
            base_url=self.base_url,
            auth=(":", self.token),
            headers={"Accept": "application/json"},
            timeout=httpx.Timeout(30.0, connect=15.0),
            verify=verify,
            follow_redirects=True,
        )

    def test_connection(self) -> dict:
        with self._client() as client:
            response = retry_request(client, "GET", "/_apis/projects", params={"api-version": "7.1"})
        rows = response.json().get("value", [])
        return {"ok": True, "account": f"{len(rows)} projects", "provider": self.provider}

    def list_repositories(self, limit: int = 50) -> list[RepositorySnapshot]:
        with self._client() as client:
            response = retry_request(client, "GET", "/_apis/git/repositories", params={"api-version": "7.1", "$top": limit})
        rows = response.json().get("value", [])
        return [
            RepositorySnapshot(
                provider=self.provider,
                external_id=row["id"],
                name=row["name"],
                full_name=f"{row.get('project', {}).get('name', '')}/{row['name']}".strip("/"),
                url=row.get("webUrl") or row.get("url", ""),
                default_branch=row.get("defaultBranch"),
                primary_language=None,
                private=True,
            )
            for row in rows
        ]

    def list_pull_requests(self, repository: str, state: str = "open", limit: int = 50) -> list[PullRequestListItem]:
        status_map = {"open": "active", "closed": "completed", "merged": "completed", "all": "all"}
        status_value = status_map.get(state.lower())
        if not status_value:
            raise ValueError("Azure Repos state must be open, closed, merged, or all.")
        project = repository.split("/", 1)[0] if "/" in repository else ""
        repo_name = repository.split("/", 1)[1] if "/" in repository else repository
        endpoint = f"/{quote(project, safe='')}/_apis/git/repositories/{quote(repo_name, safe='')}/pullrequests"
        with self._client() as client:
            response = retry_request(client, "GET", endpoint, params={"api-version": "7.1", "searchCriteria.status": status_value, "$top": limit})
        rows = response.json().get("value", [])
        return [
            PullRequestListItem(
                provider=self.provider,
                number=row["pullRequestId"],
                title=row["title"],
                state=row["status"].lower(),
                author=(row.get("createdBy") or {}).get("displayName", "unknown"),
                source_branch=(row.get("sourceRefName") or "").removeprefix("refs/heads/"),
                target_branch=(row.get("targetRefName") or "").removeprefix("refs/heads/"),
                url=row.get("url") or "",
                repository=repository,
                draft=bool(row.get("isDraft", False)),
                updated_at=row.get("creationDate"),
            )
            for row in rows
        ]

    def get_pull_request(self, repository: str, number: int, include_diff: bool = True) -> PullRequestSnapshot:
        project = repository.split("/", 1)[0] if "/" in repository else ""
        repo_name = repository.split("/", 1)[1] if "/" in repository else repository
        endpoint = f"/{quote(project, safe='')}/_apis/git/repositories/{quote(repo_name, safe='')}/pullrequests/{number}"
        with self._client() as client:
            response = retry_request(client, "GET", endpoint, params={"api-version": "7.1"})
            pr = response.json()
            files: list[ChangedFile] = []
            if include_diff:
                iterations = retry_request(
                    client,
                    "GET",
                    f"/{quote(project, safe='')}/_apis/git/repositories/{quote(repo_name, safe='')}/pullrequests/{number}/iterations",
                    params={"api-version": "7.1"},
                ).json().get("value", [])
                if iterations:
                    iteration_id = iterations[-1]["id"]
                    changes = retry_request(
                        client,
                        "GET",
                        f"/{quote(project, safe='')}/_apis/git/repositories/{quote(repo_name, safe='')}/pullrequests/{number}/iterations/{iteration_id}/changes",
                        params={"api-version": "7.1"},
                    ).json().get("changeEntries", [])
                    files = [
                        ChangedFile(filename=change.get("item", {}).get("path") or "unknown", status="modified")
                        for change in changes
                    ]
        return PullRequestSnapshot(
            provider=self.provider,
            external_id=str(pr["pullRequestId"]),
            number=pr["pullRequestId"],
            title=pr["title"],
            description=pr.get("description") or "",
            state=pr["status"].lower(),
            author=(pr.get("createdBy") or {}).get("displayName", "unknown"),
            source_branch=(pr.get("sourceRefName") or "").removeprefix("refs/heads/"),
            target_branch=(pr.get("targetRefName") or "").removeprefix("refs/heads/"),
            url=pr.get("url") or "",
            repository=repository,
            created_at=pr.get("creationDate"),
            changed_files=files,
            changed_file_count=len(files),
        )
