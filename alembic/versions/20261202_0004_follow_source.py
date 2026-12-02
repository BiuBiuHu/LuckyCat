"""follow_symbols.source for holdings vs manual

Revision ID: 20261202_0004
Revises: 20261202_0003
Create Date: 2026-12-02
"""

from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "20261202_0004"
down_revision: Union[str, None] = "20261202_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "follow_symbols",
        sa.Column(
            "source",
            sa.String(length=16),
            server_default="manual",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("follow_symbols", "source")
