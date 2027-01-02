from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

FreshnessLabel = Literal["fresh", "stale", "missing", "local"]


class Meta(BaseModel):
    fetched_at: datetime | None = None
    fresh_until: datetime | None = None
    stale_until: datetime | None = None
    stale: bool = False
    freshness: FreshnessLabel = "fresh"
    sources: list[str] = Field(default_factory=list)
    job_id: int | None = None
    refresh_queued: bool = False


class PendingResponse(BaseModel):
    status: Literal["pending"] = "pending"
    meta: Meta


class ErrorBody(BaseModel):
    code: str
    message: str


class ErrorResponse(BaseModel):
    error: ErrorBody


class ExternalIdOut(BaseModel):
    source: str
    external_id: str
    id_type: str
    url: str | None = None


class AnimeListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    slug: str | None = None
    title_ru: str | None = None
    title_en: str | None = None
    title_jp: str | None = None
    kind: str | None = None
    status: str | None = None
    year: int | None = None
    season: str | None = None
    episodes_aired: int | None = None
    external_ids: list[ExternalIdOut] = Field(default_factory=list)
    rating: str | None = None
    country: str | None = None
    aired_on: str | None = None
    released_on: str | None = None
    next_episode_at: datetime | None = None
    backdrop_url: str | None = None
    poster_original_url: str | None = None
    votes_by_source: dict[str, int] = Field(default_factory=dict)
    scores_by_source: dict[str, float] = Field(default_factory=dict)
    episodes_total: int | None = None
    score: float | None = None
    poster_url: str | None = None
    genres: list[str] = Field(default_factory=list)


class AnimeDetail(AnimeListItem):
    metadata_sources: list[str] = Field(default_factory=list)
    source_material: str | None = None
    tags: list[str] = Field(default_factory=list)
    descriptions_by_source: dict[str,str] = Field(default_factory=dict)
    posters_by_source: dict[str,str] = Field(default_factory=dict)
    dubbing_team: list[dict] = Field(default_factory=list)
    related_titles: list[dict] = Field(default_factory=list)
    characters: list[dict] | None = None
    staff: list[dict] | None = None
    seiyuu: list[dict] | None = None
    episode_duration: int | None = None
    description: str | None = None
    studios: list[str] = Field(default_factory=list)
    screenshots: list[dict] = Field(default_factory=list)
    trailers: list[dict] = Field(default_factory=list)
    score_stats: list[dict] = Field(default_factory=list)
    franchise: str | None = None
    titles: list[str] = Field(default_factory=list)


class AnimeEnvelope(BaseModel):
    item: AnimeDetail
    meta: Meta


class EpisodeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    season: int
    number: int
    title: str | None = None
    air_date: str | None = None
    is_released: bool
    is_synthetic: bool | None = None
    duration: int | None = None
    preview_url: str | None = None
    description: str | None = None
    opening: dict | None = None
    ending: dict | None = None
    recap: dict | None = None
    available_qualities: list[int] = Field(default_factory=list)
    available_translations: list[TranslationOut] = Field(default_factory=list)
    is_blocked_by_geo: bool | None = None
    is_blocked_by_copyrights: bool | None = None


class EpisodeListResponse(BaseModel):
    items: list[EpisodeOut]
    meta: Meta


class TranslationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    source: str
    translation_id: str
    name: str | None = None
    type: str | None = None
    player: str | None = None
    series_from: int | None = None
    series_to: int | None = None


class TranslationListResponse(BaseModel):
    items: list[TranslationOut]
    meta: Meta


class StreamTranslation(BaseModel):
    id: int
    source: str
    translation_id: str
    name: str | None = None
    type: str | None = None
    player: str | None = None


class StreamOut(BaseModel):
    provider: str
    id: int
    source: str
    kind: str
    quality: int | None = None
    url: str
    headers: dict = Field(default_factory=dict)
    timecodes: dict | None = None
    translation: StreamTranslation | None = None
    resolved_at: datetime | None = None
    expires_at: datetime | None = None


class SubtitleTrack(BaseModel):
    source: str
    translation_id: int
    author: str
    language: str
    format: str
    url: str
    duration_seconds: float | None = None


class SubtitlesResponse(BaseModel):
    items: list[SubtitleTrack]


class StreamsResponse(BaseModel):
    embed_only: bool
    items: list[StreamOut]
    meta: Meta


class PlayerTranslation(BaseModel):
    source: str
    type: str | None
    modes: list[str]
    qualities: list[int]
    embed_only: bool
    id: int
    name: str | None


class EpisodePlayer(BaseModel):
    provider: str
    translations: list[PlayerTranslation]


class PlayersResponse(BaseModel):
    items: list[EpisodePlayer]
    meta: Meta


class ResolveStreamRequest(BaseModel):
    provider: str | None = Field(default=None, max_length=40, pattern=r"\S")
    anime_id: int = Field(gt=0)
    episode_number: int = Field(ge=0)
    season: int = Field(default=1, ge=0)
    translation_id: int | None = Field(default=None, gt=0, description="Internal translation.id from players")
    source: str | None = Field(default=None, max_length=32)
    quality: int | None = Field(default=None, ge=0, le=4320)


class ResolveStreamResponse(BaseModel):
    status: Literal["pending"] = "pending"
    job_id: int
    meta: Meta


class AnimePreview(AnimeListItem):
    short_description: str | None = Field(max_length=200)


class SearchResponse(BaseModel):
    items: list[AnimePreview]
    total: int
    limit: int
    offset: int
    meta: Meta


class CatalogResponse(BaseModel):
    items: list[AnimePreview]
    total: int
    page: int
    limit: int
    meta: Meta


class CatalogFiltersResponse(BaseModel):
    genre_tree: dict[str,dict[str,list[str]]]
    genres: list[str]
    studios: list[str]
    kinds: list[str]
    statuses: list[str]
    seasons: list[str]
    year_min: int | None = None
    year_max: int | None = None
    meta: Meta


class RandomResponse(BaseModel):
    items: list[AnimeListItem]
    meta: Meta


class ScheduleEntryOut(BaseModel):
    release_type: Literal["original", "dub"]
    time_precision: Literal["source", "estimated", "day"]
    sources: list[str]
    warnings: list[str]
    id: int
    anime_id: int | None = None
    source: str
    external_id: str
    title: str | None = None
    air_at: datetime
    episode_number: int
    anime_title: str | None = None
    anime_poster_url: str | None = None
    anime_slug: str | None = None


class ScheduleResponse(BaseModel):
    items: list[ScheduleEntryOut]
    meta: Meta


class UpdateOut(BaseModel):
    id: int
    anime_id: int | None = None
    source: str
    external_id: str
    kind: str
    title: str | None = None
    url: str | None = None
    published_at: datetime
    anime_title: str | None = None
    anime_slug: str | None = None


class UpdatesResponse(BaseModel):
    items: list[UpdateOut]
    meta: Meta


class SeasonResponse(BaseModel):
    unscheduled: list[AnimeListItem] = Field(default_factory=list)
    year: int
    season: str
    items: list[AnimeListItem]
    meta: Meta


class JobOut(BaseModel):
    id: int
    job_key: str
    source: str
    kind: str
    payload: dict
    priority: int
    state: str
    attempts: int
    max_attempts: int
    not_before: datetime
    locked_by: str | None = None
    locked_at: datetime | None = None
    last_error: str | None = None
    created_at: datetime
    updated_at: datetime


class JobEnvelope(BaseModel):
    item: JobOut
    meta: Meta


class SourceOut(BaseModel):
    source: str
    enabled: bool
    rate_limit_rps: float
    burst: int
    concurrency: int
    circuit_open: bool
    circuit_open_until: datetime | None = None
    last_success_at: datetime | None = None
    last_error: str | None = None
    token_configured: bool = False
    token_checked_at: datetime | None = None
    queued: int = 0
    running: int = 0
    queue_age_seconds: float | None = None


class SourcesResponse(BaseModel):
    items: list[SourceOut]
    redis_available: bool
    meta: Meta


class JobRefOut(BaseModel):
    id: int
    state: str
    attempts: int


class AdminRefreshRequest(BaseModel):
    kind: str = Field(min_length=1, max_length=64)
    source: str = Field(min_length=1, max_length=32)
    payload: dict = Field(default_factory=dict)
    priority: int | None = Field(default=None, ge=0, le=32767)


class AdminRefreshResponse(BaseModel):
    status: Literal["queued"] = "queued"
    job: JobRefOut
    meta: Meta
