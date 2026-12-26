"""AI viva: exam kind and conversation turns

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("exams", sa.Column("kind", sa.String(10), nullable=False, server_default="written"))
    op.create_table(
        "viva_turns",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("attempt_id", sa.Integer(), sa.ForeignKey("attempts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("question_id", sa.Integer(), sa.ForeignKey("questions.id"), nullable=False),
        sa.Column("role", sa.String(10), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("attempt_id", "seq", name="uq_viva_turn_seq"),
    )
    op.create_index("ix_viva_turns_attempt_id", "viva_turns", ["attempt_id"])
    op.create_index("ix_viva_turns_question_id", "viva_turns", ["question_id"])


def downgrade() -> None:
    op.drop_table("viva_turns")
    op.drop_column("exams", "kind")
