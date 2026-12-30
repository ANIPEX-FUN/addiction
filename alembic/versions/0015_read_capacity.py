"""Index playback matching and source-specific job claims."""

from alembic import op

revision = "0015_read_capacity"
down_revision = "0014_anime_redirects"
branch_labels = None
depends_on = None

INDEXES = {
    "ix_jobs_source_claim": "jobs (source, priority, not_before, id) WHERE state = 'queued'",
    "ix_jobs_kind_claim": "jobs (source, kind, priority, not_before, id) WHERE state = 'queued'",
    **{
        f"ix_playback_{lang}": (
            f"anime (year, regexp_replace(lower(title_{lang}), "
            r"' (?:\[тв-([0-9]+)\]|season ([0-9]+))$', ' \1\2'))"
        )
        for lang in ("ru", "en")
    },
}


def upgrade():
    with op.get_context().autocommit_block():
        for name, definition in INDEXES.items():
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {definition}")


def downgrade():
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
