"""Track revisions to the raw values used by NAV adjustment."""

from alembic import op
import sqlalchemy as sa

revision = "f75b5f28f29c"
down_revision = "b6b194d81eb8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("fund_nav", sa.Column("adj_input_changed_at", sa.DateTime(timezone=True)))
    op.execute("""
        CREATE FUNCTION record_nav_adj_input_revision() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            NEW.adj_input_changed_at := clock_timestamp();
            RETURN NEW;
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER fund_nav_adj_input_revision
        BEFORE UPDATE OF unit_nav, accum_nav, adj_nav_src ON fund_nav
        FOR EACH ROW WHEN (
            (OLD.unit_nav, OLD.accum_nav, OLD.adj_nav_src)
            IS DISTINCT FROM
            (NEW.unit_nav, NEW.accum_nav, NEW.adj_nav_src)
        )
        EXECUTE FUNCTION record_nav_adj_input_revision()
    """)


def downgrade() -> None:
    op.execute("DROP TRIGGER fund_nav_adj_input_revision ON fund_nav")
    op.execute("DROP FUNCTION record_nav_adj_input_revision()")
    op.drop_column("fund_nav", "adj_input_changed_at")
