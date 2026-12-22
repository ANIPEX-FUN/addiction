"""Track the actual end of long-running shows."""
import sqlalchemy as sa

from alembic import op

revision = "0004_release_date"
down_revision = "0003_search"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("anime", sa.Column("released_on", sa.Date(), nullable=True))


def downgrade():
    op.drop_column("anime", "released_on")
