"""Add acts.layout_flags JSONB array column so extraction tier routing preserves HTML table flags.

Revision ID: 0002_add_act_layout_flags
Revises: 0001_initial_schema
Create Date: 2026-12-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002_add_act_layout_flags"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "acts",
        sa.Column(
            "layout_flags",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "ck_acts_layout_flags_jsonb",
        "acts",
        sa.text("jsonb_typeof(layout_flags) = 'array'"),
    )


def downgrade() -> None:
    op.drop_constraint("ck_acts_layout_flags_jsonb", "acts", type_="check")
    op.drop_column("acts", "layout_flags")
