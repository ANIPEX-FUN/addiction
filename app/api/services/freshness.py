"""Freshness-логика API: fresh/stale/202, фоновые refresh-задачи, Redis-кэш."""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from fastapi import Request, Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.api.responses import api_response, payload_with_meta, route_label
from app.api.schemas.common import Meta
from app.core.config import Settings
from app.core.errors import AppError
from app.core.metrics import ADMISSION_TOTAL, PENDING_RESPONSES_TOTAL, STALE_SERVED_TOTAL
from app.core.redis import Cache
from app.domain.freshness import (
    FreshnessSnapshot,
    FreshnessState,
    ensure_utc,
    ttl_until,
    utcnow,
)
from app.domain.models import Job
from app.workers.queue import QueueFull, enqueue

logger = logging.getLogger("addiction.freshness")

JOB_URL_PREFIX = "/api/v2/jobs"


def make_meta(
    state: FreshnessState,
    snapshot: FreshnessSnapshot | None,
    *,
    job_id: int | None = None,
    refresh_queued: bool = False,
    sources: list[str] | None = None,
) -> Meta:
    if state == "fresh":
        freshness = "fresh"
        stale = False
    elif state == "stale":
        freshness = "stale"
        stale = True
    else:
        freshness = "missing"
        stale = False

    resolved_sources = list(snapshot.sources) if snapshot is not None else list(sources or [])
    return Meta(
        fetched_at=snapshot.fetched_at if snapshot is not None else None,
        fresh_until=snapshot.fresh_until if snapshot is not None else None,
        stale_until=snapshot.stale_until if snapshot is not None else None,
        stale=stale,
        freshness=freshness,  # type: ignore[arg-type]
        sources=resolved_sources,
        job_id=job_id,
        refresh_queued=refresh_queued,
    )


def local_meta(
    *,
    sources: list[str] | None = None,
    job_id: int | None = None,
    refresh_queued: bool = False,
) -> Meta:
    return Meta(
        freshness="local",
        sources=list(sources or []),
        job_id=job_id,
        refresh_queued=refresh_queued,
    )


async def enqueue_refresh(
    session: Any,
    *,
    kind: str,
    source: str,
    payload: dict[str, Any] | None = None,
    priority: int | None = None,
    backlog_limit: int | None = None,
) -> int:
    """Поставить задачу и закоммитить её до отправки ответа клиенту.

    get_session коммитит сессию уже после отправки ответа, поэтому для 202
    (и любого ответа с job_id) задачу нужно зафиксировать явно: иначе воркер
    может не увидеть её в момент, когда клиент уже получил Location и пошёл
    опрашивать /api/v2/jobs/{id}.
    """
    try:
        ref = await enqueue(session, kind, source, payload or {}, priority=priority, backlog_limit=backlog_limit)
        await session.commit()
    except QueueFull as exc:
        ADMISSION_TOTAL.labels("queue_shed").inc()
        raise AppError(429, "queue_full", "Section queue full", headers={"Retry-After": "30"}) from exc
    except SQLAlchemyError as exc:
        logger.exception(
            "enqueue_failed",
            extra={"event": "enqueue_failed", "source": source, "job_kind": kind, "error": str(exc)},
        )
        raise AppError(
            503,
            "queue_unavailable",
            "Refresh queue is temporarily unavailable, try again later",
            headers={"Retry-After": "5"},
        ) from exc
    return ref.id


async def try_enqueue_refresh(
    session: Any,
    *,
    kind: str,
    source: str,
    payload: dict[str, Any] | None = None,
    priority: int | None = None,
    max_queue_depth: int | None = None,
    max_attempts: int = 5,
) -> int | None:
    """Фоновая постановка задачи, которая не должна ломать успешный ответ.

    Используется для stale-ответов и поиска: если очередь недоступна, клиент
    всё равно получает данные, а ошибка только логируется. Savepoint не даёт
    упавшему INSERT отравить внешнюю транзакцию сессии. При успехе задача
    коммитится сразу, чтобы job_id из meta был виден воркерам немедленно.
    """
    committing = False
    try:
        async with session.begin_nested():
            if max_queue_depth is not None:
                full = await session.scalar(
                    select(Job.id)
                    .where(Job.source == source, Job.state == "queued")
                    .offset(max_queue_depth - 1)
                    .limit(1)
                )
                if full is not None:
                    ADMISSION_TOTAL.labels("queue_shed").inc()
                    return None
            ref = await enqueue(session, kind, source, payload or {}, priority=priority, max_attempts=max_attempts)
        committing = True
        await session.commit()
    except SQLAlchemyError as exc:
        logger.warning(
            "enqueue_failed_ignored",
            extra={"event": "enqueue_failed_ignored", "source": source, "job_kind": kind, "error": str(exc)},
        )
        # A failed INSERT already rolled back its savepoint. Rolling back
        # the outer read transaction would expire ORM objects still needed
        # for the stale response and trigger implicit async I/O.
        if committing or not session.is_active:
            try:
                await session.rollback()
            except SQLAlchemyError:
                pass
        return None
    return ref.id


def cache_ttl_for(
    state: FreshnessState,
    snapshot: FreshnessSnapshot | None,
    settings: Settings,
    *,
    now: datetime | None = None,
) -> int:
    current = ensure_utc(now) if now is not None else utcnow()
    if state == "fresh":
        if snapshot is not None:
            return ttl_until(snapshot.fresh_until, now=current, max_ttl_s=settings.cache_max_ttl_s)
        return min(15, settings.cache_max_ttl_s)
    if state == "stale":
        if snapshot is not None and snapshot.stale_until is not None:
            remaining = int((ensure_utc(snapshot.stale_until) - current).total_seconds())
            return max(1, min(10, remaining, settings.cache_max_ttl_s))
        return min(10, settings.cache_max_ttl_s)
    return 0


def get_cached(request: Request, cache: Cache, cached: Any) -> Response | None:
    """Возвращает ответ из Redis, если payload корректен и не помечен missing."""
    if not isinstance(cached, dict):
        return None
    raw_meta = cached.get("meta")
    if not isinstance(raw_meta, dict):
        return None
    try:
        meta = Meta.model_validate(raw_meta)
    except Exception:  # noqa: BLE001 - битый кэш трактуем как промах
        return None
    if meta.freshness not in ("fresh", "stale", "local"):
        return None
    now = utcnow()
    if meta.stale_until and ensure_utc(meta.stale_until) <= now:
        return None
    if meta.freshness == "fresh" and meta.fresh_until and ensure_utc(meta.fresh_until) <= now:
        return None
    response = api_response(request, cached, meta=meta)
    if remember := request.scope.get("remember_metadata"):
        remember(response)
    return response


async def cached_response(
    request: Request,
    cache: Cache,
    key: str,
    payload: dict[str, Any],
    meta: Meta,
    ttl_s: int,
    *,
    status_code: int = 200,
) -> Response:
    if ttl_s > 0 and status_code == 200:
        await cache.set_json(key, payload, ttl_s)
    return api_response(request, payload, meta=meta, status_code=status_code)


async def pending_response(
    request: Request,
    session: Any,
    *,
    kind: str,
    source: str,
    payload: dict[str, Any] | None = None,
    priority: int | None = None,
    snapshot: FreshnessSnapshot | None = None,
    job_id: int | None = None,
    route: str | None = None,
) -> Response:
    """202 Accepted с задачей на обновление/резолв и Location на /jobs/{id}."""
    if job_id is None:
        limit = request.app.state.settings.section_queue_limit if kind == "sync_section" else None
        job_id = await enqueue_refresh(
            session, kind=kind, source=source, payload=payload or {}, priority=priority, backlog_limit=limit
        )
    meta = Meta(
        fetched_at=snapshot.fetched_at if snapshot is not None else None,
        fresh_until=snapshot.fresh_until if snapshot is not None else None,
        stale_until=snapshot.stale_until if snapshot is not None else None,
        stale=False,
        freshness="missing",
        sources=list(snapshot.sources) if snapshot is not None else [],
        job_id=job_id,
        refresh_queued=True,
    )
    label = route or route_label(request) or "unknown"
    PENDING_RESPONSES_TOTAL.labels(route=label).inc()
    content = payload_with_meta({"status": "pending"}, meta)
    headers = {
        "Location": f"{JOB_URL_PREFIX}/{job_id}",
        "Retry-After": "10" if kind == "sync_section" else "2",
        "Cache-Control": "no-store",
    }
    return api_response(request, content, meta=meta, status_code=202, headers=headers)


async def share_miss(request: Request, cache: Cache, key: str, load) -> Response:
    """Share one in-flight read. Each caller needs independent ASGI headers."""
    leader = False

    async def fetch():
        nonlocal leader
        leader = True
        return await load()

    result = await cache.coalesce((key, request.method, request.headers.get("if-none-match")), fetch)
    if leader:
        return result
    headers = dict(result.headers)
    headers.pop("x-request-id", None)
    if result.status_code == 202:
        PENDING_RESPONSES_TOTAL.labels(route=route_label(request)).inc()
    elif headers.get("x-data-freshness") == "stale":
        STALE_SERVED_TOTAL.labels(route=route_label(request)).inc()
    return Response(content=result.body, status_code=result.status_code, headers=headers)
