"""Реальные обработчики очереди для worker-aniliberty и worker-shikimori.

Каждый handler:
1. выполняет запросы к источнику через адаптер (resilience: лимиты, retry,
   breaker, таймауты);
2. в одной транзакции пишет ``raw_snapshots`` + нормализованные сущности +
   ``data_freshness`` + ``source_state.last_success_at``;
3. при ошибке фиксирует ``source_state.last_error`` и пробрасывает исключение,
   чтобы очередь перевела задачу в retry/dead/failed.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any, TypeVar

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import SYNC_LAST_SUCCESS_TIMESTAMP
from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId, Job
from app.domain.repositories import get_anime
from app.ingestion.adapters import AniLibertyAdapter, ShikimoriAdapter
from app.ingestion.adapters import aniliberty as al
from app.ingestion.adapters import shikimori as sh
from app.ingestion.adapters._helpers import clean_int
from app.ingestion.contracts import (
    InvalidPayloadError,
    RawSnapshotRecord,
    UpstreamTimeoutError,
)
from app.ingestion.mirror import (
    FRESH_CATALOG,
    FRESH_SCHEDULE,
    FRESH_SEASON,
    FRESH_UPDATES,
    STALE_CATALOG,
    STALE_SCHEDULE,
    STALE_SEASON,
    STALE_UPDATES,
    NormalizedScheduleEntry,
    NormalizedUpdate,
    mark_source_error,
    mark_source_success,
    replace_schedule_entries,
    set_anime_freshness,
    set_freshness,
    upsert_anime_bundle,
    upsert_updates,
    write_raw_snapshots,
)
from app.ingestion.sections import sync_section
from app.workers.registry import WorkerContext, register

logger = logging.getLogger("addiction.handlers")

AdapterT = TypeVar("AdapterT")
WorkResult = dict[str, Any] | None


def release_order(item):
    if not isinstance(item, dict):
        return ""
    return str((item.get("shikimori") or {}).get("id", ""))


def identity_order(bundle):
    return next((x.external_id for x in bundle.anime.external_ids if x.source == "shikimori"), "")


async def _record_source_error(context: WorkerContext, error: Exception) -> None:
    try:
        async with context.session_factory() as session:
            await mark_source_error(session, context.source, f"{type(error).__name__}: {error}")
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - запись ошибки не должна маскировать исходную
        logger.warning(
            "source_error_not_recorded",
            extra={
                "event": "source_error_not_recorded",
                "source": context.source,
                "error": f"{type(exc).__name__}: {exc}",
            },
        )


async def _execute(
    context: WorkerContext,
    adapter: AdapterT,
    work: Callable[[AdapterT, AsyncSession], Awaitable[WorkResult]],
    *,
    timeout_s: float | None = None,
) -> None:
    """Выполняет работу handler'а в одной транзакции и обновляет метрики."""
    timeout_s = timeout_s or context.settings.upstream_operation_timeout_s
    try:
        async with asyncio.timeout(timeout_s), adapter:
            async with context.session_factory() as session:
                async with session.begin():
                    info = await work(adapter, session) or {}
                    await mark_source_success(session, context.source)
            now = utcnow()
            operation = str(info.get("operation") or "sync")
            SYNC_LAST_SUCCESS_TIMESTAMP.labels(source=context.source, operation=operation).set(now.timestamp())
    except TimeoutError as exc:
        error = UpstreamTimeoutError(
            f"upstream operation exceeded {timeout_s:.1f}s"
        )
        await _record_source_error(context, error)
        raise error from exc
    except Exception as exc:
        await _record_source_error(context, exc)
        raise


def _aniliberty_adapter(context: WorkerContext) -> AniLibertyAdapter:
    return AniLibertyAdapter(
        session_factory=context.session_factory,
        settings=context.settings,
        transport=context.transport,
    )


def _shikimori_adapter(context: WorkerContext) -> ShikimoriAdapter:
    return ShikimoriAdapter(
        session_factory=context.session_factory,
        settings=context.settings,
        transport=context.transport,
    )


def _payload(job: Job) -> dict[str, Any]:
    return dict(job.payload or {})


def _payload_year(payload: dict[str, Any]) -> int | None:
    return clean_int(payload.get("year"))


async def _resolve_external_id(context: WorkerContext, job: Job) -> str:
    """Находит external_id источника из payload'а job'а или связей аниме."""
    payload = _payload(job)
    raw_external = payload.get("external_id")
    if raw_external is not None and str(raw_external).strip():
        return str(raw_external).strip()
    anime_id = clean_int(payload.get("anime_id"))
    anime_ref = payload.get("anime_ref")
    async with context.session_factory() as session:
        anime: Anime | None = None
        if anime_id is not None:
            anime = await get_anime(session, anime_id)
        if anime is None and anime_ref is not None:
            anime = await get_anime(session, str(anime_ref))
        if anime is not None:
            external = await session.scalar(
                select(AnimeExternalId)
                .where(
                    AnimeExternalId.anime_id == anime.id,
                    AnimeExternalId.source == context.source,
                )
                .order_by(AnimeExternalId.id)
                .limit(1)
            )
            if external is not None:
                return external.external_id
    if context.source == "aniliberty" and anime_ref is not None and str(anime_ref).strip():
        # AniLiberty умеет искать релиз по id или alias.
        return str(anime_ref).strip()
    if context.source == "shikimori":
        for candidate in (payload.get("external_id"), anime_ref, payload.get("anime_id")):
            text_value = str(candidate).strip() if candidate is not None else ""
            if text_value.isdigit():
                return text_value
    raise InvalidPayloadError(f"cannot resolve {context.source} external_id from payload {sorted(payload.keys())}")


# --- AniLiberty -----------------------------------------------------------------


async def handle_aniliberty_sync_anime(context: WorkerContext, job: Job) -> None:
    external_id = await _resolve_external_id(context, job)

    async def work(adapter: AniLibertyAdapter, session: AsyncSession) -> WorkResult:
        result = await adapter.fetch_anime(external_id)
        now = utcnow()
        payload = result.payload
        if not isinstance(payload, dict):
            raise InvalidPayloadError("AniLiberty release payload must be an object")
        bundle = al.normalize_release(payload, with_episodes=True, with_translations=True)
        anime_id = await upsert_anime_bundle(session, bundle, now=now)
        await write_raw_snapshots(session, result.snapshots)
        await set_anime_freshness(session, anime_id=anime_id, source="aniliberty", now=now)
        return {"operation": "sync_anime", "anime_id": anime_id}

    await _execute(context, _aniliberty_adapter(context), work)


async def handle_aniliberty_sync_schedule(context: WorkerContext, job: Job) -> None:
    async def work(adapter: AniLibertyAdapter, session: AsyncSession) -> WorkResult:
        result = await adapter.schedule()
        now = utcnow()
        if not isinstance(result.payload, list):
            raise InvalidPayloadError("expected list")
        items = result.payload
        normalized = al.normalize_schedule_items([item for item in items if isinstance(item, dict)], now=now)
        if items and not normalized:
            raise InvalidPayloadError("unrecognized schedule entries")
        entries: list[tuple[int | None, NormalizedScheduleEntry]] = []
        for bundle, bundle_entries in sorted(normalized, key=lambda pair: identity_order(pair[0])):
            anime_id = await upsert_anime_bundle(session, bundle, now=now)
            for entry in bundle_entries:
                entries.append((anime_id, entry))
        await replace_schedule_entries(session, source="aniliberty", entries=entries, now=now)
        await write_raw_snapshots(session, result.snapshots)
        await set_freshness(
            session,
            entity_type="schedule",
            entity_key="all",
            source="aniliberty",
            fresh_ttl=FRESH_SCHEDULE,
            stale_ttl=STALE_SCHEDULE,
            now=now,
        )
        return {"operation": "sync_schedule", "entries": len(entries)}

    await _execute(context, _aniliberty_adapter(context), work)


async def handle_aniliberty_sync_updates(context: WorkerContext, job: Job) -> None:
    async def work(adapter: AniLibertyAdapter, session: AsyncSession) -> WorkResult:
        result = await adapter.latest(limit=50)
        now = utcnow()
        if not isinstance(result.payload, list):
            raise InvalidPayloadError("expected list")
        items = result.payload
        updates: list[tuple[int | None, NormalizedUpdate]] = []
        for release in sorted(items, key=release_order):
            if not isinstance(release, dict):
                continue
            bundle, update = al.normalize_latest_release(release, now=now)
            anime_id = await upsert_anime_bundle(session, bundle, now=now)
            if update is not None:
                updates.append((anime_id, update))
        await upsert_updates(session, source="aniliberty", entries=updates)
        await write_raw_snapshots(session, result.snapshots)
        await set_freshness(
            session,
            entity_type="updates",
            entity_key="all",
            source="aniliberty",
            fresh_ttl=FRESH_UPDATES,
            stale_ttl=STALE_UPDATES,
            now=now,
        )
        return {"operation": "sync_updates", "updates": len(updates)}

    await _execute(context, _aniliberty_adapter(context), work)


async def _season_payload(job: Job) -> tuple[int, str]:
    payload = _payload(job)
    year = _payload_year(payload)
    season_raw = payload.get("season")
    season = str(season_raw).strip().lower() if season_raw is not None else ""
    if year is None or season not in al.SEASONS:
        raise InvalidPayloadError(f"sync_season requires integer 'year' and season in {sorted(al.SEASONS)}")
    return year, season


async def handle_aniliberty_sync_season(context: WorkerContext, job: Job) -> None:
    year, season = await _season_payload(job)
    payload = _payload(job)
    max_pages = clean_int(payload.get("pages"))

    async def work(adapter: AniLibertyAdapter, session: AsyncSession) -> WorkResult:
        now = utcnow()
        snapshots: list[RawSnapshotRecord] = []
        bundles = []
        page = 1
        total_pages = 1
        while page <= total_pages and (not max_pages or page <= max_pages):
            result = await adapter.catalog(
                page=page,
                limit=50,
                seasons=[season],
                from_year=year,
                to_year=year,
            )
            snapshots.extend(result.snapshots)
            items, meta = al.catalog_items(result)
            pagination = al.pagination_of(meta)
            total_pages = pagination.get("total_pages") or 1
            for item in items:
                bundle = al.normalize_release(item, with_episodes=False)
                bundle.anime.fields.setdefault("info", {})["aniliberty_season"] = f"{year}:{season}"
                bundles.append(bundle)
            page += 1
        from app.ingestion.seasons import lock_season

        await lock_season(session, year)
        # Acquire shared identities in a consistent order only after all HTTP calls.
        for bundle in sorted(bundles, key=identity_order):
            await upsert_anime_bundle(session, bundle, now=now)
        await write_raw_snapshots(session, snapshots)
        await set_freshness(
            session,
            entity_type="season",
            entity_key=f"{year}:{season}",
            source="aniliberty",
            fresh_ttl=FRESH_SEASON,
            stale_ttl=STALE_SEASON,
            now=now,
        )
        return {"operation": "sync_season", "items": len(bundles)}

    await _execute(context, _aniliberty_adapter(context), work)


async def _aniliberty_catalog_sync(
    context: WorkerContext,
    job: Job,
    *,
    operation: str,
    default_page_from: int,
    default_pages: int,
) -> None:
    payload = _payload(job)
    page_from = max(1, clean_int(payload.get("page_from")) or default_page_from)
    pages = max(1, min(20, clean_int(payload.get("pages")) or default_pages))

    async def work(adapter: AniLibertyAdapter, session: AsyncSession) -> WorkResult:
        now = utcnow()
        snapshots: list[RawSnapshotRecord] = []
        bundles = []
        total_pages: int | None = None
        page = page_from
        last_page = page_from - 1
        while page < page_from + pages:
            result = await adapter.catalog(page=page, limit=50)
            snapshots.extend(result.snapshots)
            items, meta = al.catalog_items(result)
            pagination = al.pagination_of(meta)
            total_pages = pagination.get("total_pages")
            for item in items:
                bundle = al.normalize_release(item, with_episodes=False)
                bundles.append(bundle)
            last_page = page
            if total_pages is not None and page >= total_pages:
                break
            if not items:
                break
            page += 1
        # Acquire shared identities in a consistent order only after all HTTP calls.
        for bundle in sorted(bundles, key=identity_order):
            await upsert_anime_bundle(session, bundle, now=now)
        await write_raw_snapshots(session, snapshots)
        await set_freshness(
            session,
            entity_type="catalog",
            entity_key="all",
            source="aniliberty",
            fresh_ttl=FRESH_CATALOG,
            stale_ttl=STALE_CATALOG,
            now=now,
        )
        if (
            operation == "backfill"
            and payload.get("bootstrap")
            and (not items or (total_pages and last_page >= total_pages))
        ):
            await finish_backfill(session, context.source)
        return {
            "operation": operation,
            "items": len(bundles),
            "last_page": last_page,
        }

    await _execute(context, _aniliberty_adapter(context), work)


async def finish_backfill(session, source):
    await set_freshness(
        session,
        entity_type="backfill",
        entity_key="all",
        source=source,
        fresh_ttl=FRESH_CATALOG,
        stale_ttl=STALE_CATALOG,
    )


async def references(context):
    adapter = (_aniliberty_adapter if context.source == "aniliberty" else _shikimori_adapter)(context)

    async def work(adapter, session):
        result = await adapter.references()
        await write_raw_snapshots(session, result.snapshots)
        return {"operation": "genres"}

    await _execute(context, adapter, work)


async def handle_aniliberty_sync_catalog(context: WorkerContext, job: Job) -> None:
    if job.payload.get("references"):
        return await references(context)
    await _aniliberty_catalog_sync(context, job, operation="sync_catalog", default_page_from=1, default_pages=4)


async def handle_aniliberty_backfill(context: WorkerContext, job: Job) -> None:
    await _aniliberty_catalog_sync(context, job, operation="backfill", default_page_from=1, default_pages=5)


async def handle_aniliberty_remote_search(context: WorkerContext, job: Job) -> None:
    payload = _payload(job)
    query = str(payload.get("query") or "").strip()
    if not query:
        raise InvalidPayloadError("remote_search requires non-empty 'query'")
    filters = payload.get("filters") if isinstance(payload.get("filters"), dict) else {}
    kind = str(filters.get("kind")).strip().lower() if filters.get("kind") else None
    status = str(filters.get("status")).strip().lower() if filters.get("status") else None
    year = clean_int(filters.get("year"))

    async def work(adapter: AniLibertyAdapter, session: AsyncSession) -> WorkResult:
        result = await adapter.search(query, limit=20)
        now = utcnow()
        if not isinstance(result.payload, list):
            raise InvalidPayloadError("expected list")
        items = result.payload
        matched = 0
        for item in sorted(items, key=release_order):
            if not isinstance(item, dict):
                continue
            try:
                bundle = al.normalize_release(item, with_episodes=False)
            except Exception:  # noqa: BLE001 - битый элемент поиска не валит весь ответ
                logger.warning("bad_search_item", extra={"event": "bad_search_item", "source": "aniliberty"})
                continue
            if not al.search_matches(bundle, kind=kind, status=status, year=year):
                continue
            await upsert_anime_bundle(session, bundle, now=now)
            matched += 1
        await write_raw_snapshots(session, result.snapshots)
        return {"operation": "remote_search", "items": matched}

    await _execute(context, _aniliberty_adapter(context), work)


# --- Shikimori ------------------------------------------------------------------


async def handle_shikimori_sync_anime(context: WorkerContext, job: Job) -> None:
    external_id = await _resolve_external_id(context, job)

    async def work(adapter: ShikimoriAdapter, session: AsyncSession) -> WorkResult:
        result = await adapter.fetch_anime(external_id)
        now = utcnow()
        bundle = sh.normalize_anime(result.payload)
        anime_id = await upsert_anime_bundle(session, bundle, now=now)
        await write_raw_snapshots(session, result.snapshots)
        await set_anime_freshness(session, anime_id=anime_id, source="shikimori", now=now)
        # The complete calendar owns schedule rows, independent of detail refreshes.
        return {"operation": "sync_anime", "anime_id": anime_id}

    await _execute(context, _shikimori_adapter(context), work)


async def handle_shikimori_sync_schedule(context: WorkerContext, job: Job) -> None:
    async def work(adapter: ShikimoriAdapter, session: AsyncSession) -> WorkResult:
        result = await adapter.schedule()
        if not isinstance(result.payload, list):
            raise InvalidPayloadError("invalid Shikimori calendar")
        entries = []
        for event in sorted(result.payload, key=lambda e: str(e["anime"]["id"])):
            item = event["anime"]
            bundle = sh.normalize_list_item(item)
            entry = sh.schedule_entry_for_anime({**item, **event}, anime_id=item["id"])
            if entry:
                entries.append((await upsert_anime_bundle(session, bundle), entry))
        await replace_schedule_entries(session, source=context.source, entries=entries)
        await write_raw_snapshots(session, result.snapshots)
        await set_freshness(
            session,
            entity_type="schedule",
            entity_key="all",
            source=context.source,
            fresh_ttl=FRESH_SCHEDULE,
            stale_ttl=STALE_SCHEDULE,
        )
        return {"operation": "sync_schedule"}

    await _execute(context, _shikimori_adapter(context), work)


async def handle_shikimori_sync_updates(context: WorkerContext, job: Job) -> None:
    async def work(adapter: ShikimoriAdapter, session: AsyncSession) -> WorkResult:
        result = await adapter.updates(limit=50)
        now = utcnow()
        updates: list[tuple[int | None, NormalizedUpdate]] = []
        for item in sorted(sh.list_items(result), key=lambda item: str(item.get("id", ""))):
            try:
                bundle, update = sh.normalize_updates_item(item, now=now)
            except InvalidPayloadError:
                continue
            anime_id = await upsert_anime_bundle(session, bundle, now=now)
            if update is not None:
                updates.append((anime_id, update))
        await upsert_updates(session, source="shikimori", entries=updates)
        await write_raw_snapshots(session, result.snapshots)
        await set_freshness(
            session,
            entity_type="updates",
            entity_key="all",
            source="shikimori",
            fresh_ttl=FRESH_UPDATES,
            stale_ttl=STALE_UPDATES,
            now=now,
        )
        return {"operation": "sync_updates", "updates": len(updates)}

    await _execute(context, _shikimori_adapter(context), work)


async def handle_shikimori_sync_season(context: WorkerContext, job: Job) -> None:
    year, season = await _season_payload(job)
    payload = _payload(job)
    max_pages = clean_int(payload.get("pages"))

    async def work(adapter: ShikimoriAdapter, session: AsyncSession) -> WorkResult:
        now = utcnow()
        snapshots: list[RawSnapshotRecord] = []
        bundles = []
        page = 1
        seen = set()
        while not max_pages or page <= max_pages:
            result = await adapter.season(year, season, page=page, limit=50)
            snapshots.extend(result.snapshots)
            items = sh.list_items(result)
            ids = {item.get("id") for item in items}
            if items and not ids - seen:
                raise InvalidPayloadError("Shikimori season page did not advance")
            seen.update(ids)
            page += 1
            for item in items:
                try:
                    bundle = sh.normalize_list_item(item, year_override=year, season_override=season)
                    bundle.anime.fields.setdefault("info", {})["shikimori_season"] = f"{year}:{season}"
                except InvalidPayloadError:
                    continue
                bundles.append(bundle)
            if len(items) < 50:
                break
        from app.ingestion.seasons import lock_season

        await lock_season(session, year)
        # Acquire shared identities in a consistent order only after all HTTP calls.
        for bundle in sorted(bundles, key=identity_order):
            await upsert_anime_bundle(session, bundle, now=now)
        await write_raw_snapshots(session, snapshots)
        await set_freshness(
            session,
            entity_type="season",
            entity_key=f"{year}:{season}",
            source="shikimori",
            fresh_ttl=FRESH_SEASON,
            stale_ttl=STALE_SEASON,
            now=now,
        )
        return {"operation": "sync_season", "items": len(bundles)}

    await _execute(context, _shikimori_adapter(context), work)


async def handle_shikimori_sync_catalog(context: WorkerContext, job: Job) -> None:
    if job.payload.get("references"):
        return await references(context)
    payload = _payload(job)
    recent_pages = max(1, min(10, clean_int(payload.get("recent_pages")) or 2))
    popular_pages = max(
        0, min(10, clean_int(payload.get("popular_pages")) if payload.get("popular_pages") is not None else 2)
    )

    async def work(adapter: ShikimoriAdapter, session: AsyncSession) -> WorkResult:
        now = utcnow()
        snapshots: list[RawSnapshotRecord] = []
        bundles = []
        plan: list[tuple[str, int]] = [("updated_at_desc", page) for page in range(1, recent_pages + 1)]
        plan.extend(("popularity", page) for page in range(1, popular_pages + 1))
        for order, page in plan:
            result = await adapter.catalog(order=order, page=page, limit=50)
            snapshots.extend(result.snapshots)
            items = sh.list_items(result)
            for item in items:
                try:
                    bundle = sh.normalize_list_item(item)
                except InvalidPayloadError:
                    continue
                bundles.append(bundle)
        # Acquire shared identities in a consistent order only after all HTTP calls.
        for bundle in sorted(bundles, key=identity_order):
            await upsert_anime_bundle(session, bundle, now=now)
        await write_raw_snapshots(session, snapshots)
        await set_freshness(
            session,
            entity_type="catalog",
            entity_key="all",
            source="shikimori",
            fresh_ttl=FRESH_CATALOG,
            stale_ttl=STALE_CATALOG,
            now=now,
        )
        return {"operation": "sync_catalog", "items": len(bundles)}

    await _execute(context, _shikimori_adapter(context), work)


async def handle_shikimori_backfill(context: WorkerContext, job: Job) -> None:
    payload = _payload(job)
    order = str(payload.get("order") or "ranked").strip() or "ranked"
    page_from = max(1, clean_int(payload.get("page_from")) or 1)
    pages = max(1, min(20, clean_int(payload.get("pages")) or 3))

    async def work(adapter: ShikimoriAdapter, session: AsyncSession) -> WorkResult:
        now = utcnow()
        snapshots: list[RawSnapshotRecord] = []
        bundles = []
        for page in range(page_from, page_from + pages):
            result = await adapter.catalog(order=order, page=page, limit=50)
            snapshots.extend(result.snapshots)
            items = sh.list_items(result)
            for item in items:
                try:
                    bundle = sh.normalize_list_item(item)
                except InvalidPayloadError:
                    continue
                bundles.append(bundle)
            if len(items) < 50:
                if payload.get("bootstrap"):
                    await finish_backfill(session, context.source)
                break
        # Acquire shared identities in a consistent order only after all HTTP calls.
        for bundle in sorted(bundles, key=identity_order):
            await upsert_anime_bundle(session, bundle, now=now)
        await write_raw_snapshots(session, snapshots)
        return {"operation": "backfill", "items": len(bundles)}

    await _execute(context, _shikimori_adapter(context), work)


async def handle_shikimori_remote_search(context: WorkerContext, job: Job) -> None:
    payload = _payload(job)
    query = str(payload.get("query") or "").strip()
    if not query:
        raise InvalidPayloadError("remote_search requires non-empty 'query'")
    filters = payload.get("filters") if isinstance(payload.get("filters"), dict) else {}
    kind = str(filters.get("kind")).strip().lower() if filters.get("kind") else None
    status = str(filters.get("status")).strip().lower() if filters.get("status") else None
    year = clean_int(filters.get("year"))

    async def work(adapter: ShikimoriAdapter, session: AsyncSession) -> WorkResult:
        result = await adapter.search(query, kind=kind, status=status, year=year, limit=20)
        now = utcnow()
        matched = 0
        for item in sorted(sh.list_items(result), key=lambda item: str(item.get("id", ""))):
            try:
                bundle = sh.normalize_list_item(item)
            except InvalidPayloadError:
                continue
            if not sh.search_matches(bundle, kind=kind, status=status, year=year):
                continue
            await upsert_anime_bundle(session, bundle, now=now)
            matched += 1
        await write_raw_snapshots(session, result.snapshots)
        return {"operation": "remote_search", "items": matched}

    await _execute(context, _shikimori_adapter(context), work)


DEFAULT_HANDLERS: dict[str, dict[str, Callable[[WorkerContext, Job], Awaitable[None]]]] = {
    "aniliberty": {
        "sync_anime": handle_aniliberty_sync_anime,
        "sync_catalog": handle_aniliberty_sync_catalog,
        "sync_schedule": handle_aniliberty_sync_schedule,
        "sync_updates": handle_aniliberty_sync_updates,
        "sync_season": handle_aniliberty_sync_season,
        "remote_search": handle_aniliberty_remote_search,
        "backfill": handle_aniliberty_backfill,
    },
    "shikimori": {
        "sync_section": sync_section,
        "sync_anime": handle_shikimori_sync_anime,
        "sync_catalog": handle_shikimori_sync_catalog,
        "sync_schedule": handle_shikimori_sync_schedule,
        "sync_updates": handle_shikimori_sync_updates,
        "sync_season": handle_shikimori_sync_season,
        "remote_search": handle_shikimori_remote_search,
        "backfill": handle_shikimori_backfill,
    },
}


def register_default_handlers() -> None:
    """Register built-in jobs without overriding custom test handlers."""
    from app.ingestion.adapters.anime365 import sync_subtitles
    from app.ingestion.anilist_schedule import sync_schedule
    from app.ingestion.discovery import HOSTS, discover
    from app.ingestion.seasons import sync_season
    from app.workers.media import animego_job, kodik_job, resolve_links
    from app.workers.queue import SOURCE_JOB_KINDS

    for source in HOSTS:
        DEFAULT_HANDLERS[source] = {"remote_search": discover}
    for source in ("anilist", "jikan"):
        DEFAULT_HANDLERS[source]["sync_season"] = sync_season
    DEFAULT_HANDLERS["anilist"]["sync_schedule"] = sync_schedule
    DEFAULT_HANDLERS["jikan"]["sync_section"] = sync_section
    for source, handler in (("animego", animego_job), ("kodik", kodik_job)):
        DEFAULT_HANDLERS[source] = dict.fromkeys(SOURCE_JOB_KINDS[source], handler)
    DEFAULT_HANDLERS["links"] = {"resolve_stream": resolve_links, "sync_subtitles": sync_subtitles}
    from app.workers.registry import handlers_for

    for source, kinds in DEFAULT_HANDLERS.items():
        for kind, handler in kinds.items():
            if kind not in handlers_for(source):
                register(source, kind, handler)


__all__ = [
    "DEFAULT_HANDLERS",
    "handle_aniliberty_backfill",
    "handle_aniliberty_remote_search",
    "handle_aniliberty_sync_anime",
    "handle_aniliberty_sync_catalog",
    "handle_aniliberty_sync_schedule",
    "handle_aniliberty_sync_season",
    "handle_aniliberty_sync_updates",
    "handle_shikimori_backfill",
    "handle_shikimori_remote_search",
    "handle_shikimori_sync_anime",
    "handle_shikimori_sync_catalog",
    "handle_shikimori_sync_schedule",
    "handle_shikimori_sync_season",
    "handle_shikimori_sync_updates",
    "register_default_handlers",
]
