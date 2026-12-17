from datetime import datetime
from pydantic import BaseModel, Field, ConfigDict


class ApplicationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=180)
    slug: str = Field(min_length=2, max_length=200, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    technology: str = Field(default="Not specified", max_length=120)
    environment: str = Field(default="Production", max_length=80)
    criticality: str = Field(default="Medium", max_length=40)
    owner: str = Field(default="Unassigned", max_length=160)
    description: str | None = None


class ApplicationRead(ApplicationCreate):
    id: str
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ChangeCreate(BaseModel):
    title: str = Field(min_length=3, max_length=240)
    application_id: str | None = None
    change_type: str = Field(default="Code change", max_length=80)
    description: str = Field(min_length=10)


class ChangeRead(BaseModel):
    id: str
    title: str
    application_id: str | None
    change_type: str
    description: str
    risk_score: int
    risk_level: str
    status: str
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)
