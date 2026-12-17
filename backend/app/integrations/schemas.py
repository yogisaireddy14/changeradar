from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class IntegrationCreate(BaseModel):
    provider: str = Field(pattern=r"^(github|gitlab|bitbucket|azure_repos|local_git)$")
    name: str = Field(min_length=2, max_length=160)
    base_url: str | None = Field(default=None, max_length=500)


class IntegrationRead(BaseModel):
    id: str
    provider: str
    name: str
    base_url: str | None
    enabled: bool
    status: str
    last_sync_at: datetime | None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ChangedFile(BaseModel):
    filename: str
    status: str = "modified"
    additions: int = 0
    deletions: int = 0
    changes: int = 0
    patch: str | None = None
    previous_filename: str | None = None


class PullRequestSnapshot(BaseModel):
    provider: str
    external_id: str
    number: int
    title: str
    description: str = ""
    state: str
    author: str = "unknown"
    source_branch: str = ""
    target_branch: str = ""
    base_sha: str = ""  # commit the PR branched from (merge base): "before" versions of files are read here
    url: str
    repository: str
    created_at: str | None = None
    updated_at: str | None = None
    changed_files: list[ChangedFile] = Field(default_factory=list)
    additions: int = 0
    deletions: int = 0
    changed_file_count: int = 0


class RepositorySnapshot(BaseModel):
    provider: str
    external_id: str
    name: str
    full_name: str
    url: str
    default_branch: str | None = None
    primary_language: str | None = None
    private: bool = False


class PullRequestListItem(BaseModel):
    provider: str
    number: int
    title: str
    state: str
    author: str = "unknown"
    source_branch: str = ""
    target_branch: str = ""
    url: str
    repository: str
    draft: bool = False
    updated_at: str | None = None


class WebhookAccepted(BaseModel):
    accepted: bool
    duplicate: bool = False
    event_id: str | None = None
    change_record_id: str | None = None
    message: str
