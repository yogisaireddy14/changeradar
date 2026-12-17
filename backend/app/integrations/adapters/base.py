from abc import ABC, abstractmethod
import time
import httpx


def retry_request(client: httpx.Client, method: str, url: str, *, attempts: int = 3, **kwargs) -> httpx.Response:
    """Retry transient provider failures and respect common rate-limit responses."""
    last_error: httpx.HTTPError | None = None
    for attempt in range(attempts):
        try:
            response = client.request(method, url, **kwargs)
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After")
                if attempt < attempts - 1:
                    time.sleep(float(retry_after) if retry_after and retry_after.isdigit() else 0.5 * (2 ** attempt))
                    continue
            if response.status_code >= 500 and attempt < attempts - 1:
                time.sleep(0.5 * (2 ** attempt))
                continue
            response.raise_for_status()
            return response
        except httpx.HTTPError as exc:
            last_error = exc
            if attempt >= attempts - 1:
                raise
            time.sleep(0.5 * (2 ** attempt))
    if last_error:
        raise last_error
    raise RuntimeError("HTTP retry loop completed without a response")

from app.integrations.schemas import PullRequestListItem, PullRequestSnapshot, RepositorySnapshot


class SourceControlAdapter(ABC):
    provider: str

    @abstractmethod
    def test_connection(self) -> dict:
        raise NotImplementedError

    @abstractmethod
    def list_repositories(self, limit: int = 50) -> list[RepositorySnapshot]:
        raise NotImplementedError

    @abstractmethod
    def list_pull_requests(
        self, repository: str, state: str = "open", limit: int = 50
    ) -> list[PullRequestListItem]:
        raise NotImplementedError

    @abstractmethod
    def get_pull_request(
        self, repository: str, number: int, include_diff: bool = True
    ) -> PullRequestSnapshot:
        raise NotImplementedError


    def list_repository_files(self, repository: str, ref: str, limit: int = 5000) -> list[str]:
        """Return repository-relative file paths. Providers may override."""
        return []

    def get_file_content(self, repository: str, path: str, ref: str, max_bytes: int = 20000) -> str:
        """Return UTF-8 source content for one repository path. Providers may override."""
        raise NotImplementedError("This source-control adapter does not support file-content retrieval.")
