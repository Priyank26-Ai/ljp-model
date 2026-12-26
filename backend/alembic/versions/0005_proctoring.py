"""proctoring: violation limit, consent, events, snapshots

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("exams", sa.Column("max_violations", sa.Integer(), nullable=False, server_default="5"))
    op.add_column("attempts", sa.Column("proctoring_consent_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "violation_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("attempt_id", sa.Integer(), sa.ForeignKey("attempts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("type", sa.String(30), nullable=False),
        sa.Column("detail", sa.String(200), nullable=True),
        sa.Column("counted", sa.Boolean(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_violation_events_attempt_id", "violation_events", ["attempt_id"])
    op.create_table(
        "proctor_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("attempt_id", sa.Integer(), sa.ForeignKey("attempts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("storage_path", sa.String(500), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("faces", sa.Integer(), nullable=True),
        sa.Column("taken_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_proctor_snapshots_attempt_id", "proctor_snapshots", ["attempt_id"])
    op.create_index("ix_proctor_snapshots_taken_at", "proctor_snapshots", ["taken_at"])


def downgrade() -> None:
    op.drop_table("proctor_snapshots")
    op.drop_table("violation_events")
    op.drop_column("attempts", "proctoring_consent_at")
    op.drop_column("exams", "max_violations")
