"""Адаптер AniLiberty (https://aniliberty.top/api/v1).

Все запросы идут через ``ResilientClient`` (token bucket, retry, breaker,
таймауты). Нормализация — чистые функции без БД, чтобы их можно было
проверять на записанных contract fixtures.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from datetime import time as dt_time
from typing import Any
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.domain.freshness import ensure_utc
from app.ingestion.adapters._helpers import (
    absolute_url,
    clean_int,
    clean_text,
    parse_datetime,
    split_titles,
)
from app.ingestion.contracts import InvalidPayloadError, RawResult
from app.ingestion.mirror import (
    AnimeBundle,
    NormalizedAnime,
    NormalizedEpisode,
    NormalizedExternalId,
    NormalizedScheduleEntry,
    NormalizedTitle,
    NormalizedTranslation,
    NormalizedUpdate,
)
from app.ingestion.resilience import ResilientClient
from app.ingestion.streams import Stream

SOURCE = "aniliberty"
LABEL = "AniLiberty"
SITE_URL = "https://aniliberty.top"
MAX_SYNTHETIC_EPISODES = 2000

KIND_MAP: dict[str, str] = {
    "tv": "tv",
    "ona": "ona",
    "web": "web",
    "ova": "ova",
    "oad": "oad",
    "movie": "movie",
    "dorama": "dorama",
    "special": "special",
}
SEASONS: frozenset[str] = frozenset({"winter", "spring", "summer", "autumn"})
DEFAULT_AIR_TIME = dt_time(12, 0, tzinfo=UTC)


def release_site_url(release: dict[str, Any]) -> str | None:
    release_id = release.get("id")
    if not release_id:
        raise InvalidPayloadError("missing release id")
    alias = clean_text(release.get("alias"))
    suffix = f"{alias}-{release_id}" if alias else str(release_id)
    return f"{SITE_URL}/anime/releases/release/{suffix}"


def release_title(release: dict[str, Any]) -> str | None:
    name = release.get("name") or {}
    return clean_text(name.get("main")) or clean_text(name.get("english")) or clean_text(release.get("alias"))


def _normalize_kind(value: Any) -> str | None:
    raw = clean_text(value)
    if raw is None:
        return None
    return KIND_MAP.get(raw.lower(), raw.lower()[:32])


def _normalize_season(value: Any) -> str | None:
    raw = clean_text(value)
    if raw is None:
        return None
    lowered = raw.lower()
    return lowered if lowered in SEASONS else None


def _normalize_status(release: dict[str, Any], episodes: list[Any]) -> str | None:
    now = datetime.now(UTC)
    if (clean_int(release.get("year")) or 0) > now.year:
        return "anons"
    if release.get("is_ongoing"):
        return "ongoing"
    published = [dt for ep in episodes if (dt := parse_datetime(ep.get("published_at")))]
    if any(dt <= now for dt in published):
        return "released"
    if published or release.get("is_in_production"):
        return "anons"
    # A catalog snippet without episodes cannot establish that airing has finished.
    return None


def _normalize_external_ids(release: dict[str, Any]) -> list[NormalizedExternalId]:
    result: list[NormalizedExternalId] = []
    release_id = release.get("id")
    if not release_id:
        raise InvalidPayloadError("missing release id")
    if release_id is not None:
        result.append(
            NormalizedExternalId(
                source=SOURCE,
                external_id=str(release_id),
                id_type="release_id",
                url=release_site_url(release),
            )
        )
    shikimori = release.get("shikimori")
    if isinstance(shikimori, dict) and shikimori.get("id") is not None:
        result.append(
            NormalizedExternalId(
                source="shikimori",
                external_id=str(shikimori["id"]),
                id_type="id",
                url=clean_text(shikimori.get("url")),
            )
        )
    mal = release.get("mal")
    if isinstance(mal, dict) and mal.get("id") is not None:
        result.append(
            NormalizedExternalId(
                source="mal",
                external_id=str(mal["id"]),
                id_type="id",
                url=clean_text(mal.get("url")),
            )
        )
    return result


def _episode_from_payload(episode: dict[str, Any]) -> NormalizedEpisode | None:
    ordinal = clean_int(episode.get("ordinal"))
    if ordinal is None or ordinal < 0:
        return None
    published_at = parse_datetime(episode.get("published_at"))
    title = clean_text(episode.get("name")) or clean_text(episode.get("name_english"))
    return NormalizedEpisode(
        season=1,
        number=ordinal,
        title=title,
        air_date=published_at.date() if published_at is not None else None,
        info=episode_info(episode),
        is_released=published_at is not None,
    )


def _episodes_from_release(release: dict[str, Any], raw_episodes: list[Any]) -> list[NormalizedEpisode]:
    episodes: dict[int, NormalizedEpisode] = {}
    for raw in raw_episodes:
        if not isinstance(raw, dict):
            continue
        item = _episode_from_payload(raw)
        if item is not None:
            episodes[item.number] = item
    total = clean_int(release.get("episodes_total"))
    if total is not None and total > 0:
        total = min(total, MAX_SYNTHETIC_EPISODES)
        for number in range(1, total + 1):
            if number not in episodes:
                episodes[number] = NormalizedEpisode(number=number, is_synthetic=True)
    return [episodes[number] for number in sorted(episodes)]


def _translations_from_release(release: dict[str, Any]) -> list[NormalizedTranslation]:
    members = release.get("members") or []
    has_voice = any(
        isinstance(member, dict) and (member.get("role") or {}).get("value") == "voicing" for member in members
    )
    if not (has_voice or release.get("external_player")):
        return []
    total = clean_int(release.get("episodes_total"))
    published = [
        clean_int(ep.get("ordinal"))
        for ep in (release.get("episodes") or [])
        if isinstance(ep, dict) and ep.get("published_at")
    ]
    published_numbers = [number for number in published if number is not None]
    series_from = 1
    series_to = total or (max(published_numbers) if published_numbers else None)
    return [
        NormalizedTranslation(
            translation_id="aniliberty",
            name=LABEL,
            type="voice",
            player=LABEL,
            series_from=series_from,
            series_to=series_to,
            source=SOURCE,
        )
    ]


def normalize_release(
    release: dict[str, Any],
    *,
    with_episodes: bool = False,
    with_translations: bool = False,
) -> AnimeBundle:
    """Нормализует релиз AniLiberty (детальный или краткий) в ``AnimeBundle``."""
    name = release.get("name") or {}
    name_main = clean_text(name.get("main"))
    name_english = clean_text(name.get("english"))
    alternative = clean_text(name.get("alternative"))
    genres_raw = release.get("genres") or []
    genres = [
        genre
        for genre in (clean_text((item or {}).get("name")) for item in genres_raw if isinstance(item, dict))
        if genre
    ]
    raw_episodes = release.get("episodes") if isinstance(release.get("episodes"), list) else []
    poster = release.get("poster") or {}

    fields: dict[str, Any] = {
        "slug": clean_text(release.get("alias")),
        "title_ru": name_main,
        "title_en": name_english,
        "kind": _normalize_kind((release.get("type") or {}).get("value")),
        "status": _normalize_status(release, raw_episodes),
        "year": clean_int(release.get("year")),
        "season": _normalize_season((release.get("season") or {}).get("value")),
        "episodes_total": clean_int(release.get("episodes_total")),
        "episode_duration": clean_int(release.get("average_duration_of_episode")),
        "info": liberty_info(release),
        "description": clean_text(release.get("description")),
        "poster_url": absolute_url(clean_text(poster.get("src")) or clean_text(poster.get("preview")), SITE_URL),
        "genres": genres if genres else None,
    }

    titles: list[NormalizedTitle] = []
    if name_main:
        titles.append(NormalizedTitle(title=name_main, lang="ru", kind="main"))
    if name_english:
        titles.append(NormalizedTitle(title=name_english, lang="en", kind="main"))
    for alt in split_titles(alternative):
        titles.append(NormalizedTitle(title=alt, lang="ru", kind="alternative"))

    bundle = AnimeBundle(
        source=SOURCE,
        anime=NormalizedAnime(
            fields=fields,
            external_ids=_normalize_external_ids(release),
            titles=titles,
        ),
        episodes=_episodes_from_release(release, raw_episodes) if with_episodes else [],
        translations=_translations_from_release(release) if with_translations else None,
    )
    if with_episodes:
        translation = "aniliberty" if bundle.translations else None
        for ep in raw_episodes:
            number = clean_int(ep.get("ordinal"))
            if number is None:
                continue
            for quality in (480, 720, 1080):
                url = ep.get(f"hls_{quality}")
                if url:
                    bundle.streams.append(
                        Stream(
                            number,
                            url,
                            translation,
                            kind="hls",
                            quality=quality,
                            timecodes={k: ep[k] for k in ("opening", "ending") if ep.get(k)},
                        )
                    )
            player = ep.get("external_player") or release.get("external_player")
            if isinstance(player, str):
                bundle.streams.append(Stream(number, player, translation))
    return bundle


def _next_air_datetime(
    *,
    now: datetime,
    weekday: int | None,
    at_time: dt_time,
) -> datetime | None:
    if weekday is None or not (1 <= weekday <= 7):
        return None
    days_ahead = (weekday - now.isoweekday()) % 7
    target_date = now.date() + timedelta(days=days_ahead)
    target = datetime.combine(target_date, at_time, tzinfo=UTC)
    if target <= now:
        target += timedelta(days=7)
    return target


def normalize_schedule_items(
    items: list[dict[str, Any]],
    *,
    now: datetime,
) -> list[tuple[AnimeBundle, list[NormalizedScheduleEntry]]]:
    """Нормализует элементы ``/anime/schedule/week`` в bundle + записи расписания."""
    current = ensure_utc(now)
    result: list[tuple[AnimeBundle, list[NormalizedScheduleEntry]]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        release = item.get("release")
        if not isinstance(release, dict) or release.get("id") is None:
            continue
        release_id = str(release["id"])
        bundle = normalize_release(release, with_episodes=False, with_translations=False)
        title = release_title(release)
        entries: list[NormalizedScheduleEntry] = []

        published = item.get("published_release_episode")
        published_at: datetime | None = None
        if isinstance(published, dict) and published.get("published_at"):
            published_at = parse_datetime(published.get("published_at"))
        if published_at is not None:
            ordinal = clean_int((published or {}).get("ordinal")) or 0
            entries.append(
                NormalizedScheduleEntry(
                    external_id=release_id,
                    title=title,
                    air_at=published_at,
                    episode_number=ordinal,
                )
            )
            episode = _episode_from_payload(published)  # type: ignore[arg-type]
            if episode is not None and episode not in bundle.episodes:
                bundle.episodes.append(episode)

        next_number = clean_int(item.get("next_release_episode_number"))
        if next_number is not None and next_number > 0:
            publish_day = (release.get("publish_day") or {}).get("value")
            weekday = clean_int(publish_day)
            at_time = published_at.timetz().replace(tzinfo=UTC) if published_at is not None else DEFAULT_AIR_TIME
            air_at = _next_air_datetime(now=current, weekday=weekday, at_time=at_time)
            if air_at is not None:
                entries.append(
                    NormalizedScheduleEntry(
                        external_id=release_id,
                        title=title,
                        air_at=air_at,
                        episode_number=next_number,
                    )
                )
                placeholder = NormalizedEpisode(
                    is_synthetic=True,
                    scheduled=True,
                    season=1,
                    number=next_number,
                    air_date=air_at.date(),
                    is_released=False,
                )
                if all(ep.number != next_number for ep in bundle.episodes):
                    bundle.episodes.append(placeholder)

        if entries or bundle.episodes:
            result.append((bundle, entries))
    return result


def normalize_latest_release(
    release: dict[str, Any],
    *,
    now: datetime,
) -> tuple[AnimeBundle, NormalizedUpdate | None]:
    """Нормализует элемент ``/anime/releases/latest`` в bundle + запись updates."""
    current = ensure_utc(now)
    bundle = normalize_release(release, with_episodes=False, with_translations=False)
    latest_episode = release.get("latest_episode")
    update: NormalizedUpdate | None = None
    if isinstance(latest_episode, dict) and latest_episode.get("id"):
        episode = _episode_from_payload(latest_episode)
        if episode is not None:
            bundle.episodes.append(episode)
        published_at = (
            parse_datetime(latest_episode.get("published_at")) or parse_datetime(release.get("fresh_at")) or current
        )
        ordinal = clean_int(latest_episode.get("ordinal"))
        title = release_title(release)
        if title:
            suffix = f" — эпизод {ordinal}" if ordinal is not None else ""
            update_title = f"{title}{suffix}"
        else:
            update_title = clean_text(latest_episode.get("name"))
        update = NormalizedUpdate(
            external_id=str(latest_episode["id"]),
            kind="episode",
            title=update_title,
            url=release_site_url(release),
            published_at=published_at,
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


class AniLibertyAdapter:
    """HTTP-адаптер AniLiberty."""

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
            base_url=settings.aniliberty_base_url,
            session_factory=session_factory,
            settings=settings,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> AniLibertyAdapter:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def _deadline(self) -> float:
        return time.monotonic() + self._settings.upstream_operation_timeout_s

    async def fetch_anime(self, external_id: str) -> RawResult:
        return await self._client.request_json(
            "GET",
            f"/anime/releases/{quote(str(external_id), safe='')}",
            operation="anime.release",
            deadline=self._deadline(),
        )

    async def search(self, query: str, **filters: Any) -> RawResult:
        limit = int(filters.get("limit") or 20)
        return await self._client.request_json(
            "GET",
            "/app/search/releases",
            operation="search.releases",
            params={"query": query},
            params_for_hash={"query": query, "limit": limit},
            deadline=self._deadline(),
        )

    async def references(self):
        return await self._client.request_json("GET", "/anime/genres", operation="genres")

    async def schedule(self) -> RawResult:
        deadline = self._deadline()
        week = await self._client.request_json(
            "GET", "/anime/schedule/week", operation="schedule.week", deadline=deadline
        )
        now = await self._client.request_json("GET", "/anime/schedule/now", operation="schedule.now", deadline=deadline)
        if not isinstance(week.payload, list) or not isinstance(now.payload, dict):
            raise InvalidPayloadError("invalid AniLiberty schedule")
        items = list(week.payload)
        for key in ("today", "tomorrow", "yesterday"):
            items.extend(now.payload[key])
        return RawResult(SOURCE, "schedule", items, now.fetched_at, snapshots=week.snapshots + now.snapshots)

    async def catalog(
        self,
        *,
        page: int = 1,
        limit: int = 50,
        seasons: list[str] | None = None,
        from_year: int | None = None,
        to_year: int | None = None,
        sorting: str = "FRESH_AT_DESC",
    ) -> RawResult:
        filters = {"sorting": sorting}
        if seasons:
            filters["seasons"] = seasons
        years = {k: v for k, v in {"from_year": from_year, "to_year": to_year}.items() if v is not None}
        if years:
            filters["years"] = years
        body = {"page": page, "limit": limit, "f": filters}
        return await self._client.request_json(
            "POST",
            "/anime/catalog/releases",
            operation="catalog.releases",
            json_body=body,
            deadline=self._deadline(),
        )

    async def latest(self, *, limit: int = 50) -> RawResult:
        return await self._client.request_json(
            "GET",
            "/anime/releases/latest",
            operation="updates.latest",
            params={"limit": int(limit)},
            deadline=self._deadline(),
        )


def catalog_items(result: RawResult) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    payload = result.payload
    if isinstance(payload, dict):
        if not isinstance(payload.get("data"), list):
            raise InvalidPayloadError("missing catalog data")
        items = payload["data"]
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        return [item for item in items if isinstance(item, dict)], meta
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)], {}
    raise InvalidPayloadError("invalid catalog payload")


def pagination_of(meta: dict[str, Any]) -> dict[str, int | None]:
    pagination = meta.get("pagination") if isinstance(meta.get("pagination"), dict) else {}
    return {
        "current_page": clean_int(pagination.get("current_page")),
        "total_pages": clean_int(pagination.get("total_pages")),
        "total": clean_int(pagination.get("total")),
        "per_page": clean_int(pagination.get("per_page")),
    }


__all__ = [
    "AniLibertyAdapter",
    "LABEL",
    "SOURCE",
    "catalog_items",
    "normalize_latest_release",
    "normalize_release",
    "normalize_schedule_items",
    "pagination_of",
    "release_site_url",
    "release_title",
    "search_matches",
]


def liberty_info(item):
    covers = item.get("background_covers") or []
    return {
        "votes_aniliberty": (item.get("rating") or {}).get("votes"),
        "score_aniliberty": (item.get("rating") or {}).get("average"),
        "backdrop_url": absolute_url(covers[0].get("preview"), SITE_URL) if covers else None,
        "liberty_poster": absolute_url((item.get("poster") or {}).get("src"), SITE_URL),
        "liberty_aired": max(
            (e.get("ordinal") or 0 for e in item.get("episodes") or [] if e.get("published_at")), default=None
        ),
        **{k: item.get(k) for k in ("is_blocked_by_geo", "is_blocked_by_copyrights")},
    }


def episode_info(ep):
    result = {
        k: ep[k]
        for k in (
            "duration",
            "description",
            "opening",
            "ending",
            "recap",
            "is_blocked_by_geo",
            "is_blocked_by_copyrights",
        )
        if ep.get(k) is not None
    }
    if preview := (ep.get("preview") or {}).get("src"):
        result["preview_url"] = absolute_url(preview, SITE_URL)
    result["available_qualities"] = [q for q in (480, 720, 1080) if ep.get(f"hls_{q}")]
    return result
