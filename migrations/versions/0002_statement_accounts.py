"""Permit tenant-owned statement accounts without a provider connection."""
from alembic import op

revision = "0002_statement_accounts"
down_revision = "0001_multi_user_schema"
branch_labels = None
depends_on = None


def upgrade():
    if op.get_context().dialect.name != "postgresql":
        return
    op.alter_column("financial_accounts", "connection_id", nullable=True)
    # Revision 0001 uses live metadata; fresh installs already have this FK.
    op.execute("""
        DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_constraint
                WHERE conrelid = 'financial_accounts'::regclass AND conname = 'fk_account_user')
            THEN
                ALTER TABLE financial_accounts ADD CONSTRAINT fk_account_user
                    FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE;
            END IF;
        END $$;
    """)


def downgrade():
    if op.get_context().dialect.name == "postgresql":
        # Fails rather than deleting history if any statement-only account exists.
        op.alter_column("financial_accounts", "connection_id", nullable=False)
        op.drop_constraint("fk_account_user", "financial_accounts", type_="foreignkey")
