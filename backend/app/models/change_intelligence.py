from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.core.tenancy import TenantScoped


class ChangeIntelligenceAnalysis(TenantScoped, Base):
    __tablename__ = "change_intelligence_analyses"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    change_record_id: Mapped[str] = mapped_column(ForeignKey("change_records.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    repository: Mapped[str] = mapped_column(String(300), nullable=False)
    external_number: Mapped[int] = mapped_column(Integer, nullable=False)
    external_url: Mapped[str] = mapped_column(String(1000), nullable=False)
    model_provider: Mapped[str] = mapped_column(String(60), nullable=False)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    heuristic_risk_score: Mapped[int] = mapped_column(Integer, nullable=False)
    heuristic_risk_level: Mapped[str] = mapped_column(String(40), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    semantic_change: Mapped[str] = mapped_column(Text, nullable=False)
    change_categories: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    affected_components: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    potential_impacts: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    risk_signals: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    test_recommendations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    open_questions: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    evidence: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    limitations: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False)
