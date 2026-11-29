"""Persist matching and missing required certifications.

Revision ID: 20261129_0007
Revises: 20261107_0006
"""

from __future__ import annotations

from typing import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261129_0007"
down_revision: str | None = "20261107_0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "analysis_results",
        sa.Column(
            "matching_certifications",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.add_column(
        "analysis_results",
        sa.Column(
            "missing_certifications",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.alter_column("analysis_results", "matching_certifications", server_default=None)
    op.alter_column("analysis_results", "missing_certifications", server_default=None)


def downgrade() -> None:
    op.drop_column("analysis_results", "missing_certifications")
    op.drop_column("analysis_results", "matching_certifications")
