"""Initial tenant-isolated PostgreSQL schema."""
from alembic import op
from db.models import Base

revision = "0001_multi_user_schema"
down_revision = None
branch_labels = None
depends_on = None

def upgrade():
    bind = op.get_bind()
    Base.metadata.create_all(bind)
    if bind.dialect.name == "postgresql":
        for table in ("sessions", "financial_connections", "financial_accounts", "financial_transactions", "transaction_sources", "sync_state", "sync_runs", "webhook_events"):
            op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
            op.execute(f'ALTER TABLE "{table}" FORCE ROW LEVEL SECURITY')
            if table == "sessions":
                op.execute('''CREATE POLICY tenant_isolation ON sessions
                    USING (token_hash = nullif(current_setting('app.session_token_hash', true), ''))
                    WITH CHECK (token_hash = nullif(current_setting('app.session_token_hash', true), ''))''')
            else:
                op.execute(f'''CREATE POLICY tenant_isolation ON "{table}"
                    USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
                    WITH CHECK (user_id = nullif(current_setting('app.user_id', true), '')::uuid)''')
        op.execute('''CREATE POLICY verified_webhook_item_lookup ON financial_connections
            FOR SELECT USING (
                environment = 'sandbox'
                AND item_id = nullif(current_setting('app.webhook_item_id', true), '')
            )''')

def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute('DROP POLICY IF EXISTS verified_webhook_item_lookup ON financial_connections')
        for table in ("webhook_events", "sync_runs", "sync_state", "transaction_sources", "financial_transactions", "financial_accounts", "financial_connections", "sessions"):
            op.execute(f'DROP POLICY IF EXISTS tenant_isolation ON "{table}"')
    Base.metadata.drop_all(bind)
