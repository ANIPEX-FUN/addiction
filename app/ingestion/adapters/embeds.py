"""Expand trusted episode embeds only. Never request playlists or video files."""

import asyncio
import logging
import re
from collections import defaultdict
from urllib.parse import urlsplit

import httpx
from anime_dl_core import extract_async
from anime_dl_core.http import Response as PlayerResponse
from sqlalchemy import select, update

from app.domain.freshness import utcnow
from app.domain.models import Episode, Translation, VideoSource
from app.ingestion.adapters.player_metadata import aksor, cdnvideohub
from app.ingestion.streams import Stream, episode_media, save_streams

HOSTS = {
    "kodikplayer.com": ("kodik", r"/(?:seria|video)/[0-9]+/[a-zA-Z0-9_-]+(?:/[0-9]+p)?/?"),
    **{h: ("aniboom", r"/embed/[A-Za-z0-9_-]+") for h in ("aniboom.one", "aniboom.tv")},
    "animego.me": ("cdnvideohub", r"/cdn-iframe/\d+(?:/(?:[^/]+/)?\d+/\d+)?"),
    **{host: ("aksor", r"/video/[A-Za-z0-9_-]+") for host in ("player.aksor.tv", "player.aksor.yani.tv")},
    "aser.pro": ("animedia", r"/vod/\d+"),
    "video.sibnet.ru": ("sibnet", r"/shell\.php"),
    "sovetromantica.com": ("sovetromantica", r"/embed/episode_[\w-]+"),
    **{
        h: ("vk", r"/(?:video_ext\.php|video-?\d+_\d+)")
        for h in ("vk.com", "vkvideo.ru", "vk.ru", "m.vk.com", "m.vk.ru")
    },
}
EMBED_PROVIDERS = {name for name, _ in HOSTS.values()} | {"vkvideo"}


def provider(url):
    try:
        parts = urlsplit(url)
        name, path = HOSTS.get(parts.netloc.lower(), (None, None))
        if name and parts.scheme == "https" and re.fullmatch(path, parts.path):
            return name
    except ValueError:
        pass
    return None


class KodikClient:
    """Limit the library to the selected episode and Kodik metadata endpoints."""

    def __init__(self, client, episode_url):
        self.client = client
        self.episode_url = episode_url

    async def get(self, url, *, headers=None):
        if url != self.episode_url and not re.fullmatch(
            r"https://kodikplayer\.com/assets/js/app\.player[a-zA-Z0-9_.-]+\.js", url
        ):
            raise ValueError("Unexpected Kodik asset")
        response = await self.client.get(url, headers=headers, follow_redirects=False)
        return PlayerResponse(response.status_code, response.text, str(response.url))

    async def post(self, url, *, data, headers):
        if url != "https://kodikplayer.com/ftor":
            raise ValueError("Unexpected Kodik endpoint")
        response = await self.client.post(url, data=data, headers=headers, follow_redirects=False)
        return PlayerResponse(response.status_code, response.text, str(response.url))


class EmbedClient:
    def __init__(self, client):
        self.client = client

    async def get(self, url, *, headers=None):
        if not provider(url):
            raise ValueError("Unexpected embed destination")
        response = await self.client.get(url, headers=headers, follow_redirects=False)
        # Current aser.pro passes the HLS URL into vodReady instead of using a literal file.
        if provider(url) == "animedia" and response.is_success and "vodReady(" in response.text:
            page = response.text.replace(r"\/", "/")
            links = set(
                re.findall(r'"(https://(?:[a-z0-9-]+\.)?aser\.pro/content/stream/[^"\s]+\.m3u8(?:\?[^"\s]*)?)"', page)
            )
            if len(links) == 1:
                page = re.sub(r"\bfile:\s*vodUrl\b", lambda m: 'file: "' + next(iter(links)) + '"', page)
                return httpx.Response(200, text=page, request=response.request)
        return response


async def expand(client, url, *, origin=None):
    options = {}
    adapter = EmbedClient(client)
    if provider(url) == "kodik":
        adapter = KodikClient(client, url)
        options["include_mp4"] = False  # The library guesses MP4 URLs from HLS paths.
    if provider(url) == "aniboom":
        if not origin or urlsplit(origin).scheme != "https" or not urlsplit(origin).hostname:
            return []
        options["referer"] = origin.rstrip("/") + "/"
    result = await extract_async(
        url, async_client=adapter, resolve=False, resolve_qualities=False, **options
    )
    return [s for s in result.streams if s.url.startswith("https://") and not s.extra.get("audio_url")]


def provider_suffix(video):
    parts = video.stream_key.split(":", 6)
    return parts[6] if len(parts) == 7 else ""


def player_name(video):
    return provider_suffix(video) or video.source


async def partner_streams(client, settings, rows, quality):
    """Trusted server-side broker. Never send its credential to a media host."""
    endpoint = settings.playback_resolver_url
    if not endpoint or not rows:
        return {}
    if urlsplit(endpoint).scheme != "https":
        raise ValueError("Playback resolver requires HTTPS")
    headers = {}
    if settings.playback_resolver_token:
        headers["Authorization"] = "Bearer " + settings.playback_resolver_token
    requests = [
        {
            "id": v.id,
            "anime_id": v.anime_id,
            "season": ep.season,
            "number": ep.number,
            "provider": player_name(v),
            "source": v.source,
            "translation_id": v.translation_id,
            "external_translation_id": tid,
            "quality": quality,
            "embed": v.url,
        }
        for v, ep, tid in rows
    ]
    response = await client.post(endpoint, json={"items": requests}, headers=headers, follow_redirects=False)
    response.raise_for_status()
    items = response.json()["items"]
    return {item["id"]: item for item in items if isinstance(item, dict) and type(item.get("id")) is int}


async def expand_episode(ctx, ids, seasons, payload, source):
    async with ctx.session_factory() as session:
        stmt = (
            select(VideoSource, Episode, Translation.translation_id)
            .join(Episode, Episode.id == VideoSource.episode_id)
            .outerjoin(Translation, Translation.id == VideoSource.translation_id)
            .where(
                VideoSource.anime_id.in_(ids),
                Episode.season.in_(seasons),
                Episode.number == payload["number"],
                VideoSource.kind == "embed",
                VideoSource.state == "ready",
                (VideoSource.expires_at.is_(None)) | (VideoSource.expires_at > utcnow()),
            )
        )
        if payload.get("translation_id"):
            stmt = stmt.where(VideoSource.translation_id == payload["translation_id"])
        rows = (await session.execute(stmt)).all()
    wanted = "vk" if source == "vkvideo" else source
    rows = [
        row
        for row in rows
        if wanted in (None, row[0].source, provider(row[0].url))
        and payload.get("provider") in (None, player_name(row[0]).casefold())
    ]
    if not rows:
        return False
    limit = asyncio.Semaphore(4)

    async def fetch(url):
        try:
            async with asyncio.timeout(8), limit:
                handler = {"aksor": aksor, "cdnvideohub": cdnvideohub}.get(provider(url))
                if handler:
                    return await handler(client, url)
                return await expand(client, url, origin=ctx.settings.aniboom_allowed_origin)
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Embed lookup failed provider=%s error=%s", provider(url), type(exc).__name__
            )
            return []

    started = utcnow()
    async with httpx.AsyncClient(timeout=5, transport=ctx.transport) as client:
        quality = payload.get("quality")
        try:
            partner = await partner_streams(client, ctx.settings, rows, quality)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logging.getLogger(__name__).warning("Playback resolver failed: %s", type(exc).__name__)
            partner = {}
        urls = {v.url for v, _, _ in rows if ctx.settings.extra_players and v.id not in partner and provider(v.url)}
        results = dict(zip(urls, await asyncio.gather(*(fetch(url) for url in urls)), strict=True))
    groups = defaultdict(list)
    for video, ep, tid in rows:
        supplied = partner.get(video.id, {})
        streams = (
            episode_media(ep.number, ep.season, tid, supplied) if video.id in partner else results.get(video.url, [])
        )
        for s in streams:
            if quality is not None and s.quality != quality:
                continue
            if s.url == video.url:
                continue
            headers = {k: v for k, v in (s.headers or {}).items() if k.lower() in {"referer", "origin", "user-agent"}}
            groups[video.source, video.anime_id].append(
                Stream(
                    ep.number,
                    s.url,
                    tid,
                    ep.season,
                    s.kind if isinstance(s, Stream) else s.kind.value,
                    s.quality,
                    provider=provider_suffix(video),
                    expires_at=s.expires_at if isinstance(s, Stream) else None,
                    headers=headers,
                )
            )
    async with ctx.session_factory.begin() as session:
        for video, _, _ in rows:
            if partner.get(video.id, {}).get("streams") != []:
                continue
            # A broker can revoke previously issued links for this exact selection.
            stmt = update(VideoSource).where(
                VideoSource.episode_id == video.episode_id,
                VideoSource.source == video.source,
                VideoSource.translation_id == video.translation_id,
                VideoSource.kind != "embed",
                VideoSource.resolved_at <= started,
                VideoSource.stream_key.endswith(":" + provider_suffix(video), autoescape=True),
            )
            if quality is not None:
                stmt = stmt.where(VideoSource.quality == quality)
            await session.execute(stmt.values(state="expired"))
        for (owner, anime_id), streams in groups.items():
            await save_streams(session, owner, anime_id, streams, started)
    return bool(groups or any(v.id in partner for v, _, _ in rows))
