"""user scheduled tasks + runs (trigger + capability)

Revision ID: 20261208_0006
Revises: 20261202_0005
Create Date: 2026-12-08
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "20261208_0006"
down_revision: Union[str, None] = "20261202_0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "user_scheduled_tasks",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("owner", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=200), server_default="", nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column(
            "schedule",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("capability_id", sa.String(length=64), nullable=False),
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "channels",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default='["weixin","inbox"]',
            nullable=False,
        ),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "meta",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=True,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_user_scheduled_tasks_owner", "user_scheduled_tasks", ["owner"])
    op.create_index("ix_user_scheduled_tasks_kind", "user_scheduled_tasks", ["kind"])
    op.create_index(
        "ix_user_scheduled_tasks_capability_id", "user_scheduled_tasks", ["capability_id"]
    )
    op.create_index("ix_user_scheduled_tasks_status", "user_scheduled_tasks", ["status"])
    op.create_index(
        "ix_user_scheduled_tasks_status_next",
        "user_scheduled_tasks",
        ["status", "next_run_at"],
    )
    op.create_index(
        "ix_user_scheduled_tasks_kind_status",
        "user_scheduled_tasks",
        ["kind", "status"],
    )

    op.create_table(
        "user_scheduled_task_runs",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("task_id", sa.String(length=64), nullable=False),
        sa.Column("owner", sa.String(length=64), nullable=False),
        sa.Column("planned_for", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="running", nullable=False),
        sa.Column("attempt", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_summary", sa.Text(), nullable=True),
        sa.Column("conversation_id", sa.String(length=128), nullable=True),
        sa.Column(
            "push",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["task_id"], ["user_scheduled_tasks.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("task_id", "planned_for", name="uq_task_run_planned"),
    )
    op.create_index(
        "ix_user_scheduled_task_runs_task_id", "user_scheduled_task_runs", ["task_id"]
    )
    op.create_index(
        "ix_user_scheduled_task_runs_owner", "user_scheduled_task_runs", ["owner"]
    )
    op.create_index(
        "ix_user_scheduled_task_runs_owner_started",
        "user_scheduled_task_runs",
        ["owner", "started_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_user_scheduled_task_runs_owner_started", table_name="user_scheduled_task_runs"
    )
    op.drop_index("ix_user_scheduled_task_runs_owner", table_name="user_scheduled_task_runs")
    op.drop_index("ix_user_scheduled_task_runs_task_id", table_name="user_scheduled_task_runs")
    op.drop_table("user_scheduled_task_runs")
    op.drop_index("ix_user_scheduled_tasks_kind_status", table_name="user_scheduled_tasks")
    op.drop_index("ix_user_scheduled_tasks_status_next", table_name="user_scheduled_tasks")
    op.drop_index("ix_user_scheduled_tasks_status", table_name="user_scheduled_tasks")
    op.drop_index("ix_user_scheduled_tasks_capability_id", table_name="user_scheduled_tasks")
    op.drop_index("ix_user_scheduled_tasks_kind", table_name="user_scheduled_tasks")
    op.drop_index("ix_user_scheduled_tasks_owner", table_name="user_scheduled_tasks")
    op.drop_table("user_scheduled_tasks")
