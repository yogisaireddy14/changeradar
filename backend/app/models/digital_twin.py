from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import DateTime, Float, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.core.tenancy import TenantScoped


def utcnow():
    return datetime.now(timezone.utc)


class DiscoveryRun(TenantScoped, Base):
    __tablename__ = "discovery_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    provider: Mapped[str] = mapped_column(String(40), nullable=False)
    repository: Mapped[str] = mapped_column(String(300), nullable=False)
    branch: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(40), default="completed", nullable=False)
    files_scanned: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    components_discovered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    apis_discovered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    data_assets_discovered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    dependencies_discovered: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    warnings: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Component(TenantScoped, Base):
    __tablename__ = "digital_twin_components"
    __table_args__ = (UniqueConstraint("application_id", "external_key", name="uq_component_app_external_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    external_key: Mapped[str] = mapped_column(String(500), nullable=False)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    component_type: Mapped[str] = mapped_column(String(60), nullable=False)
    technology: Mapped[str] = mapped_column(String(160), default="Unknown", nullable=False)
    repository: Mapped[str] = mapped_column(String(300), nullable=False)
    path: Mapped[str] = mapped_column(String(700), default=".", nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    discovery_method: Mapped[str] = mapped_column(String(60), default="source_analysis", nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.75, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class DiscoveredAPI(TenantScoped, Base):
    __tablename__ = "digital_twin_apis"
    __table_args__ = (UniqueConstraint("application_id", "component_id", "method", "path", name="uq_discovered_api"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    component_id: Mapped[str] = mapped_column(ForeignKey("digital_twin_components.id", ondelete="CASCADE"), index=True)
    method: Mapped[str] = mapped_column(String(12), nullable=False)
    path: Mapped[str] = mapped_column(String(500), nullable=False)
    framework: Mapped[str] = mapped_column(String(80), nullable=False)
    source_file: Mapped[str] = mapped_column(String(700), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)


class DiscoveredDataAsset(TenantScoped, Base):
    __tablename__ = "digital_twin_data_assets"
    __table_args__ = (UniqueConstraint("application_id", "component_id", "asset_type", "name", name="uq_discovered_data_asset"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    application_id: Mapped[str] = mapped_column(ForeignKey("applications.id", ondelete="CASCADE"), index=True)
    component_id: Mapped[str] = mapped_column(ForeignKey("digital_twin_components.id", ondelete="CASCADE"), index=True)
    asset_type: Mapped[str] = mapped_column(String(60), nullable=False)
    name: Mapped[str] = mapped_column(String(220), nullable=False)
    source_file: Mapped[str] = mapped_column(String(700), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, default=0.8, nullable=False)
