import base64
from urllib.parse import quote

import httpx

from app.core.config import settings
from app.integrations.adapters.base import SourceControlAdapter, retry_request
from app.integrations.schemas import (
    ChangedFile,
    PullRequestListItem,
    PullRequestSnapshot,
    RepositorySnapshot,
)


class BitbucketAdapter(SourceControlAdapter):
    provider = "bitbucket"

    def __init__(self, token: str, base_url: str = "https://api.bitbucket.org/2.0"):
        if not token:
            raise ValueError("BITBUCKET_TOKEN is not configured.")
        self.token = token
        self.base_url = (base_url or "https://api.bitbucket.org/2.0").rstrip("/")

    def _client(self) -> httpx.Client:
        verify = settings.source_control_ca_bundle or settings.source_control_verify_tls
        return httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {self.token}", "Accept": "application/json"},
            timeout=httpx.Timeout(30.0, connect=15.0),
            verify=verify,
            follow_redirects=True,
        )

    def test_connection(self) -> dict:
        with self._client() as client:
            response = retry_request(client, "GET", "/user")
        user = response.json()
        return {"ok": True, "account": user.get("nickname") or user.get("display_name"), "provider": self.provider}

    def list_repositories(self, limit: int = 50) -> list[RepositorySnapshot]:
        with self._client() as client:
            response = retry_request(client, "GET", "/repositories", params={"pagelen": min(max(limit, 1), 100), "role": "member"})
        rows = response.json().get("values", [])
        return [
            RepositorySnapshot(
                provider=self.provider,
                external_id=row["uuid"],
                name=row["name"],
                full_name=row["full_name"],
                url=row["links"]["html"]["href"],
                default_branch=(row.get("mainbranch") or {}).get("name"),
                primary_language=None,
                private=row.get("is_private", False),
            )
            for row in rows
        ]

    def list_pull_requests(self, repository: str, state: str = "open", limit: int = 50) -> list[PullRequestListItem]:
        state_map = {"open": "OPEN", "closed": "DECLINED", "merged": "MERGED", "all": "ALL"}
        provider_state = state_map.get(state.lower())
        if not provider_state:
            raise ValueError("Bitbucket state must be open, closed, merged, or all.")
        with self._client() as client:
            response = retry_request(
                client,
                "GET",
                f"/repositories/{quote(repository, safe='/')}/pullrequests",
                params={"state": provider_state, "pagelen": min(max(limit, 1), 100)},
            )
        rows = response.json().get("values", [])
        return [
            PullRequestListItem(
                provider=self.provider,
                number=row["id"],
                title=row["title"],
                state=row["state"].lower(),
                author=(row.get("author") or {}).get("display_name", "unknown"),
                source_branch=(row.get("source") or {}).get("branch", {}).get("name", ""),
                target_branch=(row.get("destination") or {}).get("branch", {}).get("name", ""),
                url=row["links"]["html"]["href"],
                repository=repository,
                draft=bool(row.get("draft", False)),
                updated_at=row.get("updated_on"),
            )
            for row in rows
        ]

    def get_pull_request(self, repository: str, number: int, include_diff: bool = True) -> PullRequestSnapshot:
        repo = quote(repository, safe="/")
        with self._client() as client:
            response = retry_request(client, "GET", f"/repositories/{repo}/pullrequests/{number}")
            pr = response.json()
            files: list[ChangedFile] = []
            if include_diff:
                diff_response = retry_request(client, "GET", f"/repositories/{repo}/pullrequests/{number}/diff")
                text = diff_response.text
                names = []
                for line in text.splitlines():
                    if line.startswith("+++ b/"):
                        name = line[6:]
                        if name not in names:
                            names.append(name)
                files = [ChangedFile(filename=name, status="modified", patch=None) for name in names]
        source = (pr.get("source") or {}).get("branch", {}).get("name", "")
        target = (pr.get("destination") or {}).get("branch", {}).get("name", "")
        author = (pr.get("author") or {}).get("display_name", "unknown")
        return PullRequestSnapshot(
            provider=self.provider,
            external_id=str(pr["id"]),
            number=pr["id"],
            title=pr["title"],
            description=pr.get("description") or "",
            state=pr["state"].lower(),
            author=author,
            source_branch=source,
            target_branch=target,
            url=pr["links"]["html"]["href"],
            repository=repository,
            created_at=pr.get("created_on"),
            updated_at=pr.get("updated_on"),
            changed_files=files,
            changed_file_count=len(files),
        )
