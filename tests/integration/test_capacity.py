import asyncio

import pytest
from sqlalchemy import func, select

from app.domain.freshness import utcnow
from app.domain.models import AnimeSection, Job
from app.workers.queue import claim_job, enqueue


async def test_directory_survives_redis_cooldown(app, monkeypatch):
    cache = app.state.cache
    if not cache.enabled:
        pytest.skip("Redis disabled")
    monkeypatch.setattr(cache, "_breaker_open", lambda: True)
    key = "catalog:v6:example"
    assert not await cache.set_json(key, {"total": 42}, 10)
    assert await cache.get_json(key) == {"total": 42}
    assert await cache.get_json("catalog:v6:other") is None
    cache.invalidate_local_state()
    assert await cache.get_json(key) is None


async def test_section_budget_reuses_jobs_and_keeps_bundle_readable(app, client, seeded):
    app.state.settings.section_queue_limit = 1
    base = f"/api/v2/anime/{seeded['anime1']}/"
    replies = await asyncio.gather(*(client.get(base + "franchise") for _ in range(8)))
    assert {r.status_code for r in replies} == {202}
    assert len({r.headers["location"] for r in replies}) == 1
    assert (await client.get(base + "watch-order")).headers["location"] == replies[0].headers["location"]
    blocked = await client.get(base + "similar")
    assert blocked.status_code == 429 and blocked.headers["retry-after"] == "30"
    bundle = await client.get(base + "sections")
    assert bundle.status_code == 200 and bundle.headers["cache-control"] == "no-store"
    items = bundle.json()["items"]
    assert items["franchise"]["meta"]["job_id"] == replies[0].json()["meta"]["job_id"]
    assert items["similar"] == {"status": 429, "retry_after": 30}
    async with app.state.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(Job).where(Job.kind == "sync_section")) == 1


async def test_section_claim_falls_back_without_starving_regular_jobs(app):
    async with app.state.session_factory.begin() as session:
        regular = await enqueue(session, "sync_anime", "shikimori", {"anime_id": 1})
        section = await enqueue(session, "sync_section", "shikimori", {"anime_id": 1, "section": "roles"})
        for expected in (section, regular):
            job = await claim_job(session, worker_id="test", sources=["shikimori"], prefer_sections=True)
            assert job.id == expected.id


async def test_full_queue_returns_marked_local_subset(app, client, seeded):
    app.state.settings.section_queue_limit = 1
    aid = seeded["anime1"]
    async with app.state.session_factory.begin() as session:
        await enqueue(session, "sync_section", "shikimori", {"anime_id": aid, "section": "similar"})
        session.add(
            AnimeSection(
                anime_id=aid,
                section="profile:shikimori",
                data={"staff": [{"kind": "person", "name": "Director", "shikimori_id": 7}]},
                fetched_at=utcnow(),
            )
        )
    response = await client.get(f"/api/v2/anime/{aid}/staff")
    assert response.status_code == 200
    assert response.json()["partial"] is True
    assert response.json()["items"][0]["name"] == "Director"
    assert not response.json()["meta"]["refresh_queued"]
