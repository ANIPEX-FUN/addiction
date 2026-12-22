from __future__ import annotations

from datetime import timedelta

from sqlalchemy import select, update

from app.core.metrics import REGISTRY
from app.domain.freshness import utcnow
from app.domain.models import Job
from app.workers.queue import (
    WORKER_SOURCES,
    claim_job,
    enqueue,
    find_job,
    get_queue_stats,
    mark_done,
    mark_failed,
    recover_stuck_jobs,
    refresh_queue_metrics,
    requeue_stale_running,
)


async def _get_job(factory, job_id: int) -> Job:
    async with factory() as session:
        job = await find_job(session, job_id)
        assert job is not None
        return job


async def _all_jobs(factory) -> list[Job]:
    async with factory() as session:
        return list((await session.scalars(select(Job).order_by(Job.id))).all())


async def test_enqueue_dedupe_priority_and_claim_order(app):
    factory = app.state.session_factory

    async with factory() as session:
        ref_a = await enqueue(
            session, "sync_anime", "shikimori", {"anime_id": 1}, priority=50
        )
        await session.commit()
    async with factory() as session:
        same = await enqueue(
            session, "sync_anime", "shikimori", {"anime_id": 1}, priority=60
        )
        await session.commit()
    assert same.id == ref_a.id
    assert same.state == "queued"

    async with factory() as session:
        raised = await enqueue(
            session, "sync_anime", "shikimori", {"anime_id": 1}, priority=30
        )
        await session.commit()
    assert raised.id == ref_a.id

    async with factory() as session:
        ref_b = await enqueue(
            session, "resolve_stream", "links", {"anime_id": 1, "season": 1, "number": 1}
        )
        ref_c = await enqueue(session, "sync_catalog", "shikimori", {"scope": "catalog"})
        await session.commit()
    assert ref_b.id != ref_a.id
    assert ref_c.id != ref_a.id

    async with factory() as session:
        job = await find_job(session, ref_a.id)
        assert job is not None
        assert job.priority == 30
        assert job.payload == {"anime_id": 1}
        assert job.state == "queued"
        assert job.attempts == 0

    # Порядок захвата: priority 20 (resolve_stream) → 30 (sync_anime) → 80 (sync_catalog).
    async with factory() as session:
        first = await claim_job(session, worker_id="w1", sources=["shikimori", "links"])
        await session.commit()
    assert first is not None
    assert first.id == ref_b.id
    assert first.state == "running"
    assert first.locked_by == "w1"
    assert first.locked_at is not None
    assert first.attempts == 1

    # Задача в running всё ещё дедуплицирует повторный enqueue.
    async with factory() as session:
        duplicate_running = await enqueue(
            session, "resolve_stream", "links", {"anime_id": 1, "season": 1, "number": 1}
        )
        await session.commit()
    assert duplicate_running.id == ref_b.id
    assert duplicate_running.state == "running"
    assert duplicate_running.attempts == 1

    async with factory() as session:
        second = await claim_job(
            session, worker_id="w1", sources=["shikimori"], kinds=("sync_catalog",)
        )
        await session.commit()
    assert second is not None
    assert second.id == ref_c.id

    async with factory() as session:
        third = await claim_job(session, worker_id="w1", sources=["shikimori"])
        await session.commit()
    assert third is not None
    assert third.id == ref_a.id

    async with factory() as session:
        none_left = await claim_job(session, worker_id="w1", sources=["shikimori", "links"])
        await session.commit()
    assert none_left is None

    active = [j for j in await _all_jobs(factory) if j.state in ("queued", "running")]
    assert len(active) == 3


async def test_mark_done_retry_backoff_dead_and_failed(app):
    factory = app.state.session_factory

    async with factory() as session:
        ref = await enqueue(
            session, "sync_anime", "shikimori", {"anime_id": 1}, max_attempts=2, priority=10
        )
        await session.commit()
    job_id = ref.id
    now = utcnow() + timedelta(seconds=1)

    async with factory() as session:
        job = await claim_job(session, worker_id="w1", sources=["shikimori"], now=now)
        assert job is not None and job.id == job_id
        assert job.attempts == 1
        await mark_done(session, job, now=now + timedelta(seconds=1))
        await session.commit()

    done = await _get_job(factory, job_id)
    assert done.state == "done"
    assert done.locked_by is None
    assert done.locked_at is None
    assert done.last_error is None
    assert done.attempts == 1

    # Завершённая задача не мешает поставить ту же работу заново.
    async with factory() as session:
        again = await enqueue(
            session, "sync_anime", "shikimori", {"anime_id": 1}, max_attempts=2
        )
        await session.commit()
    assert again.id != job_id
    retry_job_id = again.id

    t1 = utcnow() + timedelta(seconds=10)
    async with factory() as session:
        job = await claim_job(session, worker_id="w1", sources=["shikimori"], now=t1)
        assert job is not None and job.id == retry_job_id
        await mark_failed(
            session, job, "temporary boom", retryable=True, now=t1, base_backoff_s=10.0
        )
        await session.commit()

    failed_once = await _get_job(factory, retry_job_id)
    assert failed_once.state == "queued"
    assert failed_once.attempts == 1
    assert failed_once.locked_by is None
    assert failed_once.locked_at is None
    assert failed_once.last_error == "temporary boom"
    assert failed_once.not_before > t1
    assert failed_once.not_before <= t1 + timedelta(seconds=13)

    # До not_before задача не захватывается.
    async with factory() as session:
        too_early = await claim_job(session, worker_id="w2", sources=["shikimori"], now=t1)
        await session.commit()
    assert too_early is None

    t2 = failed_once.not_before + timedelta(seconds=1)
    async with factory() as session:
        job = await claim_job(session, worker_id="w2", sources=["shikimori"], now=t2)
        assert job is not None and job.id == retry_job_id
        assert job.attempts == 2
        assert job.locked_by == "w2"
        await mark_failed(session, job, "second boom", retryable=True, now=t2)
        await session.commit()

    dead = await _get_job(factory, retry_job_id)
    assert dead.state == "dead"
    assert dead.attempts == 2
    assert dead.last_error == "second boom"
    assert REGISTRY.get_sample_value(
        "jobs_total", {"source": "shikimori", "kind": "sync_anime", "state": "dead"}
    ) >= 1.0

    # Не-ретраибельная ошибка → failed.
    async with factory() as session:
        permanent_ref = await enqueue(
            session, "resolve_stream", "links", {"anime_id": 5, "season": 1, "number": 1}
        )
        await session.commit()
    async with factory() as session:
        job = await claim_job(session, worker_id="w3", sources=["links"])
        assert job is not None and job.id == permanent_ref.id
        await mark_failed(session, job, "permanent error", retryable=False)
        await session.commit()
    permanent = await _get_job(factory, permanent_ref.id)
    assert permanent.state == "failed"
    assert permanent.last_error == "permanent error"
    assert permanent.locked_by is None

    async with factory() as session:
        after_failed = await enqueue(
            session, "resolve_stream", "links", {"anime_id": 5, "season": 1, "number": 1}
        )
        await session.commit()
    assert after_failed.id != permanent_ref.id


async def test_recover_stuck_jobs_queue_stats_and_metrics(app):
    factory = app.state.session_factory

    async with factory() as session:
        ref_anime = await enqueue(
            session, "sync_anime", "shikimori", {"anime_id": 1}, priority=10, max_attempts=3
        )
        ref_stream = await enqueue(
            session, "resolve_stream", "links", {"anime_id": 1}, priority=20, max_attempts=1
        )
        ref_later = await enqueue(
            session,
            "sync_catalog",
            "shikimori",
            {"scope": "catalog"},
            priority=80,
            not_before=utcnow() + timedelta(hours=1),
        )
        await session.commit()

    async with factory() as session:
        first = await claim_job(session, worker_id="dead-worker", sources=["shikimori", "links"])
        second = await claim_job(session, worker_id="dead-worker", sources=["shikimori", "links"])
        await session.commit()
    assert [first.id, second.id] == [ref_anime.id, ref_stream.id]

    stats_now = utcnow() + timedelta(minutes=10)
    async with factory() as session:
        stats = await get_queue_stats(session, now=stats_now)
    assert stats["shikimori"].queued == 1
    assert stats["shikimori"].running == 1
    assert stats["shikimori"].age_seconds is not None
    assert stats["shikimori"].age_seconds >= 590
    assert stats["links"].queued == 0
    assert stats["links"].running == 1
    assert "aniliberty" not in stats

    # Состарим ожидающую задачу, чтобы gauge queue_age_seconds был ненулевым.
    async with factory() as session:
        await session.execute(
            update(Job)
            .where(Job.id == ref_later.id)
            .values(created_at=utcnow() - timedelta(minutes=10))
        )
        await session.commit()

    async with factory() as session:
        await refresh_queue_metrics(session, sources=["shikimori", "links"])
        await session.commit()
    assert REGISTRY.get_sample_value("queue_depth", {"source": "shikimori"}) == 1.0
    assert REGISTRY.get_sample_value("queue_depth", {"source": "links"}) == 0.0
    assert REGISTRY.get_sample_value("queue_age_seconds", {"source": "shikimori"}) >= 590.0
    assert REGISTRY.get_sample_value("queue_age_seconds", {"source": "links"}) == 0.0

    async with factory() as session:
        recovered = await recover_stuck_jobs(session, stalled_after_s=120, now=stats_now)
        await session.commit()
    assert recovered == 2

    recovered_anime = await _get_job(factory, ref_anime.id)
    assert recovered_anime.state == "queued"
    assert recovered_anime.locked_by is None
    assert recovered_anime.last_error == "worker_lost: job lock expired"
    assert recovered_anime.not_before == stats_now

    exhausted_stream = await _get_job(factory, ref_stream.id)
    assert exhausted_stream.state == "dead"
    assert exhausted_stream.locked_by is None
    assert exhausted_stream.last_error == "worker_lost: job lock expired"

    later = await _get_job(factory, ref_later.id)
    assert later.state == "queued"
    assert later.attempts == 0

    async with factory() as session:
        again = await recover_stuck_jobs(session, stalled_after_s=120, now=stats_now)
        assert again == 0
        stats = await get_queue_stats(session, now=stats_now)
    assert stats["shikimori"].queued == 2
    assert stats["shikimori"].running == 0
    assert stats["links"].queued == 0
    assert stats["links"].running == 0
    assert stats["links"].age_seconds is None

    async with factory() as session:
        next_job = await claim_job(session, worker_id="w2", sources=["shikimori"], now=stats_now)
        await session.commit()
    assert next_job is not None and next_job.id == ref_anime.id
    assert next_job.attempts == 2

    async with factory() as session:
        await refresh_queue_metrics(session)
        await session.commit()
    for source in WORKER_SOURCES:
        assert REGISTRY.get_sample_value("queue_depth", {"source": source}) is not None

    # Алиас recovery-джобы scheduler.
    async with factory() as session:
        await requeue_stale_running(session)
        await session.commit()
