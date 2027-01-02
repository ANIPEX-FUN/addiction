from __future__ import annotations

import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.metrics import REGISTRY
from app.domain.freshness import utcnow
from app.domain.models import Job
from app.workers.main import run_worker
from app.workers.queue import claim_job, enqueue
from app.workers.registry import clear_handlers, register_handler
from app.workers.scheduler import SCHEDULER_LOCK_KEY, run_scheduler


async def _wait_for(predicate, *, timeout: float = 8.0, interval: float = 0.05):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        value = await predicate()
        if value:
            return value
        if loop.time() > deadline:
            raise AssertionError("condition was not met in time")
        await asyncio.sleep(interval)


async def _job(factory, job_id: int) -> Job | None:
    async with factory() as session:
        return await session.get(Job, job_id)


async def test_worker_runs_handler_marks_done_and_failures(app):
    factory = app.state.session_factory
    settings = app.state.settings
    clear_handlers()
    called: list[tuple[str, dict, str]] = []

    @register_handler("links", "resolve_stream")
    async def handle_resolve(context, job):
        called.append((context.source, dict(job.payload), context.worker_id))

    try:
        async with factory() as session:
            ref = await enqueue(
                session,
                "resolve_stream",
                "links",
                {"anime_id": 1, "season": 1, "number": 1},
                priority=10,
            )
            await session.commit()

        stop = asyncio.Event()
        worker = asyncio.create_task(
            run_worker("links", settings=settings, metrics_port=0, stop_event=stop, install_signals=False)
        )
        try:
            await _wait_for(
                lambda: _state_is(factory, ref.id, "done")
            )
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=5)

        assert len(called) == 1
        assert called[0][0] == "links"
        assert called[0][1] == {"anime_id": 1, "season": 1, "number": 1}
        assert called[0][2].startswith("links-")
        done = await _job(factory, ref.id)
        assert done is not None
        assert done.state == "done"
        assert done.attempts == 1
        assert done.locked_by is None
        assert REGISTRY.get_sample_value("worker_up", {"source": "links"}) == 0.0
        # The override replaces resolve_stream and leaves sync_subtitles registered.
        assert REGISTRY.get_sample_value("worker_registered_handlers", {"source": "links"}) == 2.0

        # Non-retryable ошибка handler'а → failed.
        class _PermanentError(RuntimeError):
            retryable = False

        @register_handler("shikimori", "sync_anime")
        async def handle_permanent(context, job):
            raise _PermanentError("unsupported payload")

        async with factory() as session:
            perm = await enqueue(
                session, "sync_anime", "shikimori", {"anime_id": 111}, priority=10
            )
            await session.commit()

        stop = asyncio.Event()
        worker = asyncio.create_task(
            run_worker(
                "shikimori", settings=settings, metrics_port=0, stop_event=stop, install_signals=False
            )
        )
        try:
            await _wait_for(lambda: _state_is(factory, perm.id, "failed"))
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=5)

        failed = await _job(factory, perm.id)
        assert failed is not None
        assert failed.state == "failed"
        assert failed.attempts == 1
        assert "_PermanentError" in (failed.last_error or "")
        assert "unsupported payload" in (failed.last_error or "")

        # Retryable ошибка → queued с backoff и not_before в будущем.
        clear_handlers()

        @register_handler("shikimori", "sync_anime")
        async def handle_retryable(context, job):
            raise ValueError("temporary upstream failure")

        async with factory() as session:
            retry_ref = await enqueue(
                session, "sync_anime", "shikimori", {"anime_id": 222}, priority=10
            )
            await session.commit()

        stop = asyncio.Event()
        worker = asyncio.create_task(
            run_worker(
                "shikimori", settings=settings, metrics_port=0, stop_event=stop, install_signals=False
            )
        )
        try:
            await _wait_for(lambda: _retried(factory, retry_ref.id))
        finally:
            stop.set()
            await asyncio.wait_for(worker, timeout=5)

        retried = await _job(factory, retry_ref.id)
        assert retried is not None
        assert retried.state == "queued"
        assert retried.attempts == 1
        assert retried.locked_by is None
        assert retried.last_error is not None
        assert "temporary upstream failure" in retried.last_error
        assert retried.not_before > utcnow()
    finally:
        clear_handlers()


async def _state_is(factory, job_id: int, expected: str) -> bool:
    job = await _job(factory, job_id)
    return job is not None and job.state == expected


async def _retried(factory, job_id: int) -> bool:
    job = await _job(factory, job_id)
    return (
        job is not None
        and job.state == "queued"
        and job.attempts == 1
        and job.last_error is not None
        and "temporary upstream failure" in job.last_error
    )


async def test_worker_without_handlers_does_not_claim_jobs(app,monkeypatch):
    monkeypatch.setattr("app.workers.handlers.register_default_handlers",lambda: None)
    factory = app.state.session_factory
    settings = app.state.settings
    clear_handlers()
    async with factory() as session:
        ref = await enqueue(session, "sync_anime", "animego", {"anime_id": 333})
        await session.commit()

    stop = asyncio.Event()
    worker = asyncio.create_task(
        run_worker("animego", settings=settings, metrics_port=0, stop_event=stop, install_signals=False)
    )
    try:
        await asyncio.sleep(0.7)
        assert not worker.done()
        assert not worker.cancelled()
        job = await _job(factory, ref.id)
        assert job is not None
        assert job.state == "queued"
        assert job.attempts == 0
        assert REGISTRY.get_sample_value("worker_registered_handlers", {"source": "animego"}) == 0.0
    finally:
        stop.set()
        await asyncio.wait_for(worker, timeout=5)
    assert REGISTRY.get_sample_value("worker_up", {"source": "animego"}) == 0.0


async def test_scheduler_single_leader_recovers_jobs_and_releases_lock(app, test_db_url):
    factory = app.state.session_factory
    settings = app.state.settings

    async with factory() as session:
        stuck = await enqueue(
            session, "sync_anime", "shikimori", {"anime_id": 777}, priority=10, max_attempts=3
        )
        await session.commit()
    async with factory() as session:
        claimed = await claim_job(session, worker_id="dead-worker", sources=["shikimori"])
        await session.commit()
    assert claimed is not None and claimed.id == stuck.id

    probe_engine = create_async_engine(test_db_url, poolclass=NullPool)

    async def try_acquire_probe() -> bool:
        async with probe_engine.connect() as conn:
            acquired = bool(
                await conn.scalar(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY}
                )
            )
            if acquired:
                await conn.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEDULER_LOCK_KEY}
                )
            return acquired

    stop1 = asyncio.Event()
    scheduler1 = asyncio.create_task(
        run_scheduler(
            settings=settings,
            metrics_port=0,
            stop_event=stop1,
            install_signals=False,
            stalled_after_s=0.0,
            recovery_interval_s=0.05,
        )
    )
    stop2 = asyncio.Event()
    scheduler2: asyncio.Task | None = None
    try:
        await _wait_for(_lock_is_held(probe_engine), timeout=8.0)
        assert not scheduler1.done()

        # Scheduler поднял зависшую задачу из running в queued.
        await _wait_for(_recovered(factory, stuck.id), timeout=8.0)
        recovered_job = await _job(factory, stuck.id)
        assert recovered_job is not None
        assert recovered_job.state == "queued"
        assert recovered_job.locked_by is None
        assert recovered_job.last_error == "worker_lost: job lock expired"

        # Второй экземпляр остаётся в standby и не мешает лидеру.
        scheduler2 = asyncio.create_task(
            run_scheduler(
                settings=settings,
                metrics_port=0,
                stop_event=stop2,
                install_signals=False,
                stalled_after_s=0.0,
                recovery_interval_s=0.05,
            )
        )
        await asyncio.sleep(0.4)
        assert not scheduler2.done()
        assert not scheduler2.cancelled()
        assert await try_acquire_probe() is False
    finally:
        stop2.set()
        if scheduler2 is not None:
            await asyncio.wait_for(scheduler2, timeout=5)
        stop1.set()
        await asyncio.wait_for(scheduler1, timeout=5)

    assert await try_acquire_probe() is True
    assert REGISTRY.get_sample_value("scheduler_leader") == 0.0
    await probe_engine.dispose()


def _lock_is_held(probe_engine):
    async def _check() -> bool:
        async with probe_engine.connect() as conn:
            acquired = bool(
                await conn.scalar(
                    text("SELECT pg_try_advisory_lock(:key)"), {"key": SCHEDULER_LOCK_KEY}
                )
            )
            if acquired:
                await conn.execute(
                    text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEDULER_LOCK_KEY}
                )
            return not acquired

    return _check


def _recovered(factory, job_id: int):
    async def _check() -> bool:
        job = await _job(factory, job_id)
        return job is not None and job.state == "queued" and job.locked_by is None

    return _check
