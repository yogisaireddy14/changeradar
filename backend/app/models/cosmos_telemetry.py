"""Durable state for the Cosmos telemetry reader."""
from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column
from app.db.base import Base


class CosmosTelemetryProcessed(Base):
    __tablename__ = "cosmos_telemetry_processed"
    id: Mapped[str] = mapped_column(String(200), primary_key=True)


class CosmosTelemetryCheckpoint(Base):
    __tablename__ = "cosmos_telemetry_checkpoints"
    id: Mapped[str] = mapped_column(String(200), primary_key=True)
    continuation: Mapped[str] = mapped_column(Text, nullable=False)
