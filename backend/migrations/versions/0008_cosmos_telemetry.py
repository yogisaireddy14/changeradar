"""Cosmos telemetry replay markers and checkpoint.

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table("cosmos_telemetry_processed", sa.Column("id", sa.String(200), primary_key=True))
    op.create_table("cosmos_telemetry_checkpoints", sa.Column("id", sa.String(200), primary_key=True),
                    sa.Column("continuation", sa.Text(), nullable=False))


def downgrade():
    op.drop_table("cosmos_telemetry_checkpoints")
    op.drop_table("cosmos_telemetry_processed")
