"""add_user_llm_keys

Revision ID: a1b2c3d4e5f6
Revises: e149f727d912
Create Date: 2026-11-12 17:45:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a1b2c3d4e5f6"
down_revision: str | Sequence[str] | None = "e149f727d912"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add user_llm_keys table for encrypted per-user provider API keys."""
    op.create_table(
        "user_llm_keys",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("encrypted_api_key", sa.Text(), nullable=False),
        sa.Column("key_hint", sa.String(length=16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", "provider", name="uq_user_llm_keys_user_provider"),
    )
    with op.batch_alter_table("user_llm_keys", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_user_llm_keys_id"), ["id"], unique=False)
        batch_op.create_index(batch_op.f("ix_user_llm_keys_user_id"), ["user_id"], unique=False)


def downgrade() -> None:
    """Drop user_llm_keys table."""
    with op.batch_alter_table("user_llm_keys", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_user_llm_keys_user_id"))
        batch_op.drop_index(batch_op.f("ix_user_llm_keys_id"))
    op.drop_table("user_llm_keys")
