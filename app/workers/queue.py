"""Очередь задач на PostgreSQL.

Задачи лежат в таблице jobs. Захват — FOR UPDATE SKIP LOCKED, дедупликация —
partial unique index по job_key среди активных (queued/running) задач.
"""

from __future__ import annotations

import hashlib
import logging
import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import orjson
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics import (
    JOB_DURATION_SECONDS,
    JOBS_ENQUEUED_TOTAL,
    JOBS_TOTAL,
    QUEUE_AGE_SECONDS,
    QUEUE_DEPTH,
)
from app.core.tracing import traceparent
from app.domain.freshness import ensure_utc, utcnow
from app.domain.models import Job, SourceState

logger = logging.getLogger("addiction.queue")

# Приоритет: меньшее число = важнее.
PRIORITY_USER = 20
PRIORITY_SCHEDULE = 50
PRIORITY_CATALOG = 80
PRIORITY_BACKFILL = 100

DEFAULT_PRIORITY: dict[str, int] = {
    "resolve_stream": PRIORITY_USER,
    "sync_subtitles": PRIORITY_USER,
    "sync_anime": PRIORITY_USER,
    "refresh_kodik_token": PRIORITY_USER,
    "validate_token": PRIORITY_USER,
    "sync_section": 25,
    "remote_search": 30,
    "sync_schedule": PRIORITY_SCHEDULE,
    "sync_updates": PRIORITY_SCHEDULE,
    "sync_season": PRIORITY_SCHEDULE,
    "sync_catalog": PRIORITY_CATALOG,
    "backfill": PRIORITY_BACKFILL,
}

SOURCE_JOB_KINDS: dict[str, frozenset[str]] = {
    "aniliberty": frozenset(
        {"sync_catalog", "sync_anime", "sync_schedule", "sync_updates", "sync_season", "remote_search", "backfill"}
    ),
    "shikimori": frozenset(
        {
            "sync_section",
            "sync_catalog",
            "sync_anime",
            "sync_schedule",
            "sync_updates",
            "sync_season",
            "remote_search",
            "backfill",
        }
    ),
    "animego": frozenset({"sync_updates", "sync_anime", "sync_schedule", "remote_search", "backfill"}),
    "kodik": frozenset(
        {
            "sync_anime",
            "sync_schedule",
            "remote_search",
            "resolve_stream",
            "validate_token",
            "refresh_kodik_token",
            "backfill",
        }
    ),
    "anilib": frozenset({"remote_search"}),
    "anilist": frozenset({"remote_search", "sync_schedule", "sync_season"}),
    "jikan": frozenset({"remote_search", "sync_section", "sync_season"}),
    "anixart": frozenset({"remote_search"}),
    "dreamcast": frozenset({"remote_search"}),
    "links": frozenset({"resolve_stream", "sync_subtitles"}),
}

ALLOWED_JOB_KINDS: frozenset[str] = frozenset().union(*SOURCE_JOB_KINDS.values())
WORKER_SOURCES: tuple[str, ...] = tuple(SOURCE_JOB_KINDS.keys())


@dataclass(frozen=True)
class JobRef:
    id: int
    state: str
    attempts: int


@dataclass(frozen=True)
class QueueStats:
    source: str
    queued: int
    running: int
    oldest_queued_at: datetime | None
    age_seconds: float | None


def validate_job(kind: str, source: str) -> None:
    if source not in SOURCE_JOB_KINDS:
        raise ValueError(f"Unknown job source: {source!r}")
    if kind not in SOURCE_JOB_KINDS[source]:
        raise ValueError(f"Job kind {kind!r} is not supported for source {source!r}")


def job_key_for(kind: str, source: str, payload: dict[str, Any] | None = None) -> str:
    canonical = orjson.dumps(payload or {}, option=orjson.OPT_SORT_KEYS)
    digest = hashlib.sha256(canonical).hexdigest()[:32]
    return f"{source}:{kind}:{digest}"


class QueueFull(Exception):
    """A new job would exceed the source's backlog budget."""


async def enqueue(
    session: AsyncSession,
    kind: str,
    source: str,
    payload: dict[str, Any] | None = None,
    *,
    priority: int | None = None,
    max_attempts: int = 5,
    not_before: datetime | None = None,
    job_key: str | None = None,
    backlog_limit: int | None = None,
) -> JobRef:
    """Ставит задачу в очередь с дедупликацией по активному job_key.

    Если активная задача с тем же ключом уже есть (queued/running), новая не
    создаётся: возвращается существующая, а приоритет при необходимости
    повышается. Завершённые (done/failed/dead) задачи не мешают создать новую.
    """
    payload = payload or {}
    validate_job(kind, source)

    resolved_priority = priority if priority is not None else DEFAULT_PRIORITY.get(kind, 100)
    if resolved_priority < 0 or resolved_priority > 32767:
        raise ValueError("priority must be between 0 and 32767")
    if max_attempts < 1 or max_attempts > 100:
        raise ValueError("max_attempts must be between 1 and 100")

    key = job_key or job_key_for(kind, source, payload)
    # Reuse a committed active job without contending for a row lock on
    # every stale read. Concurrent inserts and priority upgrades still use
    # the partial unique index below.
    if kind in ("sync_anime", "sync_section", "resolve_stream", "remote_search"):
        active = (
            await session.execute(
                select(Job.id, Job.state, Job.attempts).where(
                    Job.job_key == key, text("state IN ('queued', 'running')"), Job.priority <= resolved_priority
                )
            )
        ).one_or_none()
        if active:
            return JobRef(id=active.id, state=active.state, attempts=active.attempts)
    # Soft limit: concurrent writers may admit a small burst. Avoid a global
    # lock, and always allow polling an already accepted job above the limit.
    if backlog_limit is not None:
        full = await session.scalar(
            select(Job.id)
            .where(Job.source == source, Job.kind == kind, text("state = 'queued'"))
            .offset(backlog_limit - 1)
            .limit(1)
        )
        if full is not None:
            raise QueueFull
    now = utcnow()
    not_before_at = ensure_utc(not_before) if not_before is not None else now

    stmt = (
        pg_insert(Job)
        .values(
            job_key=key,
            traceparent=traceparent(),
            source=source,
            kind=kind,
            payload=payload,
            priority=resolved_priority,
            state="queued",
            attempts=0,
            max_attempts=max_attempts,
            not_before=not_before_at,
            created_at=now,
            updated_at=now,
        )
        .on_conflict_do_update(
            index_elements=[Job.job_key],
            # Предикат должен быть литеральным и дословно совпадать с предикатом
            # partial unique index uq_jobs_active_key: с bind-параметрами
            # PostgreSQL после перехода на generic plan не может выбрать этот
            # индекс арбитром ON CONFLICT.
            index_where=text("state IN ('queued', 'running')"),
            set_={
                "priority": func.least(Job.priority, resolved_priority),
                "updated_at": now,
            },
        )
        # NOTIFY is delivered at commit. Issue it in the insert so another
        # replica waiting on the unique index does not pay an extra round trip.
        .returning(Job.id, Job.state, Job.attempts, func.pg_notify("addiction_jobs", source))
    )
    row = (await session.execute(stmt)).one()
    JOBS_ENQUEUED_TOTAL.labels(kind=kind, priority=str(resolved_priority)).inc()
    return JobRef(id=int(row.id), state=str(row.state), attempts=int(row.attempts))


async def claim_job(
    session: AsyncSession,
    *,
    worker_id: str,
    sources: Sequence[str],
    now: datetime | None = None,
    kinds: Sequence[str] | None = None,
    prefer_sections: bool = False,
) -> Job | None:
    """Захватывает одну готовую задачу. Транзакцию коммитит вызывающий."""
    if not sources:
        return None
    current = ensure_utc(now) if now is not None else utcnow()
    stmt = (
        select(Job)
        .where(
            text("jobs.state = 'queued'"),
            Job.source.in_(tuple(sources)),
            Job.not_before <= current,
            # Do not spend the job's retry budget during a source cooldown.
            ~select(SourceState.source)
            .where(
                SourceState.source == Job.source, (~SourceState.enabled) | (SourceState.circuit_open_until > current)
            )
            .exists(),
        )
        .order_by(Job.priority, Job.not_before, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if kinds:
        stmt = stmt.where(Job.kind.in_(tuple(kinds)))
    job = None
    if prefer_sections:
        job = await session.scalar(stmt.where(Job.kind == "sync_section"))
    if job is None:
        job = await session.scalar(stmt)
    if job is None:
        return None
    job.state = "running"
    job.locked_by = worker_id
    job.locked_at = current
    job.attempts = int(job.attempts or 0) + 1
    job.updated_at = current
    await session.flush()
    return job


async def mark_done(session: AsyncSession, job: Job, *, now: datetime | None = None) -> Job:
    current = ensure_utc(now) if now is not None else utcnow()
    started = ensure_utc(job.locked_at) if job.locked_at is not None else current
    job.state = "done"
    job.locked_by = None
    job.locked_at = None
    job.last_error = None
    job.updated_at = current
    await session.flush()
    JOBS_TOTAL.labels(source=job.source, kind=job.kind, state="done").inc()
    JOB_DURATION_SECONDS.labels(source=job.source, kind=job.kind).observe(max(0.0, (current - started).total_seconds()))
    return job


async def mark_failed(
    session: AsyncSession,
    job: Job,
    error: str,
    *,
    retryable: bool = True,
    now: datetime | None = None,
    base_backoff_s: float = 2.0,
    max_backoff_s: float = 300.0,
) -> Job:
    """Фиксирует ошибку: retry с backoff+jitter, либо failed/dead."""
    current = ensure_utc(now) if now is not None else utcnow()
    started = ensure_utc(job.locked_at) if job.locked_at is not None else current
    message = (error or "unknown error")[:2000]
    job.last_error = message
    job.locked_by = None
    job.locked_at = None
    job.updated_at = current

    if not retryable:
        job.state = "failed"
    elif int(job.attempts or 0) >= int(job.max_attempts or 1):
        job.state = "dead"
    else:
        delay = min(max_backoff_s, base_backoff_s * (2 ** max(0, int(job.attempts) - 1)))
        delay += random.uniform(0, min(delay * 0.25, 5.0))
        job.state = "queued"
        job.not_before = current + timedelta(seconds=delay)

    await session.flush()
    JOBS_TOTAL.labels(source=job.source, kind=job.kind, state=job.state).inc()
    JOB_DURATION_SECONDS.labels(source=job.source, kind=job.kind).observe(max(0.0, (current - started).total_seconds()))
    return job


async def recover_stuck_jobs(
    session: AsyncSession,
    *,
    stalled_after_s: float = 120.0,
    now: datetime | None = None,
    limit: int = 100,
) -> int:
    """Возвращает в очередь задачи, зависшие в running у упавшего воркера."""
    current = ensure_utc(now) if now is not None else utcnow()
    cutoff = current - timedelta(seconds=stalled_after_s)
    stmt = (
        select(Job)
        .where(Job.state == "running", Job.locked_at.is_not(None), Job.locked_at < cutoff)
        .order_by(Job.locked_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    jobs = (await session.scalars(stmt)).all()
    recovered = 0
    for job in jobs:
        if int(job.attempts or 0) >= int(job.max_attempts or 1):
            job.state = "dead"
        else:
            job.state = "queued"
            job.not_before = current
        job.locked_by = None
        job.locked_at = None
        job.last_error = "worker_lost: job lock expired"
        job.updated_at = current
        JOBS_TOTAL.labels(source=job.source, kind=job.kind, state=job.state).inc()
        recovered += 1
    if recovered:
        await session.flush()
    return recovered


async def get_queue_stats(
    session: AsyncSession,
    *,
    sources: Iterable[str] | None = None,
    now: datetime | None = None,
) -> dict[str, QueueStats]:
    current = ensure_utc(now) if now is not None else utcnow()
    stmt = select(
        Job.source.label("source"),
        func.count().filter(Job.state == "queued").label("queued"),
        func.count().filter(Job.state == "running").label("running"),
        func.min(Job.created_at).filter(Job.state == "queued").label("oldest_queued_at"),
    ).group_by(Job.source)
    if sources is not None:
        stmt = stmt.where(Job.source.in_(tuple(sources)))
    rows = (await session.execute(stmt)).all()
    result: dict[str, QueueStats] = {}
    for row in rows:
        oldest = ensure_utc(row.oldest_queued_at) if row.oldest_queued_at is not None else None
        age = max(0.0, (current - oldest).total_seconds()) if oldest is not None else None
        result[row.source] = QueueStats(
            source=row.source,
            queued=int(row.queued or 0),
            running=int(row.running or 0),
            oldest_queued_at=oldest,
            age_seconds=age,
        )
    return result


async def refresh_queue_metrics(
    session: AsyncSession,
    *,
    sources: Iterable[str] | None = None,
) -> dict[str, QueueStats]:
    """Обновляет gauge queue_depth/queue_age_seconds для перечисленных источников."""
    source_list = list(sources) if sources is not None else None
    stats = await get_queue_stats(session, sources=source_list)
    tracked = source_list if source_list is not None else sorted(set(stats.keys()) | set(WORKER_SOURCES))
    for source in tracked:
        item = stats.get(source)
        QUEUE_DEPTH.labels(source=source).set(item.queued if item else 0)
        QUEUE_AGE_SECONDS.labels(source=source).set(item.age_seconds if item and item.age_seconds else 0.0)
    return stats


async def find_job(session: AsyncSession, job_id: int) -> Job | None:
    return await session.get(Job, job_id)


async def requeue_stale_running(session: AsyncSession) -> int:
    """Совместимый алиас для recovery-джобы scheduler."""
    return await recover_stuck_jobs(session)


__all__ = [
    "ALLOWED_JOB_KINDS",
    "DEFAULT_PRIORITY",
    "JobRef",
    "PRIORITY_BACKFILL",
    "PRIORITY_CATALOG",
    "PRIORITY_SCHEDULE",
    "PRIORITY_USER",
    "QueueStats",
    "SOURCE_JOB_KINDS",
    "WORKER_SOURCES",
    "claim_job",
    "enqueue",
    "find_job",
    "get_queue_stats",
    "job_key_for",
    "mark_done",
    "mark_failed",
    "recover_stuck_jobs",
    "refresh_queue_metrics",
    "requeue_stale_running",
    "validate_job",
]
