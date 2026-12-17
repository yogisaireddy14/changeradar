from typing import Literal
from pydantic import BaseModel, Field


class KnowledgeDocumentCreate(BaseModel):
    id: str = Field(min_length=1, max_length=200)
    title: str = Field(default="Untitled engineering document", min_length=1, max_length=300)
    text: str = Field(min_length=1, max_length=500_000)
    source: str = Field(default="manual", max_length=1000)
    source_type: Literal["document", "code", "incident", "runbook", "change_analysis", "architecture"] = "document"
    application_id: str | None = Field(default=None, max_length=36)
    version: int | None = Field(default=None, ge=1)
    metadata: dict = Field(default_factory=dict)


class KnowledgeQuery(BaseModel):
    query: str = Field(min_length=1, max_length=10_000)
    top_k: int = Field(default=5, ge=1, le=50)
    application_id: str | None = Field(default=None, max_length=36)
    source_types: list[str] = Field(default_factory=list)
    unique_documents: bool = False


class KnowledgeEvaluationCase(BaseModel):
    query: str = Field(min_length=1, max_length=10_000)
    relevant_document_ids: list[str] = Field(min_length=1)


class KnowledgeEvaluationRequest(BaseModel):
    cases: list[KnowledgeEvaluationCase] = Field(min_length=1, max_length=100)
    top_k: int = Field(default=5, ge=1, le=20)
    application_id: str | None = None
