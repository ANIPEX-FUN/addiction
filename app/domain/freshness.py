from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ALL_SOURCES
from app.domain.models import DataFreshness

FreshnessState = Literal["fresh", "stale", "expired", "absent"]


def utcnow() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


@dataclass(frozen=True)
class FreshnessSnapshot:
    fetched_at: datetime
    fresh_until: datetime
    stale_until: datetime | None
    sources: tuple[str, ...] = ()
    last_error: str | None = None
    due_sources: tuple[str, ...] = ()


def combine_freshness(rows: Iterable[DataFreshness]) -> FreshnessSnapshot | None:
    """Агрегирует строки freshness по нескольким источникам.

    fetched_at — самый свежий, fresh_until/stale_until — самые консервативные
    (минимальные), чтобы ответ не считался свежим, если хотя бы один источник
    устарел.
    """
    rows = list(rows)
    if not rows:
        return None
    latest = max(rows, key=lambda row: ensure_utc(row.fetched_at))
    return FreshnessSnapshot(
        fetched_at=ensure_utc(latest.fetched_at),
        fresh_until=min(ensure_utc(row.fresh_until) for row in rows),
        stale_until=min(ensure_utc(row.stale_until) for row in rows),
        sources=tuple(sorted({row.source for row in rows})),
        last_error=latest.last_error,
    )


def assess_freshness(
    snapshot: FreshnessSnapshot | None,
    *,
    has_data: bool,
    now: datetime | None = None,
) -> FreshnessState:
    """Решает, что делать с запросом.

    - fresh: отдать 200 и не ставить refresh;
    - stale: отдать 200 и поставить refresh в фон;
    - expired: данные старше stale_until — 202 + job;
    - absent: данных нет — 202 + job (или 404, если источник подтвердил отсутствие).
    """
    if not has_data:
        return "absent"
    if snapshot is None:
        # Запись в каталоге есть, но метаданных свежести нет (например, после
        # ручного импорта). Считаем stale и просим воркер обновить.
        return "stale"
    current = ensure_utc(now) if now is not None else utcnow()
    if current < ensure_utc(snapshot.fresh_until):
        return "fresh"
    if snapshot.stale_until is None or current < ensure_utc(snapshot.stale_until):
        return "stale"
    return "expired"


async def get_freshness(
    session: AsyncSession,
    entity_type: str,
    entity_key: str,
    *,
    source: str | None = None,
    cadence: timedelta | None = None,
    archive: bool = False,
) -> FreshnessSnapshot | None:
    sources = {
        "season": ("shikimori", "aniliberty", "anilist", "jikan"),
        "schedule": (*ALL_SOURCES, "anilist"),
    }.get(entity_type, ALL_SOURCES)
    stmt = select(DataFreshness).where(
        DataFreshness.entity_type == entity_type,
        DataFreshness.entity_key == entity_key,
        DataFreshness.source.in_(sources),
    )
    if source is not None:
        stmt = stmt.where(DataFreshness.source == source)
    rows = (await session.scalars(stmt)).all()
    snapshot = combine_freshness(rows)
    if not snapshot or cadence is None:
        return snapshot
    # Re-evaluate on read so status changes and popularity changes apply
    # immediately even to records created under a previous policy.
    now = utcnow()
    deadlines = sorted((ensure_utc(row.fetched_at) + cadence, row.source) for row in rows)
    return replace(
        snapshot,
        fresh_until=deadlines[0][0],
        stale_until=None if archive else snapshot.stale_until,
        due_sources=tuple(name for deadline, name in deadlines if deadline <= now),
    )


def ttl_until(target: datetime, *, now: datetime | None = None, max_ttl_s: int = 60) -> int:
    """Сколько секунд можно держать ответ в Redis, не переживая fresh_until."""
    current = ensure_utc(now) if now is not None else utcnow()
    remaining = int((ensure_utc(target) - current).total_seconds())
    if remaining <= 0:
        return 0
    return max(1, min(remaining, max_ttl_s))
