"""Add target dates and archive markers without dropping proposal receipts."""
from alembic import op
import sqlalchemy as sa

revision = "0004_planning_preferences"
down_revision = "0003_assistant_persistence"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("assistant_preferences", sa.Column("target_date", sa.Date()))
    op.add_column("assistant_preferences", sa.Column("archived_at", sa.DateTime(timezone=True)))


def downgrade():
    op.drop_column("assistant_preferences", "target_date")
    op.drop_column("assistant_preferences", "archived_at")
