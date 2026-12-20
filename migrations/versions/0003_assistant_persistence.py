"""Persist tenant-owned assistant conversations and confirmed preferences."""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

revision = "0003_assistant_persistence"
down_revision = "0002_statement_accounts"
branch_labels = None
depends_on = None


def upgrade():
    payload_type = sa.JSON().with_variant(JSONB(), "postgresql")
    op.create_table(
        "assistant_conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("context", payload_type, nullable=False),
        sa.Column("messages", payload_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("revision >= 0", name="ck_assistant_conversation_revision"),
    )
    op.create_index("ix_assistant_conversations_owner_updated", "assistant_conversations",
                    ["user_id", "updated_at"])
    op.create_table(
        "assistant_preferences",
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.String(6), nullable=False),
        sa.Column("label", sa.String(200), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("amount", sa.String(24), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("kind IN ('budget', 'goal', 'saved')", name="ck_assistant_preference_kind"),
    )
    if op.get_context().dialect.name == "postgresql":
        for table in ("assistant_conversations", "assistant_preferences"):
            owner = "user_id = NULLIF(current_setting('app.user_id', true), '')::uuid"
            op.execute(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY")
            op.execute(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY")
            op.execute(f"CREATE POLICY tenant_isolation ON public.{table} "
                       f"USING ({owner}) WITH CHECK ({owner})")


def downgrade():
    op.drop_table("assistant_preferences")
    op.drop_table("assistant_conversations")
