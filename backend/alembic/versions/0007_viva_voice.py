"""viva: how an answer was given (typed or voice)

Revision ID: 0007
Revises: 0006
"""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("viva_turns", sa.Column("via", sa.String(10), nullable=False, server_default="text"))


def downgrade() -> None:
    op.drop_column("viva_turns", "via")
