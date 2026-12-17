from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.core.tenancy import TenantScoped


class Application(TenantScoped, Base):
    __tablename__ = "applications"
    __table_args__ = (UniqueConstraint("organization_id", "slug", name="uq_applications_org_slug"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    name: Mapped[str] = mapped_column(String(180), nullable=False)
    slug: Mapped[str] = mapped_column(String(200), index=True, nullable=False)
    technology: Mapped[str] = mapped_column(String(120), default="Not specified", nullable=False)
    environment: Mapped[str] = mapped_column(String(80), default="Production", nullable=False)
    criticality: Mapped[str] = mapped_column(String(40), default="Medium", nullable=False)
    owner: Mapped[str] = mapped_column(String(160), default="Unassigned", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )


class ChangeRecord(TenantScoped, Base):
    __tablename__ = "change_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    title: Mapped[str] = mapped_column(String(240), nullable=False)
    application_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    change_type: Mapped[str] = mapped_column(String(80), default="Code change", nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    risk_score: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(40), default="Low", nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="Submitted", nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(timezone.utc), nullable=False
    )
