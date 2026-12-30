import asyncio
import os
import time
from io import BytesIO
from unittest.mock import AsyncMock

import httpx
from PIL import Image

from app.main import create_app
from app.workers.preview_frames import webp
from app.workers.previews import WEEK, PreviewLoader


async def test_demand_and_playback(make_settings, seeded, tmp_path):
    app = create_app(make_settings(poster_base_url="http://testserver", poster_dir=str(tmp_path)))
    anime_id, episode_id = seeded["anime1"], seeded["ep1"]
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://testserver") as client,
    ):
        service = app.state.poster_client
        service.title_previews = AsyncMock()
        service.preview = AsyncMock()
        await client.get(f"/api/v2/anime/{anime_id}")
        service.title_previews.assert_awaited_once_with(anime_id)
        service.title_previews.reset_mock()
        service.load = AsyncMock(return_value={})
        episodes = await client.get(f"/api/v2/anime/{anime_id}/episodes")
        url = episodes.json()["items"][0]["preview_url"]
        assert url == f"http://testserver/api/v2/previews/{episode_id}.webp"
        service.preview.assert_not_called()
        service.title_previews.assert_awaited_once_with(anime_id)
        fallback = await client.get(url)
        assert fallback.headers["X-Preview-Status"] == "fallback"
        assert Image.open(BytesIO(fallback.content)).size == (640, 360)
        service.preview.assert_awaited_once_with(episode_id)
        streams = await client.get(f"/api/v2/anime/{anime_id}/episodes/1/streams")
        assert streams.status_code == 200
        service.preview.assert_awaited_with(episode_id, True)

        loader = PreviewLoader(app.state.session_factory, tmp_path)
        data = webp(Image.new("RGB", (320, 180), "red"))
        loader.generate = AsyncMock(return_value=data)
        loader.request(episode_id)
        loader.request(episode_id)
        await loader.tasks[episode_id]
        loader.request(episode_id)
        assert loader.generate.await_count == 1
        ready = await client.get(url)
        assert ready.headers["X-Preview-Status"] == "ready"
        assert ready.content == data
        path = loader.directory / f"{episode_id}.webp"
        stale = time.time() - WEEK - 60
        os.utime(path, (stale, stale))
        loader.generate.return_value = None
        loader.request(episode_id)
        assert not loader.tasks
        assert loader.generate.await_count == 1
        assert path.read_bytes() == data
        assert (await client.get("/api/v2/previews/999999999.webp")).status_code == 404


async def test_maintenance_never_regenerates_completed_previews(tmp_path):
    loader = PreviewLoader(None, tmp_path)
    loader.generate = AsyncMock(return_value=b"new frame")
    stale = time.time() - WEEK - 60
    for episode_id in (1, 2):
        path = loader.directory / f"{episode_id}.webp"
        path.write_bytes(b"old frame")
        os.utime(path, (stale, stale))
        marker = path.with_suffix(".wanted")
        marker.touch()
        if episode_id == 2:
            os.utime(marker, (stale, stale))

    task = asyncio.create_task(loader.maintain())
    try:
        async with asyncio.timeout(2):
            while list(loader.directory.glob("*.wanted")):
                await asyncio.sleep(0.01)
        loader.generate.assert_not_awaited()
        assert (loader.directory / "1.webp").read_bytes() == b"old frame"
        assert (loader.directory / "2.webp").read_bytes() == b"old frame"
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_title_queue_and_priority(app, seeded, tmp_path):
    from app.domain.models import Episode

    factory = app.state.session_factory
    anime_id = seeded["anime1"]
    async with factory.begin() as session:
        session.add_all(Episode(anime_id=anime_id, number=n, season=1, is_released=n < 238) for n in range(4, 239))
    loader = PreviewLoader(factory, tmp_path, concurrency=2)
    gate = asyncio.Event()
    started = []

    async def generate(eid):
        started.append(eid)
        await gate.wait()
        return None

    loader.generate = generate
    await loader.request_title(anime_id)
    await loader.request_title(anime_id)
    assert len(started) == 2
    assert len(loader.pending) == 235
    last = next(reversed(loader.pending))
    loader.request(last)
    loader.request(last)
    assert list(loader.urgent) == [last]
    assert last not in loader.pending
    gate.set()
    while loader.tasks:
        await asyncio.sleep(0)
    assert started[2] == last
    assert len(set(started)) == len(started) == 237
    loader.request(last, automatic=True)
    assert not loader.tasks
    retry = loader.directory / f"{last}.retry"
    os.utime(retry, (1, 1))
    loader.request(last, automatic=True)
    await loader.tasks[last]
    assert len(started) == 238


async def test_multiple_titles_share_slots(tmp_path):
    loader = PreviewLoader(None, tmp_path, concurrency=7)
    gate = asyncio.Event()
    started = []

    async def generate(eid):
        started.append(eid)
        await gate.wait()
        return b"frame"

    loader.generate = generate
    for title in [1, 2, 3]:
        for n in range(10):
            loader.request(title * 100 + n, title=title)
    await asyncio.sleep(0)
    assert len(started) == 6
    assert loader.active == {1: 3, 2: 3}
    loader.request(309)
    await asyncio.sleep(0)
    assert started[6] == 309
    assert len(loader.tasks) == 7
    gate.set()
    while loader.tasks:
        await asyncio.sleep(0)
    assert started[6] == 309
    assert 300 in started[7:10]
    assert len(set(started)) == len(started) == 30
    assert not loader.pending and not loader.active
    assert not list(loader.directory.glob("*.wanted"))


async def test_preview_waits_for_delegated_stream_job(app, seeded, tmp_path):
    from app.domain.models import Job
    from app.workers.queue import enqueue

    factory = app.state.session_factory
    loader = PreviewLoader(factory, tmp_path)
    eid = seeded["ep1"]
    async with factory.begin() as session:
        parent = await enqueue(session, "resolve_stream", "links", {"episode_id": eid})
        child = await enqueue(session, "resolve_stream", "kodik", {"episode_id": eid})
    assert await loader.resolving(parent.id, eid)
    async with factory.begin() as session:
        (await session.get(Job, parent.id)).state = "done"
    assert await loader.resolving(parent.id, eid)
    async with factory.begin() as session:
        (await session.get(Job, child.id)).state = "failed"
    assert not await loader.resolving(parent.id, eid)
