"""Store complete fee terms when the provider publishes a formula."""
from alembic import op
import sqlalchemy as sa

revision = "d1e5937842af"
down_revision = "f75b5f28f29c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("fund_fee_schedule", "raw_rate", type_=sa.Text())


def downgrade() -> None:
    op.alter_column("fund_fee_schedule", "raw_rate", type_=sa.String(128))

