"""Let maintainers confirm or reject extracted decisions

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-04 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

review_state = sa.Enum("unreviewed", "confirmed", "rejected", name="review_state")


def upgrade() -> None:
    review_state.create(op.get_bind())
    op.add_column(
        "decisions",
        sa.Column("review", review_state, nullable=False, server_default="unreviewed"),
    )
    op.add_column(
        "decisions", sa.Column("reviewed_by", sa.String(length=255), nullable=True)
    )
    op.add_column(
        "decisions",
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_decisions_review", "decisions", ["review"])


def downgrade() -> None:
    op.drop_index("ix_decisions_review", table_name="decisions")
    op.drop_column("decisions", "reviewed_at")
    op.drop_column("decisions", "reviewed_by")
    op.drop_column("decisions", "review")
    review_state.drop(op.get_bind())
