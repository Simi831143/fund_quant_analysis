"""fund_manager unique nulls not distinct

Revision ID: 9707c84dcb39
Revises: fea425c2b511
Create Date: 2026-12-02 10:43:06.571806

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9707c84dcb39'
down_revision: Union[str, Sequence[str], None] = 'fea425c2b511'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_index("uq_mgr", table_name="fund_manager")
    op.create_index("uq_mgr", "fund_manager", ["ts_code", "name", "begin_date"], unique=True,
                    postgresql_nulls_not_distinct=True)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("uq_mgr", table_name="fund_manager")
    op.create_index("uq_mgr", "fund_manager", ["ts_code", "name", "begin_date"], unique=True)
