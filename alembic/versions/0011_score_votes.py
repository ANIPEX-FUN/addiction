"""Store the volume of ratings used for catalog ranking."""

import sqlalchemy as sa

from alembic import op
from app.domain.ratings import score_votes

revision = "0011_score_votes"
down_revision = "0010_anilib_search"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("anime", sa.Column("score_votes", sa.BigInteger(), nullable=False, server_default="0"))
    db = op.get_bind()
    last_id = 0
    while rows := db.execute(
        sa.text("SELECT id, info FROM anime WHERE id > :last ORDER BY id LIMIT 500"),
        {"last": last_id},
    ).all():
        changes = [{"id": row.id, "votes": n} for row in rows if (n := score_votes(row.info))]
        if changes:
            db.execute(sa.text("UPDATE anime SET score_votes = :votes WHERE id = :id"), changes)
        last_id = rows[-1].id


def downgrade():
    op.drop_column("anime", "score_votes")
