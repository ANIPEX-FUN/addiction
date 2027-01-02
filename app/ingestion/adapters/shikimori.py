"""Адаптер Shikimori (JSON API https://shikimori.io/api).

Использует только официальный JSON API (не HTML-парсер legacy). Запросы идут
через ``ResilientClient``; нормализация — чистые функции.
"""

from __future__ import annotations

import time
from datetime import date, timedelta
from typing import Any
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.domain.freshness import ensure_utc
from app.domain.season import SEASON_LABELS
from app.ingestion.adapters._helpers import (
    absolute_url,
    clean_int,
    clean_text,
    parse_date,
    parse_datetime,
)
from app.ingestion.contracts import InvalidPayloadError, RawResult
from app.ingestion.mirror import (
    AnimeBundle,
    NormalizedAnime,
    NormalizedEpisode,
    NormalizedExternalId,
    NormalizedScheduleEntry,
    NormalizedTitle,
    NormalizedUpdate,
)
from app.ingestion.resilience import ResilientClient

SOURCE = "shikimori"
SITE_URL = "https://shikimori.io"
MAX_SYNTHETIC_EPISODES = 2000

SEASON_PARAM = {"winter": "winter", "spring": "spring", "summer": "summer", "autumn": "fall"}
KIND_VALUES = frozenset(
    {"tv", "movie", "ova", "ona", "special", "tv_special", "music", "pv", "cm", "tv_13", "tv_24", "tv_48"}
)
STATUS_VALUES = frozenset({"ongoing", "released", "anons"})


def season_param(year: int, season: str) -> str:
    normalized = season.strip().lower()
    prefix = SEASON_PARAM.get(normalized, normalized or "fall")
    return f"{prefix}_{int(year)}"


def _slug_from_url(url: str | None, anime_id: int) -> str | None:
    if not url:
        return None
    tail = url.rstrip("/").rsplit("/", 1)[-1]
    prefix = f"{anime_id}-"
    if tail.startswith(prefix):
        tail = tail[len(prefix) :]
    return f"{anime_id}-{tail}"[:255]


def _genre_names(genres: Any) -> list[str] | None:
    if not isinstance(genres, list):
        return None
    names: list[str] = []
    for item in genres:
        if isinstance(item, dict):
            name = clean_text(item.get("russian")) or clean_text(item.get("name"))
        else:
            name = clean_text(item)
        if name:
            names.append(name)
    return names


def _studio_names(studios: Any) -> list[str] | None:
    if not isinstance(studios, list):
        return None
    names: list[str] = []
    for item in studios:
        if isinstance(item, dict):
            name = clean_text(item.get("name"))
        else:
            name = clean_text(item)
        if name:
            names.append(name)
    return names


def _title_of(item: dict[str, Any]) -> str | None:
    return clean_text(item.get("russian")) or clean_text(item.get("name"))


def _external_id(item: dict[str, Any]) -> str:
    raw_id = clean_int(item.get("id"))
    if raw_id is None:
        raise InvalidPayloadError("Shikimori payload has no numeric id")
    return str(raw_id)


def _common_fields(item: dict[str, Any]) -> dict[str, Any]:
    anime_id = clean_int(item.get("id"))
    assert anime_id is not None
    aired_on = parse_date(item.get("aired_on"))
    image = item.get("image") or {}
    kind = clean_text(item.get("kind"))
    status = clean_text(item.get("status"))
    year = aired_on.year if aired_on is not None else None
    season = SEASON_LABELS[aired_on.month] if aired_on is not None else None
    titles = item.get("english") if isinstance(item.get("english"), list) else []
    english_first = next((clean_text(value) for value in titles if clean_text(value)), None)
    japanese = item.get("japanese") if isinstance(item.get("japanese"), list) else []
    japanese_first = next((clean_text(value) for value in japanese if clean_text(value)), None)
    name = clean_text(item.get("name"))
    fields: dict[str, Any] = {
        "slug": _slug_from_url(clean_text(item.get("url")), anime_id),
        "title_ru": clean_text(item.get("russian")),
        "title_en": english_first or name,
        "title_jp": japanese_first,
        "kind": kind.lower() if kind else None,
        "status": status.lower() if status else None,
        "year": year,
        "released_on": parse_date(item.get("released_on")),
        "season": season,
        "episodes_total": (clean_int(item.get("episodes")) or None),
        "episode_duration": (clean_int(item.get("duration")) or None),
    }
    poster = None
    if isinstance(image, dict):
        poster = clean_text(image.get("original")) or clean_text(image.get("preview")) or clean_text(image.get("x96"))
    fields["poster_url"] = absolute_url(poster, SITE_URL)
    fields["info"] = shiki_info(item)
    return fields


def _titles(item: dict[str, Any]) -> list[NormalizedTitle]:
    result: list[NormalizedTitle] = []
    russian = clean_text(item.get("russian"))
    name = clean_text(item.get("name"))
    if russian:
        result.append(NormalizedTitle(title=russian, lang="ru", kind="main"))
    if name:
        result.append(NormalizedTitle(title=name, lang="ja-Latn", kind="synonym"))
    for value in item.get("english") or []:
        text_value = clean_text(value)
        if text_value:
            result.append(NormalizedTitle(title=text_value, lang="en", kind="synonym"))
    for value in item.get("japanese") or []:
        text_value = clean_text(value)
        if text_value:
            result.append(NormalizedTitle(title=text_value, lang="ja", kind="synonym"))
    for value in item.get("synonyms") or []:
        text_value = clean_text(value)
        if text_value:
            result.append(NormalizedTitle(title=text_value, lang="ru", kind="synonym"))
    return result


def _external_ids(item: dict[str, Any]) -> list[NormalizedExternalId]:
    external_id = _external_id(item)
    url = absolute_url(clean_text(item.get("url")), SITE_URL)
    ids = [NormalizedExternalId(source=SOURCE, external_id=external_id, id_type="id", url=url)]
    if item.get("myanimelist_id"):
        ids.append(NormalizedExternalId("mal", str(item["myanimelist_id"]), "id"))
    return ids


def _synthetic_episodes(item: dict[str, Any], *, aired_on: date | None) -> list[NormalizedEpisode]:
    total = clean_int(item.get("episodes"))
    aired = clean_int(item.get("episodes_aired"))
    total = total or 0
    released_on = parse_date(item.get("released_on"))
    aired_count = max(0, aired or 0)
    if released_on and item.get("status") == "released":
        aired_count = max(aired_count, total)
    count = min(max(total, aired_count), MAX_SYNTHETIC_EPISODES)
    episodes: list[NormalizedEpisode] = []
    for number in range(1, count + 1):
        air_date = aired_on + timedelta(days=7 * (number - 1)) if aired_on is not None else None
        if released_on and number == total:
            air_date = released_on
        episodes.append(
            NormalizedEpisode(
                season=1,
                number=number,
                title=None,
                air_date=air_date,
                is_released=number <= aired_count,
                is_synthetic=True,
            )
        )
    return episodes


def schedule_entry_for_anime(item: dict[str, Any], *, anime_id: int) -> NormalizedScheduleEntry | None:
    next_at = parse_datetime(item.get("next_episode_at"))
    if next_at is None:
        return None
    aired = clean_int(item.get("episodes_aired")) or 0
    return NormalizedScheduleEntry(
        external_id=str(anime_id),
        title=_title_of(item),
        air_at=next_at,
        episode_number=clean_int(item.get("next_episode")) or max(0, aired) + 1,
    )


def normalize_anime(payload: dict[str, Any]) -> AnimeBundle:
    """Нормализует детальный ответ ``/api/animes/{id}``."""
    if not isinstance(payload, dict) or clean_int(payload.get("id")) is None:
        raise InvalidPayloadError("Shikimori anime payload must be an object with numeric id")
    anime_id = clean_int(payload.get("id"))
    assert anime_id is not None
    fields = _common_fields(payload)
    description = clean_text(payload.get("description"))
    if description is not None:
        fields["description"] = description
    genres = _genre_names(payload.get("genres"))
    if genres is not None:
        fields["genres"] = genres
    studios = _studio_names(payload.get("studios"))
    if studios is not None:
        fields["studios"] = studios
    aired_on = parse_date(payload.get("aired_on"))
    bundle = AnimeBundle(
        source=SOURCE,
        anime=NormalizedAnime(
            fields=fields,
            external_ids=_external_ids(payload),
            titles=_titles(payload),
        ),
        episodes=_synthetic_episodes(payload, aired_on=aired_on),
        translations=[],
        schedule_entries=[],
    )
    entry = schedule_entry_for_anime(payload, anime_id=anime_id)
    if entry is not None:
        bundle.schedule_entries.append(entry)
        if entry.episode_number > 0 and not any(
            ep.number == entry.episode_number and ep.is_released for ep in bundle.episodes
        ):
            bundle.episodes = [ep for ep in bundle.episodes if ep.number != entry.episode_number]
            bundle.episodes.append(
                NormalizedEpisode(entry.episode_number, air_date=entry.air_at.date(), is_synthetic=True, scheduled=True)
            )
            bundle.episodes.sort(key=lambda ep: ep.number)
    return bundle


def normalize_list_item(
    item: dict[str, Any],
    *,
    year_override: int | None = None,
    season_override: str | None = None,
) -> AnimeBundle:
    """Нормализует краткий элемент списка ``/api/animes`` (без detail-полей)."""
    if not isinstance(item, dict) or clean_int(item.get("id")) is None:
        raise InvalidPayloadError("Shikimori list item must be an object with numeric id")
    fields = _common_fields(item)
    if year_override is not None and not fields.get("year"):
        fields["year"] = int(year_override)
    if season_override is not None:
        fields["season"] = season_override
    return AnimeBundle(
        source=SOURCE,
        anime=NormalizedAnime(
            fields=fields,
            external_ids=_external_ids(item),
            titles=_titles(item),
        ),
    )


def normalize_updates_item(item: dict[str, Any], *, now: Any) -> tuple[AnimeBundle, NormalizedUpdate | None]:
    """Нормализует элемент ``order=updated_at_desc`` в bundle + запись updates."""
    current = ensure_utc(now)
    bundle = normalize_list_item(item)
    aired = clean_int(item.get("episodes_aired")) or 0
    anime_id = clean_int(item.get("id"))
    if anime_id is None:
        return bundle, None
    title = _title_of(item)
    update_title = f"{title} — эпизод {aired}" if title else f"Эпизод {aired}"
    update = NormalizedUpdate(
        external_id=f"{anime_id}:{aired}",
        kind="episode" if aired else "anime",
        title=update_title if aired else title,
        url=absolute_url(clean_text(item.get("url")), SITE_URL),
        published_at=current,
    )
    return bundle, update


def search_matches(bundle: AnimeBundle, *, kind: str | None, status: str | None, year: int | None) -> bool:
    fields = bundle.anime.fields
    if kind and (fields.get("kind") or "").lower() != kind.lower():
        return False
    if status and (fields.get("status") or "").lower() != status.lower():
        return False
    if year is not None and fields.get("year") != year:
        return False
    return True


def list_items(result: RawResult) -> list[dict[str, Any]]:
    payload = result.payload
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        data = payload.get("data")
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    raise InvalidPayloadError("invalid list payload")


class ShikimoriAdapter:
    """HTTP-адаптер Shikimori JSON API."""

    source = SOURCE

    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        transport: Any = None,
    ) -> None:
        self._settings = settings
        self._client = ResilientClient(
            source=SOURCE,
            base_url=settings.shikimori_base_url,
            session_factory=session_factory,
            settings=settings,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> ShikimoriAdapter:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def _deadline(self) -> float:
        return time.monotonic() + self._settings.upstream_operation_timeout_s

    async def fetch_anime(self, external_id: str) -> RawResult:
        return await self._client.request_json(
            "GET",
            f"/api/animes/{quote(str(external_id), safe='')}",
            operation="anime.detail",
            deadline=self._deadline(),
        )

    async def list_anime(
        self,
        *,
        operation: str = "anime.list",
        status: str | None = None,
        kind: str | None = None,
        season: str | None = None,
        search: str | None = None,
        order: str = "popularity",
        page: int = 1,
        limit: int = 50,
    ) -> RawResult:
        params: dict[str, Any] = {
            "limit": max(1, min(50, int(limit))),
            "page": max(1, int(page)),
            "order": order,
        }
        if status:
            lowered = status.lower()
            if lowered in STATUS_VALUES:
                params["status"] = lowered
        if kind:
            lowered = kind.lower()
            if lowered in KIND_VALUES:
                params["kind"] = lowered
        if season:
            params["season"] = season
        if search:
            params["search"] = search
        return await self._client.request_json(
            "GET",
            "/api/animes",
            operation=operation,
            params=params,
            deadline=self._deadline(),
        )

    async def search(self, query: str, **filters: Any) -> RawResult:
        year = filters.get("year")
        season = str(int(year)) if year is not None else None
        # В Shikimori ``season=2024`` — это фильтр по году.
        return await self.list_anime(
            operation="search.list",
            status=filters.get("status"),
            kind=filters.get("kind"),
            season=season,
            search=query,
            order="popularity",
            page=int(filters.get("page") or 1),
            limit=int(filters.get("limit") or 20),
        )

    async def schedule(self) -> RawResult:
        return await self._client.request_json(
            "GET", "/api/calendar", operation="schedule.calendar", deadline=self._deadline()
        )

    async def references(self):
        return await self._client.request_json("GET", "/api/genres", operation="genres")

    async def updates(self, *, limit: int = 50) -> RawResult:
        return await self.list_anime(
            operation="updates.list",
            order="updated_at_desc",
            page=1,
            limit=limit,
        )

    async def season(self, year: int, season: str, *, page: int = 1, limit: int = 50) -> RawResult:
        return await self.list_anime(
            operation="season.list",
            season=season_param(year, season),
            order="popularity",
            page=page,
            limit=limit,
        )

    async def catalog(self, *, order: str = "updated_at_desc", page: int = 1, limit: int = 50) -> RawResult:
        return await self.list_anime(
            operation="catalog.list",
            order=order,
            page=page,
            limit=limit,
        )


__all__ = [
    "KIND_VALUES",
    "SITE_URL",
    "SOURCE",
    "STATUS_VALUES",
    "ShikimoriAdapter",
    "list_items",
    "normalize_anime",
    "normalize_list_item",
    "normalize_updates_item",
    "schedule_entry_for_anime",
    "search_matches",
    "season_param",
]


def shiki_info(item):
    image = item.get("image") or {}
    fields = {
        "aired_on": item.get("aired_on"),
        "rating": item.get("rating"),
        "franchise": item.get("franchise"),
        "episodes_aired": clean_int(item.get("episodes_aired")),
        "poster_original_url": absolute_url(image.get("original"), SITE_URL),
        "score_shikimori": item.get("score"),
    }
    if "next_episode_at" in item:
        fields["next_episode_at"] = item.get("next_episode_at") or ""
    if "screenshots" in item or "description" in item:
        fields["screenshots"] = [
            {key: absolute_url(shot.get(key), SITE_URL) for key in ("original", "preview")}
            for shot in item.get("screenshots") or []
        ]
    if "videos" in item or "description" in item:
        fields["trailers"] = [v for v in item.get("videos") or [] if v.get("kind") in ("pv", "trailer", "teaser", "cm")]
    if "rates_scores_stats" in item or "description" in item:
        fields["score_stats"] = item.get("rates_scores_stats") or []
    return fields
