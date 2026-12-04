"""Add the GitHub App installation to repositories

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-03 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "repositories", sa.Column("installation_id", sa.BigInteger(), nullable=True)
    )
    op.create_index(
        "ix_repositories_installation_id", "repositories", ["installation_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_repositories_installation_id", table_name="repositories")
    op.drop_column("repositories", "installation_id")
