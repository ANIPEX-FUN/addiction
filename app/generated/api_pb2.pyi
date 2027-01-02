from google.protobuf import struct_pb2 as _struct_pb2
from google.protobuf.internal import containers as _containers
from google.protobuf import descriptor as _descriptor
from google.protobuf import message as _message
from collections.abc import Iterable as _Iterable, Mapping as _Mapping
from typing import ClassVar as _ClassVar, Optional as _Optional, Union as _Union

DESCRIPTOR: _descriptor.FileDescriptor

class Pending(_message.Message):
    __slots__ = ("job_id", "retry_after_seconds")
    JOB_ID_FIELD_NUMBER: _ClassVar[int]
    RETRY_AFTER_SECONDS_FIELD_NUMBER: _ClassVar[int]
    job_id: int
    retry_after_seconds: int
    def __init__(self, job_id: _Optional[int] = ..., retry_after_seconds: _Optional[int] = ...) -> None: ...

class MetadataResponse(_message.Message):
    __slots__ = ("anime_id", "sources", "meta")
    class SourcesEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: SourceMetadata
        def __init__(self, key: _Optional[str] = ..., value: _Optional[_Union[SourceMetadata, _Mapping]] = ...) -> None: ...
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCES_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    sources: _containers.MessageMap[str, SourceMetadata]
    meta: Meta
    def __init__(self, anime_id: _Optional[int] = ..., sources: _Optional[_Mapping[str, SourceMetadata]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class SourceMetadata(_message.Message):
    __slots__ = ("fetched_at", "data")
    FETCHED_AT_FIELD_NUMBER: _ClassVar[int]
    DATA_FIELD_NUMBER: _ClassVar[int]
    fetched_at: str
    data: _struct_pb2.Struct
    def __init__(self, fetched_at: _Optional[str] = ..., data: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ...) -> None: ...

class SectionsResponse(_message.Message):
    __slots__ = ("items", "meta")
    class ItemsEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: SectionResult
        def __init__(self, key: _Optional[str] = ..., value: _Optional[_Union[SectionResult, _Mapping]] = ...) -> None: ...
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.MessageMap[str, SectionResult]
    meta: Meta
    def __init__(self, items: _Optional[_Mapping[str, SectionResult]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class SectionResult(_message.Message):
    __slots__ = ("status", "retry_after", "items", "links", "has_more", "partial", "meta")
    STATUS_FIELD_NUMBER: _ClassVar[int]
    RETRY_AFTER_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    HAS_MORE_FIELD_NUMBER: _ClassVar[int]
    PARTIAL_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    status: int
    retry_after: int
    items: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    links: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    has_more: bool
    partial: bool
    meta: Meta
    def __init__(self, status: _Optional[int] = ..., retry_after: _Optional[int] = ..., items: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., links: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., has_more: _Optional[bool] = ..., partial: _Optional[bool] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class AdminRefreshRequest(_message.Message):
    __slots__ = ("kind", "source", "payload", "priority")
    KIND_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    PAYLOAD_FIELD_NUMBER: _ClassVar[int]
    PRIORITY_FIELD_NUMBER: _ClassVar[int]
    kind: str
    source: str
    payload: _struct_pb2.Struct
    priority: int
    def __init__(self, kind: _Optional[str] = ..., source: _Optional[str] = ..., payload: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., priority: _Optional[int] = ...) -> None: ...

class AdminRefreshResponse(_message.Message):
    __slots__ = ("status", "job", "meta")
    STATUS_FIELD_NUMBER: _ClassVar[int]
    JOB_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    status: str
    job: JobRefOut
    meta: Meta
    def __init__(self, status: _Optional[str] = ..., job: _Optional[_Union[JobRefOut, _Mapping]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class AnimeDetail(_message.Message):
    __slots__ = ("id", "slug", "title_ru", "title_en", "title_jp", "kind", "status", "year", "season", "episodes_aired", "external_ids", "rating", "country", "aired_on", "released_on", "next_episode_at", "backdrop_url", "poster_original_url", "votes_by_source", "scores_by_source", "episodes_total", "score", "poster_url", "genres", "metadata_sources", "source_material", "tags", "descriptions_by_source", "posters_by_source", "dubbing_team", "related_titles", "characters", "staff", "seiyuu", "episode_duration", "description", "studios", "screenshots", "trailers", "score_stats", "franchise", "titles")
    class VotesBySourceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: int
        def __init__(self, key: _Optional[str] = ..., value: _Optional[int] = ...) -> None: ...
    class ScoresBySourceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: float
        def __init__(self, key: _Optional[str] = ..., value: _Optional[float] = ...) -> None: ...
    class DescriptionsBySourceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    class PostersBySourceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    ID_FIELD_NUMBER: _ClassVar[int]
    SLUG_FIELD_NUMBER: _ClassVar[int]
    TITLE_RU_FIELD_NUMBER: _ClassVar[int]
    TITLE_EN_FIELD_NUMBER: _ClassVar[int]
    TITLE_JP_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    YEAR_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    EPISODES_AIRED_FIELD_NUMBER: _ClassVar[int]
    EXTERNAL_IDS_FIELD_NUMBER: _ClassVar[int]
    RATING_FIELD_NUMBER: _ClassVar[int]
    COUNTRY_FIELD_NUMBER: _ClassVar[int]
    AIRED_ON_FIELD_NUMBER: _ClassVar[int]
    RELEASED_ON_FIELD_NUMBER: _ClassVar[int]
    NEXT_EPISODE_AT_FIELD_NUMBER: _ClassVar[int]
    BACKDROP_URL_FIELD_NUMBER: _ClassVar[int]
    POSTER_ORIGINAL_URL_FIELD_NUMBER: _ClassVar[int]
    VOTES_BY_SOURCE_FIELD_NUMBER: _ClassVar[int]
    SCORES_BY_SOURCE_FIELD_NUMBER: _ClassVar[int]
    EPISODES_TOTAL_FIELD_NUMBER: _ClassVar[int]
    SCORE_FIELD_NUMBER: _ClassVar[int]
    POSTER_URL_FIELD_NUMBER: _ClassVar[int]
    GENRES_FIELD_NUMBER: _ClassVar[int]
    METADATA_SOURCES_FIELD_NUMBER: _ClassVar[int]
    SOURCE_MATERIAL_FIELD_NUMBER: _ClassVar[int]
    TAGS_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTIONS_BY_SOURCE_FIELD_NUMBER: _ClassVar[int]
    POSTERS_BY_SOURCE_FIELD_NUMBER: _ClassVar[int]
    DUBBING_TEAM_FIELD_NUMBER: _ClassVar[int]
    RELATED_TITLES_FIELD_NUMBER: _ClassVar[int]
    CHARACTERS_FIELD_NUMBER: _ClassVar[int]
    STAFF_FIELD_NUMBER: _ClassVar[int]
    SEIYUU_FIELD_NUMBER: _ClassVar[int]
    EPISODE_DURATION_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    STUDIOS_FIELD_NUMBER: _ClassVar[int]
    SCREENSHOTS_FIELD_NUMBER: _ClassVar[int]
    TRAILERS_FIELD_NUMBER: _ClassVar[int]
    SCORE_STATS_FIELD_NUMBER: _ClassVar[int]
    FRANCHISE_FIELD_NUMBER: _ClassVar[int]
    TITLES_FIELD_NUMBER: _ClassVar[int]
    id: int
    slug: str
    title_ru: str
    title_en: str
    title_jp: str
    kind: str
    status: str
    year: int
    season: str
    episodes_aired: int
    external_ids: _containers.RepeatedCompositeFieldContainer[ExternalIdOut]
    rating: str
    country: str
    aired_on: str
    released_on: str
    next_episode_at: str
    backdrop_url: str
    poster_original_url: str
    votes_by_source: _containers.ScalarMap[str, int]
    scores_by_source: _containers.ScalarMap[str, float]
    episodes_total: int
    score: float
    poster_url: str
    genres: _containers.RepeatedScalarFieldContainer[str]
    metadata_sources: _containers.RepeatedScalarFieldContainer[str]
    source_material: str
    tags: _containers.RepeatedScalarFieldContainer[str]
    descriptions_by_source: _containers.ScalarMap[str, str]
    posters_by_source: _containers.ScalarMap[str, str]
    dubbing_team: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    related_titles: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    characters: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    staff: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    seiyuu: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    episode_duration: int
    description: str
    studios: _containers.RepeatedScalarFieldContainer[str]
    screenshots: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    trailers: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    score_stats: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    franchise: str
    titles: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, id: _Optional[int] = ..., slug: _Optional[str] = ..., title_ru: _Optional[str] = ..., title_en: _Optional[str] = ..., title_jp: _Optional[str] = ..., kind: _Optional[str] = ..., status: _Optional[str] = ..., year: _Optional[int] = ..., season: _Optional[str] = ..., episodes_aired: _Optional[int] = ..., external_ids: _Optional[_Iterable[_Union[ExternalIdOut, _Mapping]]] = ..., rating: _Optional[str] = ..., country: _Optional[str] = ..., aired_on: _Optional[str] = ..., released_on: _Optional[str] = ..., next_episode_at: _Optional[str] = ..., backdrop_url: _Optional[str] = ..., poster_original_url: _Optional[str] = ..., votes_by_source: _Optional[_Mapping[str, int]] = ..., scores_by_source: _Optional[_Mapping[str, float]] = ..., episodes_total: _Optional[int] = ..., score: _Optional[float] = ..., poster_url: _Optional[str] = ..., genres: _Optional[_Iterable[str]] = ..., metadata_sources: _Optional[_Iterable[str]] = ..., source_material: _Optional[str] = ..., tags: _Optional[_Iterable[str]] = ..., descriptions_by_source: _Optional[_Mapping[str, str]] = ..., posters_by_source: _Optional[_Mapping[str, str]] = ..., dubbing_team: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., related_titles: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., characters: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., staff: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., seiyuu: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., episode_duration: _Optional[int] = ..., description: _Optional[str] = ..., studios: _Optional[_Iterable[str]] = ..., screenshots: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., trailers: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., score_stats: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., franchise: _Optional[str] = ..., titles: _Optional[_Iterable[str]] = ...) -> None: ...

class AnimeEnvelope(_message.Message):
    __slots__ = ("item", "meta")
    ITEM_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    item: AnimeDetail
    meta: Meta
    def __init__(self, item: _Optional[_Union[AnimeDetail, _Mapping]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class AnimeListItem(_message.Message):
    __slots__ = ("id", "slug", "title_ru", "title_en", "title_jp", "kind", "status", "year", "season", "episodes_aired", "external_ids", "rating", "country", "aired_on", "released_on", "next_episode_at", "backdrop_url", "poster_original_url", "votes_by_source", "scores_by_source", "episodes_total", "score", "poster_url", "genres")
    class VotesBySourceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: int
        def __init__(self, key: _Optional[str] = ..., value: _Optional[int] = ...) -> None: ...
    class ScoresBySourceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: float
        def __init__(self, key: _Optional[str] = ..., value: _Optional[float] = ...) -> None: ...
    ID_FIELD_NUMBER: _ClassVar[int]
    SLUG_FIELD_NUMBER: _ClassVar[int]
    TITLE_RU_FIELD_NUMBER: _ClassVar[int]
    TITLE_EN_FIELD_NUMBER: _ClassVar[int]
    TITLE_JP_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    YEAR_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    EPISODES_AIRED_FIELD_NUMBER: _ClassVar[int]
    EXTERNAL_IDS_FIELD_NUMBER: _ClassVar[int]
    RATING_FIELD_NUMBER: _ClassVar[int]
    COUNTRY_FIELD_NUMBER: _ClassVar[int]
    AIRED_ON_FIELD_NUMBER: _ClassVar[int]
    RELEASED_ON_FIELD_NUMBER: _ClassVar[int]
    NEXT_EPISODE_AT_FIELD_NUMBER: _ClassVar[int]
    BACKDROP_URL_FIELD_NUMBER: _ClassVar[int]
    POSTER_ORIGINAL_URL_FIELD_NUMBER: _ClassVar[int]
    VOTES_BY_SOURCE_FIELD_NUMBER: _ClassVar[int]
    SCORES_BY_SOURCE_FIELD_NUMBER: _ClassVar[int]
    EPISODES_TOTAL_FIELD_NUMBER: _ClassVar[int]
    SCORE_FIELD_NUMBER: _ClassVar[int]
    POSTER_URL_FIELD_NUMBER: _ClassVar[int]
    GENRES_FIELD_NUMBER: _ClassVar[int]
    id: int
    slug: str
    title_ru: str
    title_en: str
    title_jp: str
    kind: str
    status: str
    year: int
    season: str
    episodes_aired: int
    external_ids: _containers.RepeatedCompositeFieldContainer[ExternalIdOut]
    rating: str
    country: str
    aired_on: str
    released_on: str
    next_episode_at: str
    backdrop_url: str
    poster_original_url: str
    votes_by_source: _containers.ScalarMap[str, int]
    scores_by_source: _containers.ScalarMap[str, float]
    episodes_total: int
    score: float
    poster_url: str
    genres: _containers.RepeatedScalarFieldContainer[str]
    def __init__(self, id: _Optional[int] = ..., slug: _Optional[str] = ..., title_ru: _Optional[str] = ..., title_en: _Optional[str] = ..., title_jp: _Optional[str] = ..., kind: _Optional[str] = ..., status: _Optional[str] = ..., year: _Optional[int] = ..., season: _Optional[str] = ..., episodes_aired: _Optional[int] = ..., external_ids: _Optional[_Iterable[_Union[ExternalIdOut, _Mapping]]] = ..., rating: _Optional[str] = ..., country: _Optional[str] = ..., aired_on: _Optional[str] = ..., released_on: _Optional[str] = ..., next_episode_at: _Optional[str] = ..., backdrop_url: _Optional[str] = ..., poster_original_url: _Optional[str] = ..., votes_by_source: _Optional[_Mapping[str, int]] = ..., scores_by_source: _Optional[_Mapping[str, float]] = ..., episodes_total: _Optional[int] = ..., score: _Optional[float] = ..., poster_url: _Optional[str] = ..., genres: _Optional[_Iterable[str]] = ...) -> None: ...

class AnimePreview(_message.Message):
    __slots__ = ("id", "slug", "title_ru", "title_en", "title_jp", "kind", "status", "year", "season", "episodes_aired", "external_ids", "rating", "country", "aired_on", "released_on", "next_episode_at", "backdrop_url", "poster_original_url", "votes_by_source", "scores_by_source", "episodes_total", "score", "poster_url", "genres", "short_description")
    class VotesBySourceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: int
        def __init__(self, key: _Optional[str] = ..., value: _Optional[int] = ...) -> None: ...
    class ScoresBySourceEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: float
        def __init__(self, key: _Optional[str] = ..., value: _Optional[float] = ...) -> None: ...
    ID_FIELD_NUMBER: _ClassVar[int]
    SLUG_FIELD_NUMBER: _ClassVar[int]
    TITLE_RU_FIELD_NUMBER: _ClassVar[int]
    TITLE_EN_FIELD_NUMBER: _ClassVar[int]
    TITLE_JP_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    YEAR_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    EPISODES_AIRED_FIELD_NUMBER: _ClassVar[int]
    EXTERNAL_IDS_FIELD_NUMBER: _ClassVar[int]
    RATING_FIELD_NUMBER: _ClassVar[int]
    COUNTRY_FIELD_NUMBER: _ClassVar[int]
    AIRED_ON_FIELD_NUMBER: _ClassVar[int]
    RELEASED_ON_FIELD_NUMBER: _ClassVar[int]
    NEXT_EPISODE_AT_FIELD_NUMBER: _ClassVar[int]
    BACKDROP_URL_FIELD_NUMBER: _ClassVar[int]
    POSTER_ORIGINAL_URL_FIELD_NUMBER: _ClassVar[int]
    VOTES_BY_SOURCE_FIELD_NUMBER: _ClassVar[int]
    SCORES_BY_SOURCE_FIELD_NUMBER: _ClassVar[int]
    EPISODES_TOTAL_FIELD_NUMBER: _ClassVar[int]
    SCORE_FIELD_NUMBER: _ClassVar[int]
    POSTER_URL_FIELD_NUMBER: _ClassVar[int]
    GENRES_FIELD_NUMBER: _ClassVar[int]
    SHORT_DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    id: int
    slug: str
    title_ru: str
    title_en: str
    title_jp: str
    kind: str
    status: str
    year: int
    season: str
    episodes_aired: int
    external_ids: _containers.RepeatedCompositeFieldContainer[ExternalIdOut]
    rating: str
    country: str
    aired_on: str
    released_on: str
    next_episode_at: str
    backdrop_url: str
    poster_original_url: str
    votes_by_source: _containers.ScalarMap[str, int]
    scores_by_source: _containers.ScalarMap[str, float]
    episodes_total: int
    score: float
    poster_url: str
    genres: _containers.RepeatedScalarFieldContainer[str]
    short_description: str
    def __init__(self, id: _Optional[int] = ..., slug: _Optional[str] = ..., title_ru: _Optional[str] = ..., title_en: _Optional[str] = ..., title_jp: _Optional[str] = ..., kind: _Optional[str] = ..., status: _Optional[str] = ..., year: _Optional[int] = ..., season: _Optional[str] = ..., episodes_aired: _Optional[int] = ..., external_ids: _Optional[_Iterable[_Union[ExternalIdOut, _Mapping]]] = ..., rating: _Optional[str] = ..., country: _Optional[str] = ..., aired_on: _Optional[str] = ..., released_on: _Optional[str] = ..., next_episode_at: _Optional[str] = ..., backdrop_url: _Optional[str] = ..., poster_original_url: _Optional[str] = ..., votes_by_source: _Optional[_Mapping[str, int]] = ..., scores_by_source: _Optional[_Mapping[str, float]] = ..., episodes_total: _Optional[int] = ..., score: _Optional[float] = ..., poster_url: _Optional[str] = ..., genres: _Optional[_Iterable[str]] = ..., short_description: _Optional[str] = ...) -> None: ...

class BatchRequest(_message.Message):
    __slots__ = ("ids",)
    IDS_FIELD_NUMBER: _ClassVar[int]
    ids: _containers.RepeatedScalarFieldContainer[int]
    def __init__(self, ids: _Optional[_Iterable[int]] = ...) -> None: ...

class BatchResponse(_message.Message):
    __slots__ = ("items", "missing_ids", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    MISSING_IDS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[AnimeDetail]
    missing_ids: _containers.RepeatedScalarFieldContainer[int]
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[AnimeDetail, _Mapping]]] = ..., missing_ids: _Optional[_Iterable[int]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class CatalogFiltersResponse(_message.Message):
    __slots__ = ("genre_tree", "genres", "studios", "kinds", "statuses", "seasons", "year_min", "year_max", "meta")
    GENRE_TREE_FIELD_NUMBER: _ClassVar[int]
    GENRES_FIELD_NUMBER: _ClassVar[int]
    STUDIOS_FIELD_NUMBER: _ClassVar[int]
    KINDS_FIELD_NUMBER: _ClassVar[int]
    STATUSES_FIELD_NUMBER: _ClassVar[int]
    SEASONS_FIELD_NUMBER: _ClassVar[int]
    YEAR_MIN_FIELD_NUMBER: _ClassVar[int]
    YEAR_MAX_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    genre_tree: _struct_pb2.Struct
    genres: _containers.RepeatedScalarFieldContainer[str]
    studios: _containers.RepeatedScalarFieldContainer[str]
    kinds: _containers.RepeatedScalarFieldContainer[str]
    statuses: _containers.RepeatedScalarFieldContainer[str]
    seasons: _containers.RepeatedScalarFieldContainer[str]
    year_min: int
    year_max: int
    meta: Meta
    def __init__(self, genre_tree: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., genres: _Optional[_Iterable[str]] = ..., studios: _Optional[_Iterable[str]] = ..., kinds: _Optional[_Iterable[str]] = ..., statuses: _Optional[_Iterable[str]] = ..., seasons: _Optional[_Iterable[str]] = ..., year_min: _Optional[int] = ..., year_max: _Optional[int] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class CatalogResponse(_message.Message):
    __slots__ = ("items", "total", "page", "limit", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    TOTAL_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[AnimePreview]
    total: int
    page: int
    limit: int
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[AnimePreview, _Mapping]]] = ..., total: _Optional[int] = ..., page: _Optional[int] = ..., limit: _Optional[int] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class Directory(_message.Message):
    __slots__ = ("items", "total", "limit", "offset", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    TOTAL_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    OFFSET_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[Studio]
    total: int
    limit: int
    offset: int
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[Studio, _Mapping]]] = ..., total: _Optional[int] = ..., limit: _Optional[int] = ..., offset: _Optional[int] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class EpisodeEvent(_message.Message):
    __slots__ = ("event", "episode")
    EVENT_FIELD_NUMBER: _ClassVar[int]
    EPISODE_FIELD_NUMBER: _ClassVar[int]
    event: str
    episode: int
    def __init__(self, event: _Optional[str] = ..., episode: _Optional[int] = ...) -> None: ...

class EpisodeListResponse(_message.Message):
    __slots__ = ("items", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[EpisodeOut]
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[EpisodeOut, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class EpisodeOut(_message.Message):
    __slots__ = ("id", "season", "number", "title", "air_date", "is_released", "duration", "preview_url", "description", "opening", "ending", "recap", "available_qualities", "available_translations", "is_blocked_by_geo", "is_blocked_by_copyrights")
    ID_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    NUMBER_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    AIR_DATE_FIELD_NUMBER: _ClassVar[int]
    IS_RELEASED_FIELD_NUMBER: _ClassVar[int]
    DURATION_FIELD_NUMBER: _ClassVar[int]
    PREVIEW_URL_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    OPENING_FIELD_NUMBER: _ClassVar[int]
    ENDING_FIELD_NUMBER: _ClassVar[int]
    RECAP_FIELD_NUMBER: _ClassVar[int]
    AVAILABLE_QUALITIES_FIELD_NUMBER: _ClassVar[int]
    AVAILABLE_TRANSLATIONS_FIELD_NUMBER: _ClassVar[int]
    IS_BLOCKED_BY_GEO_FIELD_NUMBER: _ClassVar[int]
    IS_BLOCKED_BY_COPYRIGHTS_FIELD_NUMBER: _ClassVar[int]
    id: int
    season: int
    number: int
    title: str
    air_date: str
    is_released: bool
    duration: int
    preview_url: str
    description: str
    opening: _struct_pb2.Struct
    ending: _struct_pb2.Struct
    recap: _struct_pb2.Struct
    available_qualities: _containers.RepeatedScalarFieldContainer[int]
    available_translations: _containers.RepeatedCompositeFieldContainer[TranslationOut]
    is_blocked_by_geo: bool
    is_blocked_by_copyrights: bool
    def __init__(self, id: _Optional[int] = ..., season: _Optional[int] = ..., number: _Optional[int] = ..., title: _Optional[str] = ..., air_date: _Optional[str] = ..., is_released: _Optional[bool] = ..., duration: _Optional[int] = ..., preview_url: _Optional[str] = ..., description: _Optional[str] = ..., opening: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., ending: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., recap: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., available_qualities: _Optional[_Iterable[int]] = ..., available_translations: _Optional[_Iterable[_Union[TranslationOut, _Mapping]]] = ..., is_blocked_by_geo: _Optional[bool] = ..., is_blocked_by_copyrights: _Optional[bool] = ...) -> None: ...

class EpisodePlayer(_message.Message):
    __slots__ = ("provider", "translations")
    PROVIDER_FIELD_NUMBER: _ClassVar[int]
    TRANSLATIONS_FIELD_NUMBER: _ClassVar[int]
    provider: str
    translations: _containers.RepeatedCompositeFieldContainer[PlayerTranslation]
    def __init__(self, provider: _Optional[str] = ..., translations: _Optional[_Iterable[_Union[PlayerTranslation, _Mapping]]] = ...) -> None: ...

class ExternalIdOut(_message.Message):
    __slots__ = ("source", "external_id", "id_type", "url")
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    EXTERNAL_ID_FIELD_NUMBER: _ClassVar[int]
    ID_TYPE_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    source: str
    external_id: str
    id_type: str
    url: str
    def __init__(self, source: _Optional[str] = ..., external_id: _Optional[str] = ..., id_type: _Optional[str] = ..., url: _Optional[str] = ...) -> None: ...

class JobEnvelope(_message.Message):
    __slots__ = ("item", "meta")
    ITEM_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    item: JobOut
    meta: Meta
    def __init__(self, item: _Optional[_Union[JobOut, _Mapping]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class JobOut(_message.Message):
    __slots__ = ("id", "job_key", "source", "kind", "payload", "priority", "state", "attempts", "max_attempts", "not_before", "locked_by", "locked_at", "last_error", "created_at", "updated_at")
    ID_FIELD_NUMBER: _ClassVar[int]
    JOB_KEY_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    PAYLOAD_FIELD_NUMBER: _ClassVar[int]
    PRIORITY_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    ATTEMPTS_FIELD_NUMBER: _ClassVar[int]
    MAX_ATTEMPTS_FIELD_NUMBER: _ClassVar[int]
    NOT_BEFORE_FIELD_NUMBER: _ClassVar[int]
    LOCKED_BY_FIELD_NUMBER: _ClassVar[int]
    LOCKED_AT_FIELD_NUMBER: _ClassVar[int]
    LAST_ERROR_FIELD_NUMBER: _ClassVar[int]
    CREATED_AT_FIELD_NUMBER: _ClassVar[int]
    UPDATED_AT_FIELD_NUMBER: _ClassVar[int]
    id: int
    job_key: str
    source: str
    kind: str
    payload: _struct_pb2.Struct
    priority: int
    state: str
    attempts: int
    max_attempts: int
    not_before: str
    locked_by: str
    locked_at: str
    last_error: str
    created_at: str
    updated_at: str
    def __init__(self, id: _Optional[int] = ..., job_key: _Optional[str] = ..., source: _Optional[str] = ..., kind: _Optional[str] = ..., payload: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., priority: _Optional[int] = ..., state: _Optional[str] = ..., attempts: _Optional[int] = ..., max_attempts: _Optional[int] = ..., not_before: _Optional[str] = ..., locked_by: _Optional[str] = ..., locked_at: _Optional[str] = ..., last_error: _Optional[str] = ..., created_at: _Optional[str] = ..., updated_at: _Optional[str] = ...) -> None: ...

class JobRefOut(_message.Message):
    __slots__ = ("id", "state", "attempts")
    ID_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    ATTEMPTS_FIELD_NUMBER: _ClassVar[int]
    id: int
    state: str
    attempts: int
    def __init__(self, id: _Optional[int] = ..., state: _Optional[str] = ..., attempts: _Optional[int] = ...) -> None: ...

class Meta(_message.Message):
    __slots__ = ("fetched_at", "fresh_until", "stale_until", "stale", "freshness", "sources", "job_id", "refresh_queued")
    FETCHED_AT_FIELD_NUMBER: _ClassVar[int]
    FRESH_UNTIL_FIELD_NUMBER: _ClassVar[int]
    STALE_UNTIL_FIELD_NUMBER: _ClassVar[int]
    STALE_FIELD_NUMBER: _ClassVar[int]
    FRESHNESS_FIELD_NUMBER: _ClassVar[int]
    SOURCES_FIELD_NUMBER: _ClassVar[int]
    JOB_ID_FIELD_NUMBER: _ClassVar[int]
    REFRESH_QUEUED_FIELD_NUMBER: _ClassVar[int]
    fetched_at: str
    fresh_until: str
    stale_until: str
    stale: bool
    freshness: str
    sources: _containers.RepeatedScalarFieldContainer[str]
    job_id: int
    refresh_queued: bool
    def __init__(self, fetched_at: _Optional[str] = ..., fresh_until: _Optional[str] = ..., stale_until: _Optional[str] = ..., stale: _Optional[bool] = ..., freshness: _Optional[str] = ..., sources: _Optional[_Iterable[str]] = ..., job_id: _Optional[int] = ..., refresh_queued: _Optional[bool] = ...) -> None: ...

class Option(_message.Message):
    __slots__ = ("translation", "name", "source", "headers", "stream_id", "url", "expires_at")
    class HeadersEntry(_message.Message):
        __slots__ = ("key", "value")
        KEY_FIELD_NUMBER: _ClassVar[int]
        VALUE_FIELD_NUMBER: _ClassVar[int]
        key: str
        value: str
        def __init__(self, key: _Optional[str] = ..., value: _Optional[str] = ...) -> None: ...
    TRANSLATION_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    HEADERS_FIELD_NUMBER: _ClassVar[int]
    STREAM_ID_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    translation: int
    name: str
    source: str
    headers: _containers.ScalarMap[str, str]
    stream_id: int
    url: str
    expires_at: str
    def __init__(self, translation: _Optional[int] = ..., name: _Optional[str] = ..., source: _Optional[str] = ..., headers: _Optional[_Mapping[str, str]] = ..., stream_id: _Optional[int] = ..., url: _Optional[str] = ..., expires_at: _Optional[str] = ...) -> None: ...

class Player(_message.Message):
    __slots__ = ("selection", "available_episodes", "items", "meta")
    SELECTION_FIELD_NUMBER: _ClassVar[int]
    AVAILABLE_EPISODES_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    selection: Selection
    available_episodes: _struct_pb2.Struct
    items: _containers.RepeatedCompositeFieldContainer[Option]
    meta: Meta
    def __init__(self, selection: _Optional[_Union[Selection, _Mapping]] = ..., available_episodes: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., items: _Optional[_Iterable[_Union[Option, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class PlayerTranslation(_message.Message):
    __slots__ = ("source", "type", "modes", "qualities", "embed_only", "id", "name")
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    MODES_FIELD_NUMBER: _ClassVar[int]
    QUALITIES_FIELD_NUMBER: _ClassVar[int]
    EMBED_ONLY_FIELD_NUMBER: _ClassVar[int]
    ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    source: str
    type: str
    modes: _containers.RepeatedScalarFieldContainer[str]
    qualities: _containers.RepeatedScalarFieldContainer[int]
    embed_only: bool
    id: int
    name: str
    def __init__(self, source: _Optional[str] = ..., type: _Optional[str] = ..., modes: _Optional[_Iterable[str]] = ..., qualities: _Optional[_Iterable[int]] = ..., embed_only: _Optional[bool] = ..., id: _Optional[int] = ..., name: _Optional[str] = ...) -> None: ...

class PlayersResponse(_message.Message):
    __slots__ = ("items", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[EpisodePlayer]
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[EpisodePlayer, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class RandomResponse(_message.Message):
    __slots__ = ("items", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[AnimeListItem]
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[AnimeListItem, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class ResolveStreamRequest(_message.Message):
    __slots__ = ("provider", "anime_id", "episode_number", "season", "translation_id", "source", "quality")
    PROVIDER_FIELD_NUMBER: _ClassVar[int]
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    EPISODE_NUMBER_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    QUALITY_FIELD_NUMBER: _ClassVar[int]
    provider: str
    anime_id: int
    episode_number: int
    season: int
    translation_id: int
    source: str
    quality: int
    def __init__(self, provider: _Optional[str] = ..., anime_id: _Optional[int] = ..., episode_number: _Optional[int] = ..., season: _Optional[int] = ..., translation_id: _Optional[int] = ..., source: _Optional[str] = ..., quality: _Optional[int] = ...) -> None: ...

class ResolveStreamResponse(_message.Message):
    __slots__ = ("status", "job_id", "meta")
    STATUS_FIELD_NUMBER: _ClassVar[int]
    JOB_ID_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    status: str
    job_id: int
    meta: Meta
    def __init__(self, status: _Optional[str] = ..., job_id: _Optional[int] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class ScheduleEntryOut(_message.Message):
    __slots__ = ("release_type", "time_precision", "sources", "warnings", "id", "anime_id", "source", "external_id", "title", "air_at", "episode_number", "anime_title", "anime_poster_url", "anime_slug")
    RELEASE_TYPE_FIELD_NUMBER: _ClassVar[int]
    TIME_PRECISION_FIELD_NUMBER: _ClassVar[int]
    SOURCES_FIELD_NUMBER: _ClassVar[int]
    WARNINGS_FIELD_NUMBER: _ClassVar[int]
    ID_FIELD_NUMBER: _ClassVar[int]
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    EXTERNAL_ID_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    AIR_AT_FIELD_NUMBER: _ClassVar[int]
    EPISODE_NUMBER_FIELD_NUMBER: _ClassVar[int]
    ANIME_TITLE_FIELD_NUMBER: _ClassVar[int]
    ANIME_POSTER_URL_FIELD_NUMBER: _ClassVar[int]
    ANIME_SLUG_FIELD_NUMBER: _ClassVar[int]
    release_type: str
    time_precision: str
    sources: _containers.RepeatedScalarFieldContainer[str]
    warnings: _containers.RepeatedScalarFieldContainer[str]
    id: int
    anime_id: int
    source: str
    external_id: str
    title: str
    air_at: str
    episode_number: int
    anime_title: str
    anime_poster_url: str
    anime_slug: str
    def __init__(self, release_type: _Optional[str] = ..., time_precision: _Optional[str] = ..., sources: _Optional[_Iterable[str]] = ..., warnings: _Optional[_Iterable[str]] = ..., id: _Optional[int] = ..., anime_id: _Optional[int] = ..., source: _Optional[str] = ..., external_id: _Optional[str] = ..., title: _Optional[str] = ..., air_at: _Optional[str] = ..., episode_number: _Optional[int] = ..., anime_title: _Optional[str] = ..., anime_poster_url: _Optional[str] = ..., anime_slug: _Optional[str] = ...) -> None: ...

class ScheduleResponse(_message.Message):
    __slots__ = ("items", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[ScheduleEntryOut]
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[ScheduleEntryOut, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class SearchResponse(_message.Message):
    __slots__ = ("items", "total", "limit", "offset", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    TOTAL_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    OFFSET_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[AnimePreview]
    total: int
    limit: int
    offset: int
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[AnimePreview, _Mapping]]] = ..., total: _Optional[int] = ..., limit: _Optional[int] = ..., offset: _Optional[int] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class SeasonEvent(_message.Message):
    __slots__ = ("event", "season")
    EVENT_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    event: str
    season: int
    def __init__(self, event: _Optional[str] = ..., season: _Optional[int] = ...) -> None: ...

class SeasonResponse(_message.Message):
    __slots__ = ("unscheduled", "year", "season", "items", "meta")
    UNSCHEDULED_FIELD_NUMBER: _ClassVar[int]
    YEAR_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    unscheduled: _containers.RepeatedCompositeFieldContainer[AnimeListItem]
    year: int
    season: str
    items: _containers.RepeatedCompositeFieldContainer[AnimeListItem]
    meta: Meta
    def __init__(self, unscheduled: _Optional[_Iterable[_Union[AnimeListItem, _Mapping]]] = ..., year: _Optional[int] = ..., season: _Optional[str] = ..., items: _Optional[_Iterable[_Union[AnimeListItem, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class SectionResponse(_message.Message):
    __slots__ = ("items", "links", "has_more", "partial", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    LINKS_FIELD_NUMBER: _ClassVar[int]
    HAS_MORE_FIELD_NUMBER: _ClassVar[int]
    PARTIAL_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    links: _containers.RepeatedCompositeFieldContainer[_struct_pb2.Struct]
    has_more: bool
    partial: bool
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., links: _Optional[_Iterable[_Union[_struct_pb2.Struct, _Mapping]]] = ..., has_more: _Optional[bool] = ..., partial: _Optional[bool] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class Selection(_message.Message):
    __slots__ = ("season", "episode", "translation")
    SEASON_FIELD_NUMBER: _ClassVar[int]
    EPISODE_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_FIELD_NUMBER: _ClassVar[int]
    season: int
    episode: int
    translation: int
    def __init__(self, season: _Optional[int] = ..., episode: _Optional[int] = ..., translation: _Optional[int] = ...) -> None: ...

class SourceOut(_message.Message):
    __slots__ = ("source", "enabled", "rate_limit_rps", "burst", "concurrency", "circuit_open", "circuit_open_until", "last_success_at", "last_error", "token_configured", "token_checked_at", "queued", "running", "queue_age_seconds")
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    ENABLED_FIELD_NUMBER: _ClassVar[int]
    RATE_LIMIT_RPS_FIELD_NUMBER: _ClassVar[int]
    BURST_FIELD_NUMBER: _ClassVar[int]
    CONCURRENCY_FIELD_NUMBER: _ClassVar[int]
    CIRCUIT_OPEN_FIELD_NUMBER: _ClassVar[int]
    CIRCUIT_OPEN_UNTIL_FIELD_NUMBER: _ClassVar[int]
    LAST_SUCCESS_AT_FIELD_NUMBER: _ClassVar[int]
    LAST_ERROR_FIELD_NUMBER: _ClassVar[int]
    TOKEN_CONFIGURED_FIELD_NUMBER: _ClassVar[int]
    TOKEN_CHECKED_AT_FIELD_NUMBER: _ClassVar[int]
    QUEUED_FIELD_NUMBER: _ClassVar[int]
    RUNNING_FIELD_NUMBER: _ClassVar[int]
    QUEUE_AGE_SECONDS_FIELD_NUMBER: _ClassVar[int]
    source: str
    enabled: bool
    rate_limit_rps: float
    burst: int
    concurrency: int
    circuit_open: bool
    circuit_open_until: str
    last_success_at: str
    last_error: str
    token_configured: bool
    token_checked_at: str
    queued: int
    running: int
    queue_age_seconds: float
    def __init__(self, source: _Optional[str] = ..., enabled: _Optional[bool] = ..., rate_limit_rps: _Optional[float] = ..., burst: _Optional[int] = ..., concurrency: _Optional[int] = ..., circuit_open: _Optional[bool] = ..., circuit_open_until: _Optional[str] = ..., last_success_at: _Optional[str] = ..., last_error: _Optional[str] = ..., token_configured: _Optional[bool] = ..., token_checked_at: _Optional[str] = ..., queued: _Optional[int] = ..., running: _Optional[int] = ..., queue_age_seconds: _Optional[float] = ...) -> None: ...

class SourcesResponse(_message.Message):
    __slots__ = ("items", "redis_available", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    REDIS_AVAILABLE_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[SourceOut]
    redis_available: bool
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[SourceOut, _Mapping]]] = ..., redis_available: _Optional[bool] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class StreamOut(_message.Message):
    __slots__ = ("provider", "id", "source", "kind", "quality", "url", "headers", "timecodes", "translation", "resolved_at", "expires_at")
    PROVIDER_FIELD_NUMBER: _ClassVar[int]
    ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    QUALITY_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    HEADERS_FIELD_NUMBER: _ClassVar[int]
    TIMECODES_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_FIELD_NUMBER: _ClassVar[int]
    RESOLVED_AT_FIELD_NUMBER: _ClassVar[int]
    EXPIRES_AT_FIELD_NUMBER: _ClassVar[int]
    provider: str
    id: int
    source: str
    kind: str
    quality: int
    url: str
    headers: _struct_pb2.Struct
    timecodes: _struct_pb2.Struct
    translation: StreamTranslation
    resolved_at: str
    expires_at: str
    def __init__(self, provider: _Optional[str] = ..., id: _Optional[int] = ..., source: _Optional[str] = ..., kind: _Optional[str] = ..., quality: _Optional[int] = ..., url: _Optional[str] = ..., headers: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., timecodes: _Optional[_Union[_struct_pb2.Struct, _Mapping]] = ..., translation: _Optional[_Union[StreamTranslation, _Mapping]] = ..., resolved_at: _Optional[str] = ..., expires_at: _Optional[str] = ...) -> None: ...

class StreamTranslation(_message.Message):
    __slots__ = ("id", "source", "translation_id", "name", "type", "player")
    ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    PLAYER_FIELD_NUMBER: _ClassVar[int]
    id: int
    source: str
    translation_id: str
    name: str
    type: str
    player: str
    def __init__(self, id: _Optional[int] = ..., source: _Optional[str] = ..., translation_id: _Optional[str] = ..., name: _Optional[str] = ..., type: _Optional[str] = ..., player: _Optional[str] = ...) -> None: ...

class StreamsResponse(_message.Message):
    __slots__ = ("embed_only", "items", "meta")
    EMBED_ONLY_FIELD_NUMBER: _ClassVar[int]
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    embed_only: bool
    items: _containers.RepeatedCompositeFieldContainer[StreamOut]
    meta: Meta
    def __init__(self, embed_only: _Optional[bool] = ..., items: _Optional[_Iterable[_Union[StreamOut, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class Studio(_message.Message):
    __slots__ = ("source", "sources", "name", "type", "anime_count")
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    SOURCES_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    ANIME_COUNT_FIELD_NUMBER: _ClassVar[int]
    source: str
    sources: _containers.RepeatedScalarFieldContainer[str]
    name: str
    type: str
    anime_count: int
    def __init__(self, source: _Optional[str] = ..., sources: _Optional[_Iterable[str]] = ..., name: _Optional[str] = ..., type: _Optional[str] = ..., anime_count: _Optional[int] = ...) -> None: ...

class StudioDetail(_message.Message):
    __slots__ = ("id", "slug", "name", "logo", "anime_count", "mal_id", "description", "description_language", "established", "website", "meta")
    ID_FIELD_NUMBER: _ClassVar[int]
    SLUG_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    LOGO_FIELD_NUMBER: _ClassVar[int]
    ANIME_COUNT_FIELD_NUMBER: _ClassVar[int]
    MAL_ID_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_FIELD_NUMBER: _ClassVar[int]
    DESCRIPTION_LANGUAGE_FIELD_NUMBER: _ClassVar[int]
    ESTABLISHED_FIELD_NUMBER: _ClassVar[int]
    WEBSITE_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    id: int
    slug: str
    name: str
    logo: str
    anime_count: int
    mal_id: int
    description: str
    description_language: str
    established: str
    website: str
    meta: Meta
    def __init__(self, id: _Optional[int] = ..., slug: _Optional[str] = ..., name: _Optional[str] = ..., logo: _Optional[str] = ..., anime_count: _Optional[int] = ..., mal_id: _Optional[int] = ..., description: _Optional[str] = ..., description_language: _Optional[str] = ..., established: _Optional[str] = ..., website: _Optional[str] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class StudioDirectory(_message.Message):
    __slots__ = ("items", "total", "page", "limit", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    TOTAL_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[StudioItem]
    total: int
    page: int
    limit: int
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[StudioItem, _Mapping]]] = ..., total: _Optional[int] = ..., page: _Optional[int] = ..., limit: _Optional[int] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class StudioItem(_message.Message):
    __slots__ = ("id", "slug", "name", "logo", "anime_count")
    ID_FIELD_NUMBER: _ClassVar[int]
    SLUG_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    LOGO_FIELD_NUMBER: _ClassVar[int]
    ANIME_COUNT_FIELD_NUMBER: _ClassVar[int]
    id: int
    slug: str
    name: str
    logo: str
    anime_count: int
    def __init__(self, id: _Optional[int] = ..., slug: _Optional[str] = ..., name: _Optional[str] = ..., logo: _Optional[str] = ..., anime_count: _Optional[int] = ...) -> None: ...

class TranslationEvent(_message.Message):
    __slots__ = ("event", "translation")
    EVENT_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_FIELD_NUMBER: _ClassVar[int]
    event: str
    translation: int
    def __init__(self, event: _Optional[str] = ..., translation: _Optional[int] = ...) -> None: ...

class TranslationListResponse(_message.Message):
    __slots__ = ("items", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[TranslationOut]
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[TranslationOut, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class TranslationOut(_message.Message):
    __slots__ = ("id", "source", "translation_id", "name", "type", "player", "series_from", "series_to")
    ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_ID_FIELD_NUMBER: _ClassVar[int]
    NAME_FIELD_NUMBER: _ClassVar[int]
    TYPE_FIELD_NUMBER: _ClassVar[int]
    PLAYER_FIELD_NUMBER: _ClassVar[int]
    SERIES_FROM_FIELD_NUMBER: _ClassVar[int]
    SERIES_TO_FIELD_NUMBER: _ClassVar[int]
    id: int
    source: str
    translation_id: str
    name: str
    type: str
    player: str
    series_from: int
    series_to: int
    def __init__(self, id: _Optional[int] = ..., source: _Optional[str] = ..., translation_id: _Optional[str] = ..., name: _Optional[str] = ..., type: _Optional[str] = ..., player: _Optional[str] = ..., series_from: _Optional[int] = ..., series_to: _Optional[int] = ...) -> None: ...

class UpdateOut(_message.Message):
    __slots__ = ("id", "anime_id", "source", "external_id", "kind", "title", "url", "published_at", "anime_title", "anime_slug")
    ID_FIELD_NUMBER: _ClassVar[int]
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    EXTERNAL_ID_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    TITLE_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    PUBLISHED_AT_FIELD_NUMBER: _ClassVar[int]
    ANIME_TITLE_FIELD_NUMBER: _ClassVar[int]
    ANIME_SLUG_FIELD_NUMBER: _ClassVar[int]
    id: int
    anime_id: int
    source: str
    external_id: str
    kind: str
    title: str
    url: str
    published_at: str
    anime_title: str
    anime_slug: str
    def __init__(self, id: _Optional[int] = ..., anime_id: _Optional[int] = ..., source: _Optional[str] = ..., external_id: _Optional[str] = ..., kind: _Optional[str] = ..., title: _Optional[str] = ..., url: _Optional[str] = ..., published_at: _Optional[str] = ..., anime_title: _Optional[str] = ..., anime_slug: _Optional[str] = ...) -> None: ...

class UpdatesResponse(_message.Message):
    __slots__ = ("items", "meta")
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    META_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[UpdateOut]
    meta: Meta
    def __init__(self, items: _Optional[_Iterable[_Union[UpdateOut, _Mapping]]] = ..., meta: _Optional[_Union[Meta, _Mapping]] = ...) -> None: ...

class SearchAnimeRequest(_message.Message):
    __slots__ = ("q", "limit", "expand", "offset", "kind", "status", "year", "source")
    Q_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    EXPAND_FIELD_NUMBER: _ClassVar[int]
    OFFSET_FIELD_NUMBER: _ClassVar[int]
    KIND_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    YEAR_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    q: str
    limit: int
    expand: bool
    offset: int
    kind: str
    status: str
    year: int
    source: str
    def __init__(self, q: _Optional[str] = ..., limit: _Optional[int] = ..., expand: _Optional[bool] = ..., offset: _Optional[int] = ..., kind: _Optional[str] = ..., status: _Optional[str] = ..., year: _Optional[int] = ..., source: _Optional[str] = ...) -> None: ...

class SearchSearchAnimeReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SearchResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SearchResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class AnimeBatchGetAnimeReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: BatchResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[BatchResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class TranslationListTranslationsRequest(_message.Message):
    __slots__ = ("q", "limit", "offset")
    Q_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    OFFSET_FIELD_NUMBER: _ClassVar[int]
    q: str
    limit: int
    offset: int
    def __init__(self, q: _Optional[str] = ..., limit: _Optional[int] = ..., offset: _Optional[int] = ...) -> None: ...

class TranslationListTranslationsReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: Directory
    pending: Pending
    def __init__(self, data: _Optional[_Union[Directory, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetSectionsRequest(_message.Message):
    __slots__ = ("anime_id",)
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    def __init__(self, anime_id: _Optional[int] = ...) -> None: ...

class AnimeGetSectionsReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionsResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionsResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetRelatedRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetRelatedReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetFranchiseRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetFranchiseReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetWatchOrderRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetWatchOrderReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetCharactersRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetCharactersReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetStaffRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetStaffReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetScreenshotsRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetScreenshotsReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetTrailersRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetTrailersReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetStatisticsRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetStatisticsReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetSimilarRequest(_message.Message):
    __slots__ = ("anime_id", "page")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    page: int
    def __init__(self, anime_id: _Optional[int] = ..., page: _Optional[int] = ...) -> None: ...

class AnimeGetSimilarReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SectionResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SectionResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetAnimeByExternalIdRequest(_message.Message):
    __slots__ = ("source", "external_id")
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    EXTERNAL_ID_FIELD_NUMBER: _ClassVar[int]
    source: str
    external_id: str
    def __init__(self, source: _Optional[str] = ..., external_id: _Optional[str] = ...) -> None: ...

class AnimeGetAnimeByExternalIdReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: AnimeEnvelope
    pending: Pending
    def __init__(self, data: _Optional[_Union[AnimeEnvelope, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetMetadataRequest(_message.Message):
    __slots__ = ("anime_ref",)
    ANIME_REF_FIELD_NUMBER: _ClassVar[int]
    anime_ref: str
    def __init__(self, anime_ref: _Optional[str] = ...) -> None: ...

class AnimeGetMetadataReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: MetadataResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[MetadataResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetAnimeRequest(_message.Message):
    __slots__ = ("anime_ref",)
    ANIME_REF_FIELD_NUMBER: _ClassVar[int]
    anime_ref: str
    def __init__(self, anime_ref: _Optional[str] = ...) -> None: ...

class AnimeGetAnimeReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: AnimeEnvelope
    pending: Pending
    def __init__(self, data: _Optional[_Union[AnimeEnvelope, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListEpisodesRequest(_message.Message):
    __slots__ = ("anime_id", "season")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    season: int
    def __init__(self, anime_id: _Optional[int] = ..., season: _Optional[int] = ...) -> None: ...

class AnimeListEpisodesReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: EpisodeListResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[EpisodeListResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class AnimeListTranslationsRequest(_message.Message):
    __slots__ = ("anime_id",)
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    def __init__(self, anime_id: _Optional[int] = ...) -> None: ...

class AnimeListTranslationsReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: TranslationListResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[TranslationListResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetPlayerRequest(_message.Message):
    __slots__ = ("anime_id", "state")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    state: Selection
    def __init__(self, anime_id: _Optional[int] = ..., state: _Optional[_Union[Selection, _Mapping]] = ...) -> None: ...

class AllohaGetPlayerReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: Player
    pending: Pending
    def __init__(self, data: _Optional[_Union[Player, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class SendEventRequest(_message.Message):
    __slots__ = ("anime_id", "state", "season_event", "episode_event", "translation_event")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    STATE_FIELD_NUMBER: _ClassVar[int]
    SEASON_EVENT_FIELD_NUMBER: _ClassVar[int]
    EPISODE_EVENT_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_EVENT_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    state: Selection
    season_event: SeasonEvent
    episode_event: EpisodeEvent
    translation_event: TranslationEvent
    def __init__(self, anime_id: _Optional[int] = ..., state: _Optional[_Union[Selection, _Mapping]] = ..., season_event: _Optional[_Union[SeasonEvent, _Mapping]] = ..., episode_event: _Optional[_Union[EpisodeEvent, _Mapping]] = ..., translation_event: _Optional[_Union[TranslationEvent, _Mapping]] = ...) -> None: ...

class AllohaSendEventReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: Player
    pending: Pending
    def __init__(self, data: _Optional[_Union[Player, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListSubtitlesRequest(_message.Message):
    __slots__ = ("anime_id", "number")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    NUMBER_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    number: int
    def __init__(self, anime_id: _Optional[int] = ..., number: _Optional[int] = ...) -> None: ...

class SubtitleTrack(_message.Message):
    __slots__ = ("source", "translation_id", "author", "language", "format", "url", "duration_seconds")
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_ID_FIELD_NUMBER: _ClassVar[int]
    AUTHOR_FIELD_NUMBER: _ClassVar[int]
    LANGUAGE_FIELD_NUMBER: _ClassVar[int]
    FORMAT_FIELD_NUMBER: _ClassVar[int]
    URL_FIELD_NUMBER: _ClassVar[int]
    DURATION_SECONDS_FIELD_NUMBER: _ClassVar[int]
    source: str
    translation_id: int
    author: str
    language: str
    format: str
    url: str
    duration_seconds: float
    def __init__(self, source: _Optional[str] = ..., translation_id: _Optional[int] = ..., author: _Optional[str] = ..., language: _Optional[str] = ..., format: _Optional[str] = ..., url: _Optional[str] = ..., duration_seconds: _Optional[float] = ...) -> None: ...

class SubtitlesResponse(_message.Message):
    __slots__ = ("items",)
    ITEMS_FIELD_NUMBER: _ClassVar[int]
    items: _containers.RepeatedCompositeFieldContainer[SubtitleTrack]
    def __init__(self, items: _Optional[_Iterable[_Union[SubtitleTrack, _Mapping]]] = ...) -> None: ...

class PlaybackListSubtitlesReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SubtitlesResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SubtitlesResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListPlayersRequest(_message.Message):
    __slots__ = ("anime_id", "number", "season")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    NUMBER_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    number: int
    season: int
    def __init__(self, anime_id: _Optional[int] = ..., number: _Optional[int] = ..., season: _Optional[int] = ...) -> None: ...

class PlaybackListPlayersReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: PlayersResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[PlayersResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListStreamsRequest(_message.Message):
    __slots__ = ("anime_id", "number", "season", "translation_id", "source", "provider", "quality", "format")
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    NUMBER_FIELD_NUMBER: _ClassVar[int]
    SEASON_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_ID_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    PROVIDER_FIELD_NUMBER: _ClassVar[int]
    QUALITY_FIELD_NUMBER: _ClassVar[int]
    FORMAT_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    number: int
    season: int
    translation_id: int
    source: str
    provider: str
    quality: int
    format: str
    def __init__(self, anime_id: _Optional[int] = ..., number: _Optional[int] = ..., season: _Optional[int] = ..., translation_id: _Optional[int] = ..., source: _Optional[str] = ..., provider: _Optional[str] = ..., quality: _Optional[int] = ..., format: _Optional[str] = ...) -> None: ...

class PlaybackListStreamsReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: StreamsResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[StreamsResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class PlaybackResolveStreamReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: ResolveStreamResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[ResolveStreamResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetScheduleRequest(_message.Message):
    __slots__ = ("to", "source", "release_type")
    FROM_FIELD_NUMBER: _ClassVar[int]
    TO_FIELD_NUMBER: _ClassVar[int]
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    RELEASE_TYPE_FIELD_NUMBER: _ClassVar[int]
    to: str
    source: str
    release_type: str
    def __init__(self, to: _Optional[str] = ..., source: _Optional[str] = ..., release_type: _Optional[str] = ..., **kwargs) -> None: ...

class ScheduleGetScheduleReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: ScheduleResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[ScheduleResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListUpdatesRequest(_message.Message):
    __slots__ = ("source", "limit")
    SOURCE_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    source: str
    limit: int
    def __init__(self, source: _Optional[str] = ..., limit: _Optional[int] = ...) -> None: ...

class ScheduleListUpdatesReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: UpdatesResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[UpdatesResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetCurrentSeasonRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class ScheduleGetCurrentSeasonReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SeasonResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SeasonResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListAnimeRequest(_message.Message):
    __slots__ = ("genres", "types", "seasons", "year_from", "year_to", "status", "country", "rating", "score_min", "score_max", "episodes_min", "episodes_max", "studio", "translation", "has_video", "exclude_genres", "sort", "page", "limit")
    GENRES_FIELD_NUMBER: _ClassVar[int]
    TYPES_FIELD_NUMBER: _ClassVar[int]
    SEASONS_FIELD_NUMBER: _ClassVar[int]
    YEAR_FROM_FIELD_NUMBER: _ClassVar[int]
    YEAR_TO_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    COUNTRY_FIELD_NUMBER: _ClassVar[int]
    RATING_FIELD_NUMBER: _ClassVar[int]
    SCORE_MIN_FIELD_NUMBER: _ClassVar[int]
    SCORE_MAX_FIELD_NUMBER: _ClassVar[int]
    EPISODES_MIN_FIELD_NUMBER: _ClassVar[int]
    EPISODES_MAX_FIELD_NUMBER: _ClassVar[int]
    STUDIO_FIELD_NUMBER: _ClassVar[int]
    TRANSLATION_FIELD_NUMBER: _ClassVar[int]
    HAS_VIDEO_FIELD_NUMBER: _ClassVar[int]
    EXCLUDE_GENRES_FIELD_NUMBER: _ClassVar[int]
    SORT_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    genres: str
    types: str
    seasons: str
    year_from: int
    year_to: int
    status: str
    country: str
    rating: str
    score_min: float
    score_max: float
    episodes_min: int
    episodes_max: int
    studio: str
    translation: str
    has_video: bool
    exclude_genres: str
    sort: str
    page: int
    limit: int
    def __init__(self, genres: _Optional[str] = ..., types: _Optional[str] = ..., seasons: _Optional[str] = ..., year_from: _Optional[int] = ..., year_to: _Optional[int] = ..., status: _Optional[str] = ..., country: _Optional[str] = ..., rating: _Optional[str] = ..., score_min: _Optional[float] = ..., score_max: _Optional[float] = ..., episodes_min: _Optional[int] = ..., episodes_max: _Optional[int] = ..., studio: _Optional[str] = ..., translation: _Optional[str] = ..., has_video: _Optional[bool] = ..., exclude_genres: _Optional[str] = ..., sort: _Optional[str] = ..., page: _Optional[int] = ..., limit: _Optional[int] = ...) -> None: ...

class CatalogListAnimeReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: CatalogResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[CatalogResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetFiltersRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class CatalogGetFiltersReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: CatalogFiltersResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[CatalogFiltersResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetRandomAnimeRequest(_message.Message):
    __slots__ = ("limit",)
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    limit: int
    def __init__(self, limit: _Optional[int] = ...) -> None: ...

class CatalogGetRandomAnimeReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: RandomResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[RandomResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListStudiosRequest(_message.Message):
    __slots__ = ("q", "page", "limit")
    Q_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    q: str
    page: int
    limit: int
    def __init__(self, q: _Optional[str] = ..., page: _Optional[int] = ..., limit: _Optional[int] = ...) -> None: ...

class StudioListStudiosReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: StudioDirectory
    pending: Pending
    def __init__(self, data: _Optional[_Union[StudioDirectory, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetStudioRequest(_message.Message):
    __slots__ = ("slug",)
    SLUG_FIELD_NUMBER: _ClassVar[int]
    slug: str
    def __init__(self, slug: _Optional[str] = ...) -> None: ...

class StudioGetStudioReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: StudioDetail
    pending: Pending
    def __init__(self, data: _Optional[_Union[StudioDetail, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListStudioAnimeRequest(_message.Message):
    __slots__ = ("slug", "exclusive", "genres", "types", "status", "year_from", "year_to", "sort", "page", "limit")
    SLUG_FIELD_NUMBER: _ClassVar[int]
    EXCLUSIVE_FIELD_NUMBER: _ClassVar[int]
    GENRES_FIELD_NUMBER: _ClassVar[int]
    TYPES_FIELD_NUMBER: _ClassVar[int]
    STATUS_FIELD_NUMBER: _ClassVar[int]
    YEAR_FROM_FIELD_NUMBER: _ClassVar[int]
    YEAR_TO_FIELD_NUMBER: _ClassVar[int]
    SORT_FIELD_NUMBER: _ClassVar[int]
    PAGE_FIELD_NUMBER: _ClassVar[int]
    LIMIT_FIELD_NUMBER: _ClassVar[int]
    slug: str
    exclusive: bool
    genres: str
    types: str
    status: str
    year_from: int
    year_to: int
    sort: str
    page: int
    limit: int
    def __init__(self, slug: _Optional[str] = ..., exclusive: _Optional[bool] = ..., genres: _Optional[str] = ..., types: _Optional[str] = ..., status: _Optional[str] = ..., year_from: _Optional[int] = ..., year_to: _Optional[int] = ..., sort: _Optional[str] = ..., page: _Optional[int] = ..., limit: _Optional[int] = ...) -> None: ...

class StudioListStudioAnimeReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: CatalogResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[CatalogResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class GetJobRequest(_message.Message):
    __slots__ = ("job_id",)
    JOB_ID_FIELD_NUMBER: _ClassVar[int]
    job_id: int
    def __init__(self, job_id: _Optional[int] = ...) -> None: ...

class JobGetJobReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: JobEnvelope
    pending: Pending
    def __init__(self, data: _Optional[_Union[JobEnvelope, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class ListSourcesRequest(_message.Message):
    __slots__ = ()
    def __init__(self) -> None: ...

class SourceListSourcesReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: SourcesResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[SourcesResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class AdminRefreshReply(_message.Message):
    __slots__ = ("data", "pending")
    DATA_FIELD_NUMBER: _ClassVar[int]
    PENDING_FIELD_NUMBER: _ClassVar[int]
    data: AdminRefreshResponse
    pending: Pending
    def __init__(self, data: _Optional[_Union[AdminRefreshResponse, _Mapping]] = ..., pending: _Optional[_Union[Pending, _Mapping]] = ...) -> None: ...

class PosterRequest(_message.Message):
    __slots__ = ("anime_id",)
    ANIME_ID_FIELD_NUMBER: _ClassVar[int]
    anime_id: int
    def __init__(self, anime_id: _Optional[int] = ...) -> None: ...

class PreviewRequest(_message.Message):
    __slots__ = ("episode_id", "playback")
    EPISODE_ID_FIELD_NUMBER: _ClassVar[int]
    PLAYBACK_FIELD_NUMBER: _ClassVar[int]
    episode_id: int
    playback: bool
    def __init__(self, episode_id: _Optional[int] = ..., playback: _Optional[bool] = ...) -> None: ...

class PosterPair(_message.Message):
    __slots__ = ("full", "thumb")
    FULL_FIELD_NUMBER: _ClassVar[int]
    THUMB_FIELD_NUMBER: _ClassVar[int]
    full: str
    thumb: str
    def __init__(self, full: _Optional[str] = ..., thumb: _Optional[str] = ...) -> None: ...

class Accepted(_message.Message):
    __slots__ = ("accepted",)
    ACCEPTED_FIELD_NUMBER: _ClassVar[int]
    accepted: bool
    def __init__(self, accepted: _Optional[bool] = ...) -> None: ...

class SkipTimesRequest(_message.Message):
    __slots__ = ("mal_id", "episode", "length")
    MAL_ID_FIELD_NUMBER: _ClassVar[int]
    EPISODE_FIELD_NUMBER: _ClassVar[int]
    LENGTH_FIELD_NUMBER: _ClassVar[int]
    mal_id: int
    episode: int
    length: int
    def __init__(self, mal_id: _Optional[int] = ..., episode: _Optional[int] = ..., length: _Optional[int] = ...) -> None: ...

class SkipInterval(_message.Message):
    __slots__ = ("start_time", "end_time")
    START_TIME_FIELD_NUMBER: _ClassVar[int]
    END_TIME_FIELD_NUMBER: _ClassVar[int]
    start_time: float
    end_time: float
    def __init__(self, start_time: _Optional[float] = ..., end_time: _Optional[float] = ...) -> None: ...

class SkipTime(_message.Message):
    __slots__ = ("interval", "skip_type", "episode_length")
    INTERVAL_FIELD_NUMBER: _ClassVar[int]
    SKIP_TYPE_FIELD_NUMBER: _ClassVar[int]
    EPISODE_LENGTH_FIELD_NUMBER: _ClassVar[int]
    interval: SkipInterval
    skip_type: str
    episode_length: float
    def __init__(self, interval: _Optional[_Union[SkipInterval, _Mapping]] = ..., skip_type: _Optional[str] = ..., episode_length: _Optional[float] = ...) -> None: ...

class SkipTimesResponse(_message.Message):
    __slots__ = ("results",)
    RESULTS_FIELD_NUMBER: _ClassVar[int]
    results: _containers.RepeatedCompositeFieldContainer[SkipTime]
    def __init__(self, results: _Optional[_Iterable[_Union[SkipTime, _Mapping]]] = ...) -> None: ...
