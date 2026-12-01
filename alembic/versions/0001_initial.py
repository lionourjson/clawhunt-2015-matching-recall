"""Create employee-only match filter diagnostics.

Revision ID: 0001
Revises:
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "match_filter_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("source_item_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_company_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("org_id", sa.String(length=64), nullable=False),
        sa.Column("site_id", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_match_filter_logs_org_id", "match_filter_logs", ["org_id"])
    op.create_index("ix_match_filter_logs_site_id", "match_filter_logs", ["site_id"])
    op.create_index(
        "ix_match_filter_logs_scope_created",
        "match_filter_logs",
        ["org_id", "site_id", "source_item_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_match_filter_logs_scope_created", table_name="match_filter_logs")
    op.drop_index("ix_match_filter_logs_site_id", table_name="match_filter_logs")
    op.drop_index("ix_match_filter_logs_org_id", table_name="match_filter_logs")
    op.drop_table("match_filter_logs")
