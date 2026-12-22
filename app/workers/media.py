"""Source and link resolution jobs. All writes remain in the ingestion transaction."""

import asyncio
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import select, update

from app.core.metrics import KODIK_TOKEN_VALID
from app.domain.models import AnimeExternalId, Job, SourceState, Translation
from app.ingestion.adapters import animego as ag
from app.ingestion.adapters import kodik as ko
from app.ingestion.contracts import InvalidPayloadError, UpstreamHTTPError
from app.ingestion.mirror import (
    replace_schedule_entries,
    set_anime_freshness,
    set_freshness,
    upsert_anime_bundle,
    upsert_updates,
    write_raw_snapshots,
)
from app.workers.handlers import (
    _execute,
    _resolve_external_id,
    finish_backfill,
    handle_aniliberty_sync_anime,
    identity_order,
)
from app.workers.queue import enqueue


def options(ctx):
    return dict(settings=ctx.settings, session_factory=ctx.session_factory, transport=ctx.transport)


def query(job):
    value = str(job.payload.get("query") or "").strip()
    if not value:
        raise InvalidPayloadError("missing query")
    return value


async def persist(session, result, bundles, job, *, complete=False, cursor=None):
    now = result.fetched_at
    source = result.source
    await write_raw_snapshots(session, result.snapshots)
    pairs = []
    for bundle in sorted(bundles, key=identity_order):
        anime_id = await upsert_anime_bundle(session, bundle, now=now)
        if job.kind in ("sync_anime", "resolve_stream"):
            await set_anime_freshness(session, anime_id=anime_id, source=source, now=now)
        pairs.extend((anime_id, x) for x in (bundle.updates if job.kind == "sync_updates" else bundle.schedule_entries))
    if job.kind in ("sync_schedule", "sync_updates"):
        if job.kind == "sync_schedule":
            await replace_schedule_entries(session, source=source, entries=pairs, now=now)
        else:
            await upsert_updates(session, source=source, entries=pairs)
        await set_freshness(
            session,
            entity_type=job.kind.removeprefix("sync_"),
            entity_key="all",
            source=source,
            fresh_ttl=timedelta(minutes=15),
            stale_ttl=timedelta(hours=2),
            now=now,
        )
    if job.kind == "backfill" and job.payload.get("bootstrap"):
        if complete:
            await finish_backfill(session, source)
        elif cursor:
            await session.execute(
                update(Job).where(Job.id == job.id).values(payload={**job.payload, "next_cursor": cursor})
            )
    return {"operation": job.kind}


async def animego_job(ctx, job):
    async def work(adapter, session):
        complete = False
        if job.kind in ("sync_anime", "resolve_stream"):
            external = await _resolve_external_id(ctx, job)
            result = await adapter.fetch_anime(external, number=job.payload.get("number"))
            bundles = [await asyncio.to_thread(ag.detail, result.payload)]
        elif job.kind in ("sync_schedule", "sync_updates"):
            schedule = job.kind == "sync_schedule"
            result = await (adapter.schedule() if schedule else adapter.updates())
            rows = await asyncio.to_thread(ag.feed, result.payload, result.fetched_at, schedule)
            bundles = []
            for bundle, entry in rows:
                if schedule:
                    bundle.schedule_entries.append(entry)
                else:
                    bundle.updates.append(entry)
                bundles.append(bundle)
        else:
            result = await (
                adapter.search(query(job))
                if job.kind == "remote_search"
                else adapter.catalog(int(job.payload.get("page_from", 1)))
            )
            bundles = await asyncio.to_thread(ag.listing, result.payload)
            complete = not bundles or "/anime/__page__" not in result.payload
        return await persist(session, result, bundles, job, complete=complete)

    await _execute(ctx, ag.AnimeGoAdapter(**options(ctx)), work)


async def kodik_job(ctx, job):
    manager = ko.TokenManager(ctx.settings)

    async def work(adapter, session):
        cursor = None
        if job.kind in ("refresh_kodik_token", "validate_token"):
            result = await adapter.validate()
            manager.save(await session.get(SourceState, "kodik"), adapter.token, result.fetched_at)
            bundles = []
        else:
            detail = job.kind in ("sync_anime", "resolve_stream")
            if detail:
                external = await _resolve_external_id(ctx, job)
                result = await adapter.fetch_anime(external)
            elif job.kind == "sync_schedule":
                result = await adapter.schedule()
            elif job.kind == "remote_search":
                result = await adapter.search(query(job))
            else:
                result = await adapter.catalog(job.payload.get("cursor"))
                cursor = ko.next_cursor(result.payload)
            bundles = ko.normalize(result.payload, detail)
            if detail and not bundles:
                raise InvalidPayloadError("Kodik release not found")
        return await persist(session, result, bundles, job, cursor=cursor, complete=not cursor)

    try:
        async with ctx.session_factory() as session:
            token = manager.read(await session.get(SourceState, "kodik"))
        await _execute(ctx, ko.KodikAdapter(token, **options(ctx)), work)
    except (ko.TokenRejected, UpstreamHTTPError) as exc:
        if isinstance(exc, UpstreamHTTPError) and exc.status_code not in (401, 403):
            raise
        KODIK_TOKEN_VALID.set(0)
        async with ctx.session_factory.begin() as session:
            await session.execute(
                update(SourceState)
                .where(SourceState.source == "kodik")
                .values(token_checked_at=None, last_error="Kodik token missing or invalid")
            )
        raise


async def resolve_links(ctx, job):
    payload = job.payload
    anime_id = int(payload["anime_id"])
    source = payload.get("source")
    async with ctx.session_factory() as session:
        if payload.get("translation_id"):
            tr = await session.get(Translation, payload["translation_id"])
            if not tr or tr.anime_id != anime_id or (source and tr.source != source):
                raise InvalidPayloadError("translation does not belong to this anime/source")
            source = tr.source
        ids = {
            r.source: r.external_id
            for r in await session.scalars(select(AnimeExternalId).where(AnimeExternalId.anime_id == anime_id))
        }
        kodik = await session.get(SourceState, "kodik")
        if (
            (not source or source == "kodik")
            and kodik
            and kodik.enabled
            and kodik.token_checked_at
            and ("shikimori" in ids or "kodik" in ids)
        ):
            await enqueue(
                session, "resolve_stream", "kodik", {**payload, "external_id": ids.get("shikimori") or ids["kodik"]}
            )
            await session.commit()
            dispatched = True
        else:
            dispatched = False
    if payload.get("season", 1) == 1:
        for name, handler in (("aniliberty", handle_aniliberty_sync_anime), ("animego", animego_job)):
            if name in ids and (not source or name == source):
                await handler(
                    replace(ctx, source=name), Job(kind="resolve_stream", payload={**payload, "external_id": ids[name]})
                )
                dispatched = True
    if not dispatched:
        raise InvalidPayloadError("No eligible stream source for this episode")
