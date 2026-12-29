"""Keep premiere checks off the large JSONB payload during catalog sorts."""

import sqlalchemy as sa

from alembic import op

revision = "0012_premiere_iso"
down_revision = "0011_score_votes"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("anime", sa.Column("premiere_iso", sa.Text(), sa.Computed("info ->> 'aired_on'", persisted=True)))


def downgrade():
    op.drop_column("anime", "premiere_iso")
