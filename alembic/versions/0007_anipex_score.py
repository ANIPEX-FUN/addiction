"""Recalculate existing AniPex ratings from stored provider metadata."""

import sqlalchemy as sa

from alembic import op
from app.domain.ratings import anipex_score

revision = "0007_anipex_score"
down_revision = "0006_jikan"
branch_labels = None
depends_on = None


def upgrade():
    db = op.get_bind()
    last_id = 0
    while rows := db.execute(
        sa.text("SELECT id, info, score FROM anime WHERE id > :last ORDER BY id LIMIT 500 FOR UPDATE"),
        {"last": last_id},
    ).all():
        changes = []
        for row in rows:
            score = anipex_score(row.info)
            if score is not None and score != row.score:
                changes.append({"score": score, "id": row.id})
        if changes:
            db.execute(sa.text("UPDATE anime SET score = :score WHERE id = :id"), changes)
        last_id = rows[-1].id


def downgrade():
    # The previous writer's identity was never recorded.
    pass
