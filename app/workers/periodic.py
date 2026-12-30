"""Periodic work for the advisory-lock leader. Cursors survive process restarts."""

import random
from datetime import timedelta

from sqlalchemy import String, and_, cast, or_, select

from app.domain.adaptive import periodic_interval
from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId, DataFreshness, Job, SourceState
from app.domain.season import current_season
from app.workers.queue import SOURCE_JOB_KINDS, enqueue, get_queue_stats


async def schedule_due(session, settings, due, now):
    year, season = current_season()
    current = utcnow()
    cadence = periodic_interval(current.date())
    tasks = [
        ("sync_schedule", {"scope": "schedule"}, settings.scheduler_schedule_interval_s),
        ("sync_updates", {"scope": "updates"}, settings.scheduler_updates_interval_s),
        ("sync_season", {"year": year, "season": season}, settings.scheduler_season_interval_s),
        ("sync_catalog", {}, settings.scheduler_catalog_interval_s),
        ("sync_catalog", {"references": True}, 86400),
    ]
    states = await session.scalars(
        select(SourceState).where(
            SourceState.enabled,
            SourceState.source.in_(
                [s for s, kinds in SOURCE_JOB_KINDS.items() if "sync_schedule" in kinds or "sync_season" in kinds]
            ),
        )
    )
    next_due = due.copy()
    for state in states:
        source = state.source
        if state.circuit_open_until and state.circuit_open_until > utcnow():
            continue
        if source == "kodik":
            if not state.token_checked_at and not state.last_error:
                continue
            if due.get("kodik_token", 0) <= now:
                age = (utcnow() - state.token_checked_at).total_seconds() if state.token_checked_at else None
                if age is None or age >= 3000:
                    await enqueue(session, "refresh_kodik_token", source)
                    age = 0
                next_due["kodik_token"] = now + random.uniform(3000, 3600) - age
            if not state.token_checked_at:
                continue
        for kind, payload, interval in tasks:
            if kind not in SOURCE_JOB_KINDS[source]:
                continue
            key = (source, kind, str(payload))
            if due.get(key, 0) <= now:
                await enqueue(session, kind, source, payload)
                next_due[key] = now + interval * random.uniform(1 - settings.scheduler_jitter_ratio, 1)
        if "backfill" not in SOURCE_JOB_KINDS[source] or due.get(source, 0) > now:
            continue
        next_due[source] = now + 15
        stats = (await get_queue_stats(session, sources=[source])).get(source)
        room = settings.scheduler_max_queue_depth - (stats.queued if stats else 0)
        if room <= 0:
            continue
        if not await session.get(DataFreshness, ("backfill", "all", source)):
            last = await session.scalar(
                select(Job.payload)
                .where(
                    Job.kind == "backfill",
                    Job.source == source,
                    Job.state == "done",
                    Job.payload["bootstrap"].as_boolean(),
                )
                .order_by(Job.id.desc())
                .limit(1)
            )
            await enqueue(
                session,
                "backfill",
                source,
                {
                    "bootstrap": True,
                    "pages": 1,
                    "page_from": last["page_from"] + 1 if last else 1,
                    **({"cursor": last["next_cursor"]} if last and last.get("next_cursor") else {}),
                },
                # Fetch the next page before the queue of individual background details.
                priority=85,
            )
            room -= 1
        ext = AnimeExternalId
        fresh = DataFreshness
        recent = (
            select(Job.id)
            .where(
                Job.source == source,
                Job.kind == "sync_anime",
                Job.payload["external_id"].astext == ext.external_id,
                or_(
                    Job.state.in_(("queued", "running")),
                    Job.updated_at > utcnow() - timedelta(minutes=15),
                    and_(Job.state == "failed", Job.updated_at > utcnow() - timedelta(days=1)),
                ),
            )
            .exists()
        )
        stmt = (
            select(ext)
            .join(Anime, Anime.id == ext.anime_id)
            .outerjoin(
                fresh,
                and_(
                    fresh.source == source, fresh.entity_type == "anime", fresh.entity_key == cast(ext.anime_id, String)
                ),
            )
            .where(
                ext.source == source,
                # Catalog bootstrap still fetches missing details once.
                or_(fresh.fetched_at.is_(None), fresh.fetched_at + cadence <= current),
                ~recent,
            )
            .order_by((fresh.fetched_at + cadence).asc().nulls_last(), ext.id)
            .limit(min(room, 8))
        )
        for item in await session.scalars(stmt):
            await enqueue(
                session,
                "sync_anime",
                source,
                {"anime_id": item.anime_id, "external_id": item.external_id, "id_type": item.id_type},
                priority=90,
            )
    return next_due
