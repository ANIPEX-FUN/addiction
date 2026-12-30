"""Immutable poster files shared by titles and published before the DB pointer changes."""

import asyncio
import hashlib
import logging
import re
import tempfile
import time
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from PIL import Image, ImageOps
from sqlalchemy import select

from app.domain.models import Anime

HOSTS = {
    "shikimori.io",
    "shikimori.one",
    "s4.anilist.co",
    "img.animego.me",
    "image.tmdb.org",
    "cdn.myanimelist.net",
    "aniliberty.top",
}
GRACE = 7 * 86400


def encode_poster(data):
    with Image.open(data, formats=["JPEG", "PNG", "WEBP"]) as image:
        if min(image.size) < 48:
            return None
        image.load()
        original = ImageOps.exif_transpose(image).convert("RGBA" if image.has_transparency_data else "RGB")

    def encode(im):
        output = BytesIO()
        im.save(output, "WEBP", quality=85)
        return output.getvalue()

    full = encode(original)
    if original.width <= 300:
        return full, full, list(original.size)
    thumb = original.resize((300, max(1, round(original.height * 300 / original.width))), Image.Resampling.LANCZOS)
    return full, encode(thumb), list(original.size)


def publish(directory, data):
    digest = hashlib.sha256(data).hexdigest()
    target = directory / f"{digest}.webp"
    target.with_suffix(".webp.orphan").unlink(missing_ok=True)
    if not target.is_file():
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
            path = Path(tmp.name)
        try:
            path.write_bytes(data)
            path.chmod(0o644)
            path.replace(target)
        finally:
            path.unlink(missing_ok=True)
    return digest


def store_pair(directory, encoded):
    full, thumb, size = encoded
    return {"full": publish(directory, full), "thumb": publish(directory, thumb), "size": size}


async def mirror_poster(client, directory, measured, previous):
    def rank(url):
        if not measured[url]:
            return (2 if previous else 0, 0, 0)
        width, height = measured[url]
        return int(height >= width), width, height

    for url in sorted(measured, key=rank, reverse=True):
        try:
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.netloc not in HOSTS:
                continue
            validators = {}
            if previous.get("url") == url and all(
                (directory / f"{previous.get(key)}.webp").is_file() for key in ("full", "thumb")
            ):
                if previous.get("etag"):
                    validators["If-None-Match"] = previous["etag"]
                if previous.get("modified"):
                    validators["If-Modified-Since"] = previous["modified"]
            with tempfile.SpooledTemporaryFile(max_size=2 * 1024 * 1024) as data:
                async with (
                    asyncio.timeout(20),
                    client.stream(
                        "GET", url, follow_redirects=False, headers={"Accept-Encoding": "identity", **validators}
                    ) as response,
                ):
                    if response.status_code == 304 and validators:
                        return previous
                    if response.status_code != 200 or response.headers.get("content-encoding", "identity") != "identity":
                        continue
                    async for chunk in response.aiter_bytes(65536):
                        data.write(chunk)
                encoded = await asyncio.to_thread(encode_poster, data)
        except (httpx.HTTPError, TimeoutError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            continue
        if encoded:
            pair = await asyncio.to_thread(store_pair, directory, encoded)
            return dict(
                pair, url=url, etag=response.headers.get("etag"), modified=response.headers.get("last-modified")
            )


def cleanup(directory: Path, rows):
    if not directory.is_dir():
        return
    live = set()
    for anime_id, pair, legacy in rows:
        if pair:
            live.update(f"{pair[k]}.webp" for k in ("full", "thumb"))
        elif legacy:
            live.add(f"{anime_id}.jpg")
    cutoff = time.time() - GRACE
    for path in directory.iterdir():
        if not re.fullmatch(r"(?:[0-9a-f]{64}\.webp|[0-9]+\.jpg)", path.name):
            continue
        marker = path.with_suffix(path.suffix + ".orphan")
        if path.name in live:
            marker.unlink(missing_ok=True)
        elif not marker.exists():
            marker.touch()
        elif marker.stat().st_mtime < cutoff:
            path.unlink(missing_ok=True)
            marker.unlink(missing_ok=True)


async def cleanup_mirror(factory, directory):
    try:
        async with factory() as session:
            rows = (
                await session.execute(
                    select(Anime.id, Anime.info["poster_webp"], Anime.info["poster_mirror_version"].astext)
                )
            ).all()
        await asyncio.to_thread(cleanup, directory, rows)
    except Exception:
        logging.exception("Poster cleanup failed")
