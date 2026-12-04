"""Keep a pasted token on its job, encrypted, so a separate worker can use it

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-04 18:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("encrypted_token", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "encrypted_token")
