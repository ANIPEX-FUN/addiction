"""Single internal downloader shared by the API replicas. Only explicit requests fetch images."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException

from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.domain.models import Anime
from app.domain.posters import best_poster, candidates, poster_due
from app.ingestion.mirror import merge_info
from app.workers.poster_mirror import cleanup_mirror, mirror_poster
from app.workers.previews import PreviewLoader


class PosterLoader:
    def __init__(self, factory, client, directory):
        self.factory = factory
        self.client = client
        self.directory = directory
        self.inflight = {}
        self.slots = asyncio.Semaphore(6)

    async def load(self, anime_id):
        task = self.inflight.get(anime_id)
        if task is None:
            task = asyncio.create_task(self.fetch(anime_id))
            self.inflight[anime_id] = task
            task.add_done_callback(lambda _: self.inflight.pop(anime_id, None))
        return await asyncio.shield(task)

    async def fetch(self, anime_id):
        async with self.slots:
            async with self.factory() as session:
                row = await session.get(Anime, anime_id)
            if row is None:
                return None
            info = row.info or {}
            previous = info.get("poster_webp") or {}
            stored = previous and all(
                (self.directory / (previous[key] + ".webp")).is_file() for key in ("full", "thumb")
            )
            if stored and not poster_due(info):
                return previous
            if (info.get("poster_retry_after") or "") > datetime.now(UTC).isoformat():
                return previous if stored else None

            sizes = dict(info.get("poster_sizes") or {})
            urls = candidates(info, row.poster_url)
            preferred = best_poster(info, row.poster_url)
            urls.sort(key=lambda url: url != preferred)
            measured = {url: sizes.get(url) for url in urls}
            try:
                async with asyncio.timeout(25):
                    pair = await mirror_poster(self.client, self.directory, measured, previous)
            except TimeoutError:
                pair = None
            now = datetime.now(UTC)
            if pair:
                patch = {
                    "poster_webp": pair,
                    "poster_webp_checked": now.isoformat(),
                    "poster_checked": now.isoformat(),
                    "poster_retry_after": "",
                    "poster_sizes": {**sizes, pair["url"]: pair["size"]},
                }
            else:
                patch = {"poster_retry_after": (now + timedelta(minutes=10)).isoformat()}
            async with self.factory.begin() as session:
                await merge_info(session, anime_id, patch)
            return pair or (previous if stored else None)


async def cleanup_loop(factory, directory):
    while True:
        await cleanup_mirror(factory, directory)
        await asyncio.sleep(86400)


@asynccontextmanager
async def lifespan(app):
    settings = get_settings()
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    directory = Path(settings.poster_dir)
    try:
        async with httpx.AsyncClient(timeout=8, headers={"User-Agent": settings.upstream_user_agent}) as client:
            app.state.loader = PosterLoader(factory, client, directory)
            background = []
            if settings.poster_base_url:
                app.state.previews = PreviewLoader(factory, directory, settings.preview_concurrency)
                background = [
                    asyncio.create_task(cleanup_loop(factory, directory)),
                    asyncio.create_task(app.state.previews.maintain()),
                ]
            try:
                yield
            finally:
                if background:
                    app.state.previews.closing = True
                    background.extend(app.state.previews.tasks.values())
                    for task in background:
                        task.cancel()
                    await asyncio.gather(*background, return_exceptions=True)
    finally:
        await engine.dispose()


app = FastAPI(lifespan=lifespan, openapi_url=None)


@app.get("/healthz")
async def health():
    return {"status": "ok"}


@app.post("/load/{anime_id:int}")
async def load(anime_id: int):
    if not get_settings().poster_base_url or anime_id > 2**63 - 1:
        raise HTTPException(404)
    pair = await app.state.loader.load(anime_id)
    if not pair:
        raise HTTPException(404)
    return {key: pair[key] for key in ("full", "thumb")}


@app.post("/preview/{episode_id:int}", status_code=202)
async def preview(episode_id: int, playback: bool = False):
    if not get_settings().poster_base_url or episode_id > 2**63 - 1:
        raise HTTPException(404)
    app.state.previews.request(episode_id, playback=playback)
    return {"accepted": True}


@app.post("/title/{anime_id:int}", status_code=202)
async def title_previews(anime_id: int):
    if not get_settings().poster_base_url or anime_id > 2**63 - 1:
        raise HTTPException(404)
    await app.state.previews.request_title(anime_id)
    return {"accepted": True}
