"""Anime365 episode metadata. Subtitle files are served by the provider."""

import asyncio
import re
from math import isfinite

import httpx
from sqlalchemy.dialects.postgresql import insert

from app.domain.freshness import utcnow
from app.domain.models import AnimeSection
from app.ingestion.contracts import InvalidPayloadError, UpstreamError, UpstreamNotFoundError
from app.ingestion.resilience import ResilientClient


def _rows(value):
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise InvalidPayloadError("Invalid Anime365 collection")
    return value


_TIME = r"(?:\d{2,}:)?[0-5]\d:[0-5]\d\.\d{3}"
_CUE = re.compile(rf"^{_TIME}[ \t]+-->[ \t]+{_TIME}[^\n]*\n[^\n]*\S", re.MULTILINE)


def is_webvtt(body: bytes) -> bool:
    text = body.decode("utf-8-sig", errors="replace").replace("\r\n", "\n").replace("\r", "\n")
    return bool(re.match(r"WEBVTT(?:[ \t][^\n]*)?\n", text) and _CUE.search(text))


async def verify_tracks(context, tracks):
    # subRu can also mean burned-in subtitles. Check the actual player URL
    # and content, since an HTML error page can return HTTP 200.
    limit = asyncio.Semaphore(3)
    async with httpx.AsyncClient(
        transport=context.transport,
        proxy=context.settings.proxy.strip() or None,
        timeout=context.settings.upstream_http_timeout_s,
        headers={"User-Agent": context.settings.upstream_user_agent, "Accept": "text/vtt"},
        follow_redirects=True,
    ) as http:

        async def check(track):
            async with limit:
                async with http.stream("GET", track["url"]) as response:
                    if response.status_code in (404, 410):
                        return False
                    response.raise_for_status()
                    body = bytearray()
                    async for chunk in response.aiter_bytes():
                        body.extend(chunk)
                        if len(body) > 2_000_000:
                            return False
                    return is_webvtt(bytes(body))

        results = await asyncio.gather(*(check(t) for t in tracks), return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException) and not isinstance(result, httpx.HTTPError):
            raise result
    verified = [track for track, valid in zip(tracks, results, strict=True) if valid is True]
    failed = next((r for r in results if isinstance(r, httpx.HTTPError)), None)
    if failed and not verified:
        raise UpstreamError("Anime365 VTT request failed") from failed
    return verified, failed is not None


async def fetch_tracks(client, mal_id: int, number: int) -> list[dict]:
    result = await client.request_json("GET", "series", operation="series", params={"myAnimeListId": mal_id})
    series = _rows(result.payload.get("data") if isinstance(result.payload, dict) else None)
    for release in series:
        if str(release.get("myAnimeListId")) != str(mal_id):
            continue
        for episode in _rows(release.get("episodes")):
            if (
                episode.get("episodeType") != "tv"
                or episode.get("episodeInt") != number
                or not episode.get("isActive")
                or episode.get("seriesId") != release.get("id")
            ):
                continue
            episode_id = episode.get("id")
            if type(episode_id) is not int or episode_id <= 0:
                raise InvalidPayloadError("Invalid Anime365 episode ID")
            try:
                response = await client.request_json("GET", f"episodes/{episode_id}", operation="episode")
            except UpstreamNotFoundError:
                continue
            data = response.payload.get("data") if isinstance(response.payload, dict) else None
            if not isinstance(data, dict) or data.get("id") != episode_id or data.get("seriesId") != release["id"]:
                raise InvalidPayloadError("Mismatched Anime365 episode")
            tracks = {}
            for row in _rows(data.get("translations")):
                uid = row.get("id")
                if (
                    row.get("type") != "subRu"
                    or row.get("isActive") != 1
                    or row.get("episodeId") != episode_id
                    or row.get("seriesId") != release["id"]
                    or type(uid) is not int
                    or uid <= 0
                ):
                    continue
                duration = row.get("duration")
                if not isinstance(duration, (int, float)) or not isfinite(duration) or duration <= 0:
                    duration = None
                tracks[uid] = {
                    "source": "anime365",
                    "translation_id": uid,
                    "author": str(row.get("authorsSummary") or ""),
                    "language": "ru",
                    "format": "vtt",
                    "url": f"https://smotret-anime.co/translations/vtt/{uid}",
                    "duration_seconds": duration,
                }
            if tracks:
                return list(tracks.values())
    return []


async def sync_subtitles(context, job):
    from app.workers.handlers import _execute

    anime_id, mal_id, number = (int(job.payload[key]) for key in ("anime_id", "mal_id", "number"))
    client = ResilientClient(
        source="anime365",
        base_url="https://smotret-anime.org/api",
        settings=context.settings,
        session_factory=context.session_factory,
        transport=context.transport,
    )

    async def work(adapter, session):
        candidates = await fetch_tracks(adapter, mal_id, number)
        tracks, partial = await verify_tracks(context, candidates) if candidates else ([], False)
        data = {"mal_id": mal_id, "items": tracks, "vtt_checked": True, "partial": partial}
        values = {"data": data, "fetched_at": utcnow()}
        stmt = insert(AnimeSection).values(anime_id=anime_id, section=f"anime365:{number}", **values)
        await session.execute(stmt.on_conflict_do_update(index_elements=["anime_id", "section"], set_=values))
        return {"operation": "sync_subtitles"}

    await _execute(context, client, work)
