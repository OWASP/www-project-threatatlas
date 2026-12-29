"""add changesets (reviewable branches), agent write mode, diagram source

Revision ID: x1y2z3a4b5c6
Revises: w1x2y3z4a5b6
Create Date: 2026-12-08 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "x1y2z3a4b5c6"
down_revision = "w1x2y3z4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "changesets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("diagram_id", sa.Integer(), sa.ForeignKey("diagrams.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("summary", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("base_version", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("base_data", sa.JSON(), nullable=True),
        sa.Column("author_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("agent_name", sa.String(200), nullable=True),
        sa.Column("source_repo_url", sa.String(500), nullable=True),
        sa.Column("source_commit", sa.String(100), nullable=True),
        sa.Column("merged_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("merged_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("merged_version", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_changesets_diagram_id", "changesets", ["diagram_id"])
    op.create_table(
        "changeset_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("changeset_id", sa.Integer(), sa.ForeignKey("changesets.id", ondelete="CASCADE"), nullable=False),
        sa.Column("op", sa.String(40), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=True),
        sa.Column("evidence", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("review_note", sa.Text(), nullable=True),
        sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_id", sa.Integer(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_changeset_items_changeset_id", "changeset_items", ["changeset_id"])
    op.add_column("products", sa.Column("agent_write_mode", sa.String(20), nullable=False, server_default="propose"))
    for name, length in (("source_repo_url", 500), ("source_ref", 200), ("source_commit", 100), ("latest_commit", 100)):
        op.add_column("diagrams", sa.Column(name, sa.String(length), nullable=True))


def downgrade() -> None:
    for name in ("latest_commit", "source_commit", "source_ref", "source_repo_url"):
        op.drop_column("diagrams", name)
    op.drop_column("products", "agent_write_mode")
    op.drop_index("ix_changeset_items_changeset_id", "changeset_items")
    op.drop_table("changeset_items")
    op.drop_index("ix_changesets_diagram_id", "changesets")
    op.drop_table("changesets")
