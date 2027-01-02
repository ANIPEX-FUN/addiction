"""Single internal downloader shared by the API replicas. Only explicit requests fetch images."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import grpc
import httpx
from fastapi import FastAPI

from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.domain.models import Anime
from app.domain.posters import best_poster, candidates, poster_due
from app.generated import api_pb2 as pb
from app.generated import api_pb2_grpc as rpc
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
                async with poster_listener(app.state, settings.poster_grpc_bind):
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


class PosterService(rpc.PosterServiceServicer):
    def __init__(self, state):
        self.state = state

    async def _check(self, context, identifier):
        if identifier <= 0:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "Invalid ID")
        if not hasattr(self.state, "previews"):
            await context.abort(grpc.StatusCode.UNAVAILABLE, "Media disabled")

    async def LoadPoster(self, request, context):
        await self._check(context, request.anime_id)
        pair = await self.state.loader.load(request.anime_id)
        if not pair:
            await context.abort(grpc.StatusCode.NOT_FOUND, "Poster unavailable")
        return pb.PosterPair(full=pair["full"], thumb=pair["thumb"])

    async def GeneratePreview(self, request, context):
        await self._check(context, request.episode_id)
        self.state.previews.request(request.episode_id, playback=request.playback)
        return pb.Accepted(accepted=True)

    async def GenerateTitlePreviews(self, request, context):
        await self._check(context, request.anime_id)
        await self.state.previews.request_title(request.anime_id)
        return pb.Accepted(accepted=True)


@asynccontextmanager
async def poster_listener(state, bind):
    server = grpc.aio.server(maximum_concurrent_rpcs=128, options=[("grpc.so_reuseport", 0)])
    rpc.add_PosterServiceServicer_to_server(PosterService(state), server)
    port = server.add_insecure_port(bind)
    await server.start()
    try:
        yield port
    finally:
        await server.stop(5)
