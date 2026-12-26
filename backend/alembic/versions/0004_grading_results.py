"""add grading columns to attempts and answers

Revision ID: 0004_grading_results
Revises: 0003_assignments_attempts
Create Date: 2026-12-14
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("attempts", sa.Column("grading_status", sa.String(length=20), server_default="pending", nullable=False))
    op.add_column("attempts", sa.Column("score", sa.Float(), nullable=True))
    op.add_column("attempts", sa.Column("max_score", sa.Float(), nullable=True))
    op.add_column("attempts", sa.Column("graded_at", sa.DateTime(timezone=True), nullable=True))

    op.add_column("answers", sa.Column("score", sa.Float(), nullable=True))
    op.add_column("answers", sa.Column("is_correct", sa.Boolean(), nullable=True))
    op.add_column("answers", sa.Column("feedback", sa.Text(), nullable=True))
    op.add_column("answers", sa.Column("graded_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("answers", "graded_at")
    op.drop_column("answers", "feedback")
    op.drop_column("answers", "is_correct")
    op.drop_column("answers", "score")

    op.drop_column("attempts", "graded_at")
    op.drop_column("attempts", "max_score")
    op.drop_column("attempts", "score")
    op.drop_column("attempts", "grading_status")
