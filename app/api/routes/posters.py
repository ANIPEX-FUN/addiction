import asyncio
import re
from io import BytesIO
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from fastapi.responses import FileResponse, Response
from PIL import Image, ImageDraw, ImageOps
from sqlalchemy import select

from app.domain.models import Anime, Episode
from app.domain.posters import poster_due

router = APIRouter()


@router.api_route("/posters/{anime_id:int}/{variant}.webp", methods=["GET", "HEAD"], include_in_schema=False)
async def image(request: Request, anime_id: int, variant: Literal["full", "thumb"], background: BackgroundTasks):
    if anime_id > 2**63 - 1:
        raise HTTPException(404)
    state = request.app.state
    directory = Path(state.settings.poster_dir)
    async with state.session_factory() as session:
        info = (
            (
                await session.execute(
                    select(
                        Anime.info["poster_webp"].label("poster_webp"),
                        Anime.info["poster_checked"].astext.label("poster_checked"),
                        Anime.info["poster_webp_checked"].astext.label("poster_webp_checked"),
                        Anime.info["poster_retry_after"].astext.label("poster_retry_after"),
                        Anime.info["poster_mirror_version"].astext.label("legacy"),
                    ).where(Anime.id == anime_id)
                )
            )
            .mappings()
            .one_or_none()
        )
    if info is None:
        raise HTTPException(404)

    def find(pair):
        digest = (pair or {}).get(variant, "")
        if re.fullmatch("[a-f0-9]{64}", digest):
            path = directory / f"{digest}.webp"
            if path.is_file():
                return path

    path = find(info["poster_webp"])
    if path:
        if poster_due(info):
            background.add_task(state.poster_client.load, anime_id)
    else:
        path = find(await state.poster_client.load(anime_id))
        if not path:
            legacy = directory / f"{anime_id}.jpg"
            if info["legacy"] and legacy.is_file():
                return FileResponse(legacy, media_type="image/jpeg")
            raise HTTPException(404, headers={"Cache-Control": "no-store"})
    return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "public, max-age=3600"})


def fallback_image(directory, pair, number):
    canvas = Image.new("RGB", (640, 360), "#192030")
    digest = (pair or {}).get("thumb", "")
    if re.fullmatch("[a-f0-9]{64}", digest):
        try:
            with Image.open(directory / f"{digest}.webp") as source:
                canvas = ImageOps.pad(source.convert("RGB"), canvas.size, color="#192030")
        except OSError:
            pass
    ImageDraw.Draw(canvas).text(
        (20, 310), f"#{number}", fill="white", font_size=24, stroke_width=1, stroke_fill="black"
    )
    output = BytesIO()
    canvas.save(output, "WEBP", quality=82)
    return output.getvalue()


@router.api_route("/previews/{episode_id:int}.webp", methods=["GET", "HEAD"], include_in_schema=False)
async def preview(request: Request, episode_id: int):
    if episode_id > 2**63 - 1:
        raise HTTPException(404)
    state = request.app.state
    directory = Path(state.settings.poster_dir)
    path = directory / "previews" / f"{episode_id}.webp"
    async with state.session_factory() as session:
        row = (
            await session.execute(
                select(Episode.number, Episode.anime_id, Anime.info["poster_webp"], Anime.poster_url)
                .join(Anime, Episode.anime_id == Anime.id)
                .where(Episode.id == episode_id)
            )
        ).one_or_none()
    if row is None:
        raise HTTPException(404)
    number, anime_id, pair, poster_url = row

    def ready():
        return FileResponse(
            path,
            media_type="image/webp",
            headers={
                "Cache-Control": "public, max-age=3600",
                "X-Preview-Status": "ready",
            },
        )

    if path.is_file():
        return ready()
    await state.poster_client.preview(episode_id)
    if not pair and poster_url:
        try:
            async with asyncio.timeout(2):
                pair = await state.poster_client.load(anime_id)
        except TimeoutError:
            pass
    if path.is_file():
        return ready()
    data = await asyncio.to_thread(fallback_image, directory, pair, number)
    return Response(
        data,
        media_type="image/webp",
        headers={
            "Cache-Control": "public, max-age=15",
            "Retry-After": "15",
            "X-Preview-Status": "fallback",
        },
    )
