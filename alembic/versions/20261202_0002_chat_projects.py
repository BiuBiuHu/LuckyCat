"""chat projects for conversation folders

Revision ID: 20261202_0002
Revises: 20261202_0001
Create Date: 2026-12-02
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261202_0002"
down_revision: Union[str, None] = "20261202_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chat_projects",
        sa.Column("project_id", sa.String(length=64), primary_key=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "conversations",
        sa.Column("project_id", sa.String(length=64), nullable=True),
    )
    op.create_foreign_key(
        "fk_conversations_project_id",
        "conversations",
        "chat_projects",
        ["project_id"],
        ["project_id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_conversations_project_id", "conversations", ["project_id"])


def downgrade() -> None:
    op.drop_index("ix_conversations_project_id", table_name="conversations")
    op.drop_constraint("fk_conversations_project_id", "conversations", type_="foreignkey")
    op.drop_column("conversations", "project_id")
    op.drop_table("chat_projects")
