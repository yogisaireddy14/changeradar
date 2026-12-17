from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field


class RiskAssessmentRead(BaseModel):
    id: str
    change_analysis_id: str
    application_id: str | None
    risk_score: int
    risk_level: str
    confidence: float
    dimensions: dict
    affected_components: list
    evidence: list
    limitations: list
    scoring_version: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class RiskAssessmentRequest(BaseModel):
    change_analysis_id: str = Field(min_length=1, max_length=36)
