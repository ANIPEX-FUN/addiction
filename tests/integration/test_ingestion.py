import asyncio
import json
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select, update

from app.core.metrics import REGISTRY
from app.domain.freshness import utcnow
from app.domain.models import (
    DataFreshness,
    Episode,
    Job,
    RawSnapshot,
    ScheduleEntry,
    SourceState,
    Translation,
    UpdateEntry,
)
from app.ingestion.contracts import CircuitOpenError, UpstreamHTTPError
from app.ingestion.resilience import reset_runtimes
from app.workers.handlers import DEFAULT_HANDLERS
from app.workers.main import listen_jobs
from app.workers.periodic import schedule_due
from app.workers.queue import enqueue
from app.workers.registry import WorkerContext


@pytest.mark.parametrize("source,prefix,external", [("aniliberty", "al", "10329"), ("shikimori", "sh", "52991")])
async def test_sync_contract(app, source, prefix, external, client):
    reset_runtimes()
    factory = app.state.session_factory
    async with factory.begin() as session:
        await session.execute(update(SourceState).values(rate_limit_rps=100, burst=100))
    requests = []

    def respond(request):
        requests.append(request)
        path = request.url.path
        if "catalog" in path and kind == "sync_season":
            assert json.loads(request.content)["f"]["years"] == {"from_year": 2026, "to_year": 2026}
        if prefix == "sh" and kind == "sync_season":
            assert request.url.params["season"] == "fall_2026"
        name = {
            "sync_anime": ("release" if prefix == "al" else "52991"),
            "sync_updates": ("latest" if prefix == "al" else "upd2"),
            "sync_season": "season",
            "remote_search": "search",
            "sync_schedule": path.split("/")[-1],
        }.get(kind, "catalog" if prefix == "al" else "upd2")
        return httpx.Response(200, content=(Path("tests/fixtures") / f"{prefix}_{name}.json").read_bytes())

    ctx = WorkerContext(app.state.settings, source, "test", app.state.engine, factory, httpx.MockTransport(respond))
    for kind in [
        "sync_anime",
        "sync_schedule",
        "sync_updates",
        "sync_season",
        "sync_catalog",
        "remote_search",
        "backfill",
    ]:
        payload = dict(
            external_id=external, year=2026, season="autumn", pages=1, recent_pages=1, popular_pages=0, query="item"
        )
        await DEFAULT_HANDLERS[source][kind](ctx, Job(kind=kind, source=source, payload=payload))
        assert REGISTRY.get_sample_value("sync_last_success_timestamp", {"source": source, "operation": kind}) > 0
    async with factory() as session:
        snaps = (await session.scalars(select(RawSnapshot))).all()
        assert len(snaps) == len(requests)
        assert all(
            s.payload_bytes and s.params_hash and len(s.content_hash) == 64 and s.http_status == 200 for s in snaps
        )
        assert (await session.get(SourceState, source)).last_success_at
        for entity, key in [
            ("anime", "1"),
            ("episodes", "1"),
            ("translations", "1"),
            ("updates", "all"),
            ("schedule", "all"),
            ("season", "2026:autumn"),
        ]:
            row = await session.get(DataFreshness, (entity, key, source))
            assert row.fetched_at < row.fresh_until < row.stale_until
        for table in (Episode, ScheduleEntry, UpdateEntry):
            assert await session.scalar(select(func.count()).select_from(table)) > 0
        assert await session.scalar(select(func.count()).select_from(Translation)) == int(prefix == "al")
    for route in ("anime/1", "anime/1/episodes", "anime/1/translations", "schedule", "updates"):
        assert (await client.get("/api/v2/" + route)).status_code == 200


async def test_breaker_probe(app):
    reset_runtimes()
    factory = app.state.session_factory
    settings = app.state.settings.model_copy(
        update={"upstream_breaker_failures": 1, "upstream_max_attempts": 2, "upstream_retry_base_delay_s": 0}
    )
    calls = []

    def fail(request):
        calls.append(request)
        return httpx.Response(503)

    ctx = WorkerContext(settings, "aniliberty", "test", app.state.engine, factory, httpx.MockTransport(fail))

    async def attempt():
        await DEFAULT_HANDLERS[ctx.source]["sync_anime"](ctx, Job(payload={"external_id": "1"}))

    with pytest.raises(UpstreamHTTPError):
        await attempt()
    with pytest.raises(CircuitOpenError):
        await attempt()
    assert len(calls) == 2
    async with factory.begin() as session:
        assert not await session.scalar(select(RawSnapshot))
        state = await session.get(SourceState, ctx.source)
        assert state.last_error and not state.last_success_at
        state.circuit_open_until = utcnow() - timedelta(seconds=1)
    errors = await asyncio.gather(attempt(), attempt(), return_exceptions=True)
    assert len(calls) == 3 and any(isinstance(e, CircuitOpenError) for e in errors)
    reset_runtimes()


async def test_scheduler_and_transactional_notification(app):
    factory = app.state.session_factory
    wake = asyncio.Event()
    listener = asyncio.create_task(listen_jobs(app.state.settings, "shikimori", wake))
    try:
        await asyncio.wait_for(wake.wait(), 3)
        wake.clear()
        async with factory.begin() as session:
            await enqueue(session, "sync_anime", "shikimori", {"anime_id": 1})
            assert not wake.is_set()
        await asyncio.wait_for(wake.wait(), 2)
        settings = app.state.settings.model_copy(update={"scheduler_max_queue_depth": 1})
        async with factory.begin() as session:
            due = await schedule_due(session, settings, {}, 100)
            assert not await session.scalar(select(Job).where(Job.kind == "backfill"))
            assert 610 <= due[("shikimori", "sync_schedule", str({"scope": "schedule"}))] <= 700
            assert due == await schedule_due(session, settings, due, 101)
    finally:
        listener.cancel()
        await asyncio.gather(listener, return_exceptions=True)


async def test_cross_source_merge_and_failed_card_cooldown(app):
    from app.ingestion.adapters import aniliberty as al
    from app.ingestion.adapters import shikimori as sh
    from app.ingestion.mirror import upsert_anime_bundle

    factory = app.state.session_factory
    release = json.loads(Path("tests/fixtures/al_release.json").read_bytes())
    async with factory.begin() as session:
        anime_id = await upsert_anime_bundle(
            session, al.normalize_release(release, with_episodes=True, with_translations=True)
        )
        card = sh.normalize_anime(dict(id=61014, episodes=11, episodes_aired=0))
        assert await upsert_anime_bundle(session, card) == anime_id
        await upsert_anime_bundle(session, al.normalize_release(release))
        episode = await session.scalar(select(Episode).where(Episode.number == 1))
        assert episode.title == "ITEM" and episode.is_released
        assert await session.scalar(select(Translation.name)) == "AniLiberty"
        ref = await enqueue(session, "sync_anime", "shikimori", {"external_id": "61014"})
        await session.execute(
            update(Job).where(Job.id == ref.id).values(state="failed", updated_at=utcnow() - timedelta(hours=2))
        )
        await schedule_due(session, app.state.settings, {}, 1)
        assert not await session.scalar(
            select(Job).where(Job.source == "shikimori", Job.kind == "sync_anime", Job.state == "queued")
        )


async def test_ingestion_rolls_back_after_snapshot(app, monkeypatch):
    import app.workers.handlers as handlers
    from app.domain.models import Anime

    factory = app.state.session_factory

    async def fail(*args, **kwargs):
        raise RuntimeError("failure after snapshot")

    monkeypatch.setattr(handlers, "mark_source_success", fail)

    def respond(request):
        return httpx.Response(200, content=Path("tests/fixtures/sh_52991.json").read_bytes())

    ctx = WorkerContext(
        app.state.settings, "shikimori", "test", app.state.engine, factory, httpx.MockTransport(respond)
    )
    with pytest.raises(RuntimeError, match="after snapshot"):
        await handlers.handle_shikimori_sync_anime(ctx, Job(payload={"external_id": "52991"}))
    async with factory() as session:
        for model in (RawSnapshot, DataFreshness, Anime, Episode):
            assert not await session.scalar(select(model))
        assert not (await session.get(SourceState, "shikimori")).last_success_at


async def test_hot_metadata_cache_expiry_and_replacement(app):
    cache = app.state.cache
    if not cache.enabled:
        pytest.skip("Redis disabled")
    key = "anime:999"
    await cache.set_json(key, {"id": 1}, 30)
    for _ in range(3):
        assert await cache.get_json(key) == {"id": 1}
    assert cache._hot[key][1]
    await cache.set_json(key, {"id": 2}, 30)
    assert await cache.get_json(key) == {"id": 2}
    await cache.set_json("streams:1", {"id": 2}, 30)
    for _ in range(3):
        await cache.get_json("streams:1")
    assert "streams:1" not in cache._hot


async def test_cooldown_does_not_exhaust_queue_attempts(app):
    from app.workers.queue import claim_job

    factory = app.state.session_factory
    async with factory.begin() as session:
        source = "aniliberty"
        now = utcnow()
        await session.execute(
            update(SourceState)
            .where(SourceState.source == source)
            .values(circuit_open_until=now + timedelta(seconds=60))
        )
        await enqueue(session, "sync_updates", source)
        assert await claim_job(session, worker_id="fixture", sources=[source]) is None
        job = await claim_job(session, worker_id="fixture", sources=[source], now=now + timedelta(seconds=61))
        assert job.attempts == 1
