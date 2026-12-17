"""Make automatic task synchronization safe for repeated and concurrent plan reads.

Revision ID: 0006
Revises: 0005
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: Union[str, Sequence[str], None] = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(sa.text(
        "SELECT id, dedupe_key FROM tasks "
        "WHERE dedupe_key IS NOT NULL ORDER BY updated_at DESC, id"
    )).fetchall()
    seen: set[str] = set()
    duplicate_ids: list[str] = []
    for task_id, dedupe_key in rows:
        if dedupe_key in seen:
            duplicate_ids.append(task_id)
        else:
            seen.add(dedupe_key)
    if duplicate_ids:
        tasks = sa.table("tasks", sa.column("id", sa.String()))
        bind.execute(sa.delete(tasks).where(tasks.c.id.in_(duplicate_ids)))

    op.drop_index("ix_tasks_dedupe_key", table_name="tasks")
    op.create_index("ix_tasks_dedupe_key", "tasks", ["dedupe_key"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_tasks_dedupe_key", table_name="tasks")
    op.create_index("ix_tasks_dedupe_key", "tasks", ["dedupe_key"])
