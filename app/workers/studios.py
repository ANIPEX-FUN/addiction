"""Refresh one studio at a time, without holding a DB connection during HTTP calls."""

import asyncio
import logging
from datetime import date, datetime, timedelta
from io import BytesIO
from urllib.parse import urlsplit

import httpx
from bs4 import BeautifulSoup
from PIL import Image
from sqlalchemy import select, update

from app.domain.freshness import utcnow
from app.domain.models import AnimeStudio, Studio

JIKAN = "https://api.jikan.moe/v4/producers"


class StudioSource:
    """Use the Shikimori directory during Jikan outages. Verify IDs against MAL."""

    def __init__(self, base_url="https://api.jikan.moe"):
        self.producers = base_url.rstrip("/") + "/v4/producers"
        self.retry_at = None
        self.directory = []

    async def fetch(self, client, row):
        if not self.retry_at or utcnow() >= self.retry_at:
            try:
                return await producer(client, row, self.producers)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (404, 429) and exc.response.status_code < 500:
                    raise
                logging.warning("Jikan studio lookup returned HTTP %s; using fallback", exc.response.status_code)
                if exc.response.status_code != 404:
                    self.retry_at = utcnow() + timedelta(minutes=2)
            except httpx.TransportError:
                logging.warning("Jikan unavailable, switching to Shikimori for 15 minutes")
                self.retry_at = utcnow() + timedelta(minutes=15)
        if not self.directory:
            response = await client.get("https://shikimori.io/api/studios")
            response.raise_for_status()
            self.directory = response.json()
        matches = [s for s in self.directory if s["name"].strip().casefold() == row.name.casefold()]
        if len(matches) != 1:
            return None
        studio = matches[0]
        candidate = int(studio["id"])
        if row.mal_id and candidate != row.mal_id:
            return None
        response = await client.get(f"https://myanimelist.net/anime/producer/{candidate}")
        response.raise_for_status()
        return await asyncio.to_thread(parse_company, response.text, studio)


def parse_company(html, studio):
    page = BeautifulSoup(html, "lxml")
    title = page.select_one("h1.title-name")
    if not title or title.get_text(strip=True).casefold() != studio["name"].strip().casefold():
        return None
    data = {"mal_id": studio["id"]}
    image = studio.get("image") or ""
    if image.startswith("/system/studios/original/"):
        data["images"] = {"jpg": {"image_url": "https://shikimori.io" + image}}
    for label in page.select(".spaceit_pad > span.dark_text"):
        if label.get_text(strip=True) == "Established:":
            try:
                data["established"] = datetime.strptime(str(label.next_sibling).strip(), "%b %d, %Y").date().isoformat()
            except ValueError:
                pass
        if label.get_text(strip=True) == "Member Favorites:":
            about = label.parent.find_next_sibling("div", class_="spaceit_pad")
            if about and not about.select_one(".dark_text"):
                data["about"] = about.get_text(" ", strip=True)
    site = page.select_one(".user-profile-sns .fa-link + a[href]")
    if site:
        data["external"] = [{"name": "Official Site", "url": site["href"].strip()}]
    return data


async def producer(client, row, endpoint=JIKAN):
    mal_id = row.mal_id
    if not mal_id:
        response = await client.get(endpoint, params={"q": row.name})
        response.raise_for_status()
        matches = {
            p["mal_id"]
            for p in response.json()["data"]
            if any((t.get("title") or "").strip().casefold() == row.name.casefold() for t in p["titles"])
        }
        if len(matches) != 1:
            return None
        mal_id = matches.pop()
    response = await client.get(f"{endpoint}/{mal_id}/full")
    response.raise_for_status()
    data = response.json()["data"]
    if data["mal_id"] != mal_id:
        raise ValueError("Unexpected studio ID")
    return data


def to_webp(raw):
    with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP", "GIF")) as image:
        if image.width * image.height > 4000000:
            raise ValueError("Oversized studio logo")
        image.thumbnail((768, 768))
        output = BytesIO()
        image.convert("RGBA").save(output, "WEBP", quality=90)
        return output.getvalue()


async def download_logo(client, url):
    parts = urlsplit(url)
    if parts.scheme != "https" or parts.netloc not in {"cdn.myanimelist.net", "shikimori.io"}:
        return None
    raw = bytearray()
    async with client.stream("GET", url, follow_redirects=False) as response:
        response.raise_for_status()
        async for chunk in response.aiter_bytes(16384):
            raw.extend(chunk)
            if len(raw) > 2_000_000:
                raise ValueError("Oversized studio logo")
    return await asyncio.to_thread(to_webp, raw)


async def translate(client, settings, description):
    payload = {"q": description, "source": "en", "target": "ru", "format": "text"}
    if settings.studio_translate_key:
        payload["api_key"] = settings.studio_translate_key
    response = await client.post(settings.studio_translate_url, json=payload)
    response.raise_for_status()
    return response.json()["translatedText"].strip()


async def refresh_one(factory, client, settings, source=None):
    now = utcnow()
    async with factory.begin() as session:
        row = (
            await session.execute(
                select(Studio.id, Studio.name, Studio.mal_id, Studio.description, Studio.description_ru)
                .where(
                    Studio.next_sync_at <= now,
                    select(AnimeStudio.anime_id).where(AnimeStudio.studio_id == Studio.id).exists(),
                )
                .order_by(Studio.next_sync_at, Studio.id)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
        ).first()
        if not row:
            return False
        # A crashed worker or an unavailable provider should not block the queue.
        await session.execute(update(Studio).where(Studio.id == row.id).values(next_sync_at=now + timedelta(hours=1)))

    data = await (source or StudioSource(settings.jikan_base_url)).fetch(client, row)
    values = {}
    retry = False
    if data:
        values["mal_id"] = data["mal_id"]
        if data.get("established"):
            values["established"] = date.fromisoformat(data["established"][:10])
        for link in data.get("external") or []:
            url = link.get("url") or ""
            if "official" in (link.get("name") or "").lower() and url.startswith(("https://", "http://")):
                values["website"] = url
                break
        about = (data.get("about") or "").strip()
        if about and about != row.description:
            values.update(description=about, description_ru=None)
        if about and settings.studio_translate_url and (about != row.description or not row.description_ru):
            try:
                values["description_ru"] = await translate(client, settings, about)
            except (httpx.HTTPError, ValueError, KeyError, AttributeError):
                logging.warning("Translation unavailable for studio %s", row.id)
                retry = True
        logo_url = ((data.get("images") or {}).get("jpg") or {}).get("image_url")
        if logo_url:
            try:
                logo = await download_logo(client, logo_url)
                if logo:
                    values["logo"] = logo
            except (httpx.HTTPError, ValueError, OSError, Image.DecompressionBombError):
                logging.warning("Image unavailable for studio %s", row.id)
                retry = True

    values["next_sync_at"] = now + (timedelta(days=1) if retry else timedelta(days=30 if data else 7))
    async with factory.begin() as session:
        await session.execute(update(Studio).where(Studio.id == row.id).values(**values))
    return True


async def studio_loop(factory, settings):
    source = StudioSource(settings.jikan_base_url)
    async with httpx.AsyncClient(timeout=15, headers={"User-Agent": settings.upstream_user_agent}) as client:
        while True:
            try:
                more = await refresh_one(factory, client, settings, source)
                await asyncio.sleep(5 if more else 300)
            except Exception:
                logging.exception("Studio enrichment failed")
                await asyncio.sleep(90)
