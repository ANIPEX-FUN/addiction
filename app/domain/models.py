"""SQLAlchemy-модели каталога Addiction v2.

Схема соответствует начальной миграции alembic/versions/0001_initial.py.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Computed,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.hybrid import hybrid_property
from sqlalchemy.orm import DeclarativeBase, Mapped, column_property, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Studio(Base):
    __tablename__ = "studios"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    slug: Mapped[str] = mapped_column(Text, unique=True)
    mal_id: Mapped[int | None] = mapped_column(Integer)
    description: Mapped[str | None] = mapped_column(Text)
    description_ru: Mapped[str | None] = mapped_column(Text)
    established: Mapped[date | None] = mapped_column(Date)
    website: Mapped[str | None] = mapped_column(Text)
    logo: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    next_sync_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    __table_args__ = (Index("ix_studios_name", func.lower(name), unique=True),)


class AnimeStudio(Base):
    __tablename__ = "anime_studios"
    __table_args__ = (Index("ix_studio_credits", "studio_id", "anime_id"),)

    anime_id: Mapped[int] = mapped_column(ForeignKey("anime.id", ondelete="CASCADE"), primary_key=True)
    studio_id: Mapped[int] = mapped_column(ForeignKey("studios.id", ondelete="CASCADE"), primary_key=True)


class Anime(TimestampMixin, Base):
    __tablename__ = "anime"
    __table_args__ = (
        Index("ix_anime_slug", "slug", unique=True),
        Index("ix_anime_kind", "kind"),
        Index("ix_anime_status", "status"),
        Index("ix_anime_year", "year"),
        Index("ix_anime_year_season", "year", "season"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    slug: Mapped[str | None] = mapped_column(String(255), nullable=True)
    title_ru: Mapped[str | None] = mapped_column(Text, nullable=True)
    title_en: Mapped[str | None] = mapped_column(Text, nullable=True)
    title_jp: Mapped[str | None] = mapped_column(Text, nullable=True)
    kind: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    info: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    released_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    season: Mapped[str | None] = mapped_column(String(16), nullable=True)
    episodes_total: Mapped[int | None] = mapped_column(Integer, nullable=True)
    episode_duration: Mapped[int | None] = mapped_column(Integer, nullable=True)
    premiere_iso: Mapped[str | None] = mapped_column(Text, Computed("info ->> 'aired_on'", persisted=True))
    score_votes: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), default=0)
    score: Mapped[float | None] = mapped_column(Numeric(4, 2), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    poster_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    genres: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"), default=list
    )
    studios: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]"), default=list
    )


class AnimeExternalId(TimestampMixin, Base):
    __tablename__ = "anime_external_ids"
    __table_args__ = (
        UniqueConstraint("source", "id_type", "external_id", name="uq_anime_external_ids_identity"),
        Index("ix_anime_external_ids_anime_id", "anime_id"),
        Index("ix_anime_external_ids_lookup", "source", "external_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anime_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(512), nullable=False)
    id_type: Mapped[str] = mapped_column(String(32), nullable=False, server_default="source", default="source")
    url: Mapped[str | None] = mapped_column(Text, nullable=True)


class AnimeTitle(TimestampMixin, Base):
    __tablename__ = "anime_titles"
    __table_args__ = (
        UniqueConstraint("anime_id", "title", "lang", "kind", name="uq_anime_titles_unique"),
        Index("ix_anime_titles_anime_id", "anime_id"),
        Index(
            "ix_anime_titles_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anime_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    lang: Mapped[str] = mapped_column(String(8), nullable=False, server_default="ru", default="ru")
    kind: Mapped[str] = mapped_column(String(16), nullable=False, server_default="main", default="main")


class Episode(TimestampMixin, Base):
    __tablename__ = "episodes"
    __table_args__ = (UniqueConstraint("anime_id", "season", "number", name="uq_episodes_anime_season_number"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anime_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False)
    season: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", default=1)
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    air_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    info: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    is_synthetic: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    is_released: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="false", default=False)


class Translation(TimestampMixin, Base):
    __tablename__ = "translations"
    __table_args__ = (
        UniqueConstraint("anime_id", "source", "translation_id", name="uq_translations_identity"),
        Index("ix_translations_anime_id", "anime_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anime_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    translation_id: Mapped[str] = mapped_column(String(128), nullable=False)
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    player: Mapped[str | None] = mapped_column(String(32), nullable=True)
    series_from: Mapped[int | None] = mapped_column(Integer, nullable=True)
    series_to: Mapped[int | None] = mapped_column(Integer, nullable=True)


class VideoSource(TimestampMixin, Base):
    __tablename__ = "video_sources"
    __table_args__ = (
        UniqueConstraint("stream_key", name="uq_video_sources_stream_key"),
        CheckConstraint("kind IN ('embed', 'hls', 'mp4', 'dash')", name="kind"),
        CheckConstraint("state IN ('ready', 'expired', 'failed')", name="state"),
        Index("ix_video_sources_lookup", "anime_id", "episode_id", "source", "state"),
        Index("ix_video_sources_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anime_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("anime.id", ondelete="CASCADE"), nullable=False)
    episode_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("episodes.id", ondelete="CASCADE"), nullable=True
    )
    translation_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("translations.id", ondelete="CASCADE"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    quality: Mapped[int | None] = mapped_column(Integer, nullable=True)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    headers: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    timecodes: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    stream_key: Mapped[str] = mapped_column(String(255), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False, server_default="ready", default="ready")


class TitleStats(Base):
    __tablename__ = "title_stats"

    anime_id: Mapped[int] = mapped_column(ForeignKey("anime.id", ondelete="CASCADE"), primary_key=True)
    released: Mapped[int] = mapped_column(Integer, server_default="0")
    translations: Mapped[int] = mapped_column(Integer, server_default="0")
    video_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), index=True)
    episode_expiries: Mapped[list[datetime]] = mapped_column(ARRAY(DateTime(timezone=True)), server_default="{}")


class SnapshotPayload(Base):
    __tablename__ = "snapshot_payloads"

    digest: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    body: Mapped[object] = mapped_column(JSONB)


class RawSnapshot(Base):
    __tablename__ = "raw_snapshots"
    __table_args__ = (
        Index("ix_raw_snapshots_lookup", "source", "operation", "params_hash", "fetched_at"),
        Index("ix_raw_snapshots_expires_at", "expires_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    operation: Mapped[str] = mapped_column(String(64), nullable=False)
    params_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    _inline: Mapped[object] = mapped_column("payload", JSONB, nullable=True)
    payload_digest: Mapped[bytes | None] = mapped_column(ForeignKey("snapshot_payloads.digest"), index=True)
    _shared = column_property(
        select(SnapshotPayload.body)
        .where(SnapshotPayload.digest == payload_digest)
        .correlate_except(SnapshotPayload)
        .scalar_subquery()
    )

    @hybrid_property
    def payload(self):
        return self._inline if self.payload_digest is None else self._shared

    @payload.setter
    def payload(self, value):
        self._inline = value

    @payload.expression
    def payload(cls):
        return func.coalesce(cls._inline, cls._shared)

    payload_bytes: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class DataFreshness(Base):
    __tablename__ = "data_freshness"
    __table_args__ = (Index("ix_data_freshness_lookup", "entity_type", "entity_key"),)

    entity_type: Mapped[str] = mapped_column(String(32), primary_key=True)
    entity_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    fresh_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stale_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("state IN ('queued', 'running', 'done', 'failed', 'dead')", name="state"),
        Index(
            "uq_jobs_active_key",
            "job_key",
            unique=True,
            postgresql_where=text("state IN ('queued', 'running')"),
        ),
        Index(
            "ix_jobs_claim_queued",
            "priority",
            "not_before",
            "id",
            postgresql_where=text("state = 'queued'"),
        ),
        Index("ix_jobs_source_state", "source", "state"),
        Index("ix_jobs_running_locked_at", "locked_at", postgresql_where=text("state = 'running'")),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    traceparent: Mapped[str | None] = mapped_column(String(55), nullable=True)
    job_key: Mapped[str] = mapped_column(String(200), nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"), default=dict)
    priority: Mapped[int] = mapped_column(SmallInteger, nullable=False, server_default="100", default=100)
    state: Mapped[str] = mapped_column(String(16), nullable=False, server_default="queued", default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="5", default=5)
    not_before: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    locked_by: Mapped[str | None] = mapped_column(String(128), nullable=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)


class ScheduleEntry(TimestampMixin, Base):
    __tablename__ = "schedule_entries"
    __table_args__ = (
        UniqueConstraint("source", "external_id", "air_at", "episode_number", name="uq_schedule_entries_identity"),
        Index("ix_schedule_entries_air_at", "air_at"),
        Index("ix_schedule_entries_anime_id", "anime_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anime_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("anime.id", ondelete="SET NULL"), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(512), nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    air_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    episode_number: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0", default=0)


class UpdateEntry(Base):
    __tablename__ = "updates"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="uq_updates_identity"),
        Index("ix_updates_published_at", "published_at"),
        Index("ix_updates_anime_id", "anime_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    anime_id: Mapped[int | None] = mapped_column(BigInteger, ForeignKey("anime.id", ondelete="SET NULL"), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    external_id: Mapped[str] = mapped_column(String(512), nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    title: Mapped[str | None] = mapped_column(Text, nullable=True)
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    published_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


class SourceState(Base):
    __tablename__ = "source_state"

    source: Mapped[str] = mapped_column(String(32), primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="true", default=True)
    rate_limit_rps: Mapped[float] = mapped_column(Numeric(6, 2), nullable=False, server_default="1.0", default=1.0)
    burst: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", default=1)
    concurrency: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1", default=1)
    circuit_open_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    token: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now()
    )


class AnimeSection(Base):
    __tablename__ = "anime_sections"
    anime_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("anime.id", ondelete="CASCADE"), primary_key=True)
    section: Mapped[str] = mapped_column(String(32), primary_key=True)
    data: Mapped[dict] = mapped_column(JSONB)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
