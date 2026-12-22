"""initial mirror schema

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-22
"""

from __future__ import annotations

from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001_initial"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    # --- anime ---------------------------------------------------------------
    op.create_table(
        "anime",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("slug", sa.String(length=255), nullable=True),
        sa.Column("title_ru", sa.Text(), nullable=True),
        sa.Column("title_en", sa.Text(), nullable=True),
        sa.Column("title_jp", sa.Text(), nullable=True),
        sa.Column("kind", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=True),
        sa.Column("year", sa.Integer(), nullable=True),
        sa.Column("season", sa.String(length=16), nullable=True),
        sa.Column("episodes_total", sa.Integer(), nullable=True),
        sa.Column("episode_duration", sa.Integer(), nullable=True),
        sa.Column("score", sa.Numeric(precision=4, scale=2), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("poster_url", sa.Text(), nullable=True),
        sa.Column("genres", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
        sa.Column("studios", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'::text[]"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_anime"),
    )
    op.create_index("ix_anime_slug", "anime", ["slug"], unique=True)
    op.create_index("ix_anime_kind", "anime", ["kind"])
    op.create_index("ix_anime_status", "anime", ["status"])
    op.create_index("ix_anime_year", "anime", ["year"])
    op.create_index("ix_anime_year_season", "anime", ["year", "season"])

    # --- anime_external_ids --------------------------------------------------
    op.create_table(
        "anime_external_ids",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("anime_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=False),
        sa.Column("id_type", sa.String(length=32), server_default="source", nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["anime_id"], ["anime.id"], name="fk_anime_external_ids_anime_id_anime", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_anime_external_ids"),
        sa.UniqueConstraint(
            "source", "id_type", "external_id", name="uq_anime_external_ids_identity"
        ),
    )
    op.create_index("ix_anime_external_ids_anime_id", "anime_external_ids", ["anime_id"])
    op.create_index("ix_anime_external_ids_lookup", "anime_external_ids", ["source", "external_id"])

    # --- anime_titles --------------------------------------------------------
    op.create_table(
        "anime_titles",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("anime_id", sa.BigInteger(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("lang", sa.String(length=8), server_default="ru", nullable=False),
        sa.Column("kind", sa.String(length=16), server_default="main", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["anime_id"], ["anime.id"], name="fk_anime_titles_anime_id_anime", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_anime_titles"),
        sa.UniqueConstraint("anime_id", "title", "lang", "kind", name="uq_anime_titles_unique"),
    )
    op.create_index("ix_anime_titles_anime_id", "anime_titles", ["anime_id"])
    op.create_index(
        "ix_anime_titles_title_trgm",
        "anime_titles",
        ["title"],
        postgresql_using="gin",
        postgresql_ops={"title": "gin_trgm_ops"},
    )

    # --- episodes ------------------------------------------------------------
    op.create_table(
        "episodes",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("anime_id", sa.BigInteger(), nullable=False),
        sa.Column("season", sa.Integer(), server_default="1", nullable=False),
        sa.Column("number", sa.Integer(), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("air_date", sa.Date(), nullable=True),
        sa.Column("is_released", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["anime_id"], ["anime.id"], name="fk_episodes_anime_id_anime", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_episodes"),
        sa.UniqueConstraint("anime_id", "season", "number", name="uq_episodes_anime_season_number"),
    )

    # --- translations --------------------------------------------------------
    op.create_table(
        "translations",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("anime_id", sa.BigInteger(), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("translation_id", sa.String(length=128), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("type", sa.String(length=32), nullable=True),
        sa.Column("player", sa.String(length=32), nullable=True),
        sa.Column("series_from", sa.Integer(), nullable=True),
        sa.Column("series_to", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["anime_id"], ["anime.id"], name="fk_translations_anime_id_anime", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_translations"),
        sa.UniqueConstraint("anime_id", "source", "translation_id", name="uq_translations_identity"),
    )
    op.create_index("ix_translations_anime_id", "translations", ["anime_id"])

    # --- video_sources -------------------------------------------------------
    op.create_table(
        "video_sources",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("anime_id", sa.BigInteger(), nullable=False),
        sa.Column("episode_id", sa.BigInteger(), nullable=True),
        sa.Column("translation_id", sa.BigInteger(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("quality", sa.Integer(), nullable=True),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("headers", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("timecodes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("stream_key", sa.String(length=255), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("state", sa.String(length=16), server_default="ready", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('embed', 'hls', 'mp4', 'dash')", name="ck_video_sources_kind"),
        sa.CheckConstraint("state IN ('ready', 'expired', 'failed')", name="ck_video_sources_state"),
        sa.ForeignKeyConstraint(
            ["anime_id"], ["anime.id"], name="fk_video_sources_anime_id_anime", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["episode_id"], ["episodes.id"], name="fk_video_sources_episode_id_episodes", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["translation_id"],
            ["translations.id"],
            name="fk_video_sources_translation_id_translations",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_video_sources"),
        sa.UniqueConstraint("stream_key", name="uq_video_sources_stream_key"),
    )
    op.create_index(
        "ix_video_sources_lookup", "video_sources", ["anime_id", "episode_id", "source", "state"]
    )
    op.create_index("ix_video_sources_expires_at", "video_sources", ["expires_at"])

    # --- raw_snapshots -------------------------------------------------------
    op.create_table(
        "raw_snapshots",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("operation", sa.String(length=64), nullable=False),
        sa.Column("params_hash", sa.String(length=64), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload_bytes", sa.Integer(), server_default="0", nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_raw_snapshots"),
    )
    op.create_index(
        "ix_raw_snapshots_lookup", "raw_snapshots", ["source", "operation", "params_hash", "fetched_at"]
    )
    op.create_index("ix_raw_snapshots_expires_at", "raw_snapshots", ["expires_at"])

    # --- data_freshness ------------------------------------------------------
    op.create_table(
        "data_freshness",
        sa.Column("entity_type", sa.String(length=32), nullable=False),
        sa.Column("entity_key", sa.String(length=128), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fresh_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("stale_until", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("entity_type", "entity_key", "source", name="pk_data_freshness"),
    )
    op.create_index("ix_data_freshness_lookup", "data_freshness", ["entity_type", "entity_key"])

    # --- jobs ----------------------------------------------------------------
    op.create_table(
        "jobs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("job_key", sa.String(length=200), nullable=False),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("kind", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("priority", sa.SmallInteger(), server_default="100", nullable=False),
        sa.Column("state", sa.String(length=16), server_default="queued", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_attempts", sa.Integer(), server_default="5", nullable=False),
        sa.Column("not_before", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("locked_by", sa.String(length=128), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("state IN ('queued', 'running', 'done', 'failed', 'dead')", name="ck_jobs_state"),
        sa.PrimaryKeyConstraint("id", name="pk_jobs"),
    )
    op.create_index(
        "uq_jobs_active_key",
        "jobs",
        ["job_key"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued', 'running')"),
    )
    op.create_index(
        "ix_jobs_claim_queued",
        "jobs",
        ["priority", "not_before", "id"],
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index("ix_jobs_source_state", "jobs", ["source", "state"])
    op.create_index(
        "ix_jobs_running_locked_at",
        "jobs",
        ["locked_at"],
        postgresql_where=sa.text("state = 'running'"),
    )

    # --- schedule_entries ----------------------------------------------------
    op.create_table(
        "schedule_entries",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("anime_id", sa.BigInteger(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("air_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("episode_number", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["anime_id"], ["anime.id"], name="fk_schedule_entries_anime_id_anime", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_schedule_entries"),
        sa.UniqueConstraint(
            "source", "external_id", "air_at", "episode_number", name="uq_schedule_entries_identity"
        ),
    )
    op.create_index("ix_schedule_entries_air_at", "schedule_entries", ["air_at"])
    op.create_index("ix_schedule_entries_anime_id", "schedule_entries", ["anime_id"])

    # --- updates -------------------------------------------------------------
    op.create_table(
        "updates",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("anime_id", sa.BigInteger(), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("external_id", sa.String(length=128), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["anime_id"], ["anime.id"], name="fk_updates_anime_id_anime", ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name="pk_updates"),
        sa.UniqueConstraint("source", "external_id", name="uq_updates_identity"),
    )
    op.create_index("ix_updates_published_at", "updates", ["published_at"])
    op.create_index("ix_updates_anime_id", "updates", ["anime_id"])

    # --- source_state --------------------------------------------------------
    op.create_table(
        "source_state",
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("rate_limit_rps", sa.Numeric(precision=6, scale=2), server_default="1.0", nullable=False),
        sa.Column("burst", sa.Integer(), server_default="1", nullable=False),
        sa.Column("concurrency", sa.Integer(), server_default="1", nullable=False),
        sa.Column("circuit_open_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("token", sa.Text(), nullable=True),
        sa.Column("token_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("source", name="pk_source_state"),
    )

    source_state = sa.table(
        "source_state",
        sa.column("source", sa.String),
        sa.column("enabled", sa.Boolean),
        sa.column("rate_limit_rps", sa.Numeric),
        sa.column("burst", sa.Integer),
        sa.column("concurrency", sa.Integer),
    )
    op.bulk_insert(
        source_state,
        [
            {"source": "aniliberty", "enabled": True, "rate_limit_rps": Decimal("3.0"), "burst": 5, "concurrency": 2},
            {"source": "shikimori", "enabled": True, "rate_limit_rps": Decimal("1.0"), "burst": 2, "concurrency": 1},
            {"source": "animego", "enabled": True, "rate_limit_rps": Decimal("1.0"), "burst": 2, "concurrency": 1},
            {"source": "kodik", "enabled": True, "rate_limit_rps": Decimal("3.0"), "burst": 4, "concurrency": 2},
            {"source": "jutsu", "enabled": True, "rate_limit_rps": Decimal("1.0"), "burst": 1, "concurrency": 1},
            {"source": "links", "enabled": True, "rate_limit_rps": Decimal("2.0"), "burst": 3, "concurrency": 2},
        ],
    )


def downgrade() -> None:
    op.drop_table("source_state")
    op.drop_table("updates")
    op.drop_table("schedule_entries")
    op.drop_table("jobs")
    op.drop_table("data_freshness")
    op.drop_table("raw_snapshots")
    op.drop_table("video_sources")
    op.drop_table("translations")
    op.drop_table("episodes")
    op.drop_table("anime_titles")
    op.drop_table("anime_external_ids")
    op.drop_table("anime")
