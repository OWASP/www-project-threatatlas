"""add MCP scopes to API tokens

Revision ID: y2z3a4b5c6d7
Revises: x1y2z3a4b5c6
Create Date: 2026-12-09 00:00:00.000000
"""

from alembic import op
import sqlalchemy as sa

revision = "y2z3a4b5c6d7"
down_revision = "x1y2z3a4b5c6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Null = every MCP scope, so existing tokens keep their access.
    op.add_column("api_tokens", sa.Column("mcp_scopes", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("api_tokens", "mcp_scopes")
