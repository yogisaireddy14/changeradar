from app.core.config import settings
from app.integrations.adapters.github import GitHubAdapter
from app.integrations.adapters.gitlab import GitLabAdapter
from app.integrations.adapters.bitbucket import BitbucketAdapter
from app.integrations.adapters.azure_repos import AzureReposAdapter
from app.integrations.adapters.local_git import LocalGitAdapter


def build_adapter(provider: str, base_url: str | None = None):
    provider = provider.lower()
    if provider == "github":
        return GitHubAdapter(
            token=settings.github_token,
            base_url=base_url or settings.github_api_url,
        )
    if provider == "gitlab":
        return GitLabAdapter(
            token=settings.gitlab_token,
            base_url=base_url or settings.gitlab_base_url,
        )
    if provider == "bitbucket":
        return BitbucketAdapter(
            token=settings.bitbucket_token,
            base_url=base_url or settings.bitbucket_api_url,
        )
    if provider in {"azure_repos", "azure"}:
        return AzureReposAdapter(
            token=settings.azure_repos_token,
            base_url=base_url or settings.azure_repos_api_url,
        )
    if provider == "local_git":
        return LocalGitAdapter(roots=base_url or settings.local_git_roots)
    raise ValueError(f"Unsupported source-control provider: {provider}")


def provider_configuration():
    return {
        "github": {
            "configured": bool(settings.github_token),
            "base_url": settings.github_api_url,
            "webhook_configured": bool(settings.github_webhook_secret),
        },
        "gitlab": {
            "configured": bool(settings.gitlab_token),
            "base_url": settings.gitlab_base_url,
            "webhook_configured": bool(settings.gitlab_webhook_secret),
        },
        "bitbucket": {
            "configured": bool(settings.bitbucket_token),
            "base_url": settings.bitbucket_api_url,
            "webhook_configured": False,
        },
        "azure_repos": {
            "configured": bool(settings.azure_repos_token),
            "base_url": settings.azure_repos_api_url,
            "webhook_configured": False,
        },
        "local_git": {
            "configured": bool(settings.local_git_roots),
            "base_url": settings.local_git_roots,
            "webhook_configured": False,
        },
    }
