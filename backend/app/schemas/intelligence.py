from datetime import datetime
import re
from pydantic import BaseModel, Field, ConfigDict, field_validator


class AffectedComponentFinding(BaseModel):
    component_name: str = Field(description="Must match one of the supplied known component names")
    reason: str
    confidence: float = Field(ge=0, le=1)

    @field_validator("confidence", mode="before")
    @classmethod
    def normalize_percent_confidence(cls, value):
        if isinstance(value, (int, float)) and 1 < value <= 100:
            return value / 100
        return value


class PotentialImpact(BaseModel):
    component_name: str = Field(description="Known component name from the supplied inventory")
    impact_type: str
    explanation: str


class ChangeIntelligenceOutput(BaseModel):
    summary: str
    semantic_change: str
    change_categories: list[str] = Field(default_factory=list)
    affected_components: list[AffectedComponentFinding] = Field(default_factory=list)
    potential_impacts: list[PotentialImpact] = Field(default_factory=list)
    risk_signals: list[str] = Field(default_factory=list)
    test_recommendations: list[str] = Field(default_factory=list)
    open_questions: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)
    limitations: list[str] = Field(default_factory=list)

    @field_validator("confidence", mode="before")
    @classmethod
    def normalize_percent_confidence(cls, value):
        if isinstance(value, (int, float)) and 1 < value <= 100:
            return value / 100
        return value


class RepositoryDiscoveryRequest(BaseModel):
    integration_id: str
    application_id: str
    repository: str = Field(min_length=3, max_length=300)
    branch: str | None = Field(default=None, max_length=200)

    @field_validator("repository")
    @classmethod
    def validate_repository_path(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", value) or ".." in value.split("/"):
            raise ValueError("Repository must be an owner/repository or group/project path.")
        return value


class ChangeAnalysisRequest(BaseModel):
    integration_id: str
    repository: str = Field(min_length=3, max_length=300)
    number: int = Field(ge=1)
    application_id: str | None = None

    @field_validator("repository")
    @classmethod
    def validate_repository_path(cls, value: str) -> str:
        value = value.strip()
        if not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)+", value) or ".." in value.split("/"):
            raise ValueError("Repository must be an owner/repository or group/project path.")
        return value


class ComponentRead(BaseModel):
    id: str
    application_id: str
    external_key: str
    name: str
    component_type: str
    technology: str
    repository: str
    path: str
    description: str | None
    discovery_method: str
    confidence: float
    metadata_json: dict

    model_config = ConfigDict(from_attributes=True)


class DiscoveryRunRead(BaseModel):
    id: str
    application_id: str
    provider: str
    repository: str
    branch: str
    status: str
    files_scanned: int
    components_discovered: int
    apis_discovered: int
    data_assets_discovered: int
    dependencies_discovered: int
    warnings: list
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ChangeAnalysisRead(BaseModel):
    id: str
    change_record_id: str
    application_id: str | None = None
    provider: str
    repository: str
    external_number: int
    external_url: str
    model_provider: str
    model_name: str
    heuristic_risk_score: int
    heuristic_risk_level: str
    summary: str
    semantic_change: str
    change_categories: list
    affected_components: list
    potential_impacts: list
    risk_signals: list
    test_recommendations: list
    open_questions: list
    evidence: list
    confidence: float
    limitations: list
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)
