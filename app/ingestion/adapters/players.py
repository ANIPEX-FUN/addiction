"""Release-level public metadata. Never follow or request the media URLs."""

import asyncio
import base64
import json
import logging
import re
from time import monotonic

import httpx

from app.domain.genres import key
from app.ingestion.adapters.player_metadata import anilib, unique
from app.ingestion.contracts import InvalidPayloadError
from app.ingestion.mirror import (
    AnimeBundle,
    NormalizedAnime,
    NormalizedEpisode,
    NormalizedExternalId,
    NormalizedTranslation,
    upsert_anime_bundle,
)
from app.ingestion.streams import Stream, episode_media


def playlist(page):
    # PlayerJS #2 serializes its JSON as base64 with nested, marked padding.
    match = re.search(r'new\s+Playerjs\(\s*["\x27]#2([a-zA-Z0-9+/=]+)', page)
    if not match:
        raise InvalidPayloadError("DreamCast playlist missing")
    data = match[1]
    for _ in range(50):
        marker = next(
            (
                m
                for m in re.finditer(r"(?=//([\w+/]{86}==))", data, re.ASCII)
                if re.fullmatch(rb"[a-zA-Z0-9]{64}", base64.b64decode(m[1]))
            ),
            None,
        )
        if not marker:
            break
        data = data[: marker.start()] + data[marker.end(1) :]
    return json.loads(base64.b64decode(data + "=" * (-len(data) % 4), validate=True))["file"]


async def animedia(client, anime, number, season, token):
    from bs4 import BeautifulSoup

    base = "https://amd.online"
    response = await client.get(
        base + "/index.php", params={"do": "search", "subaction": "search", "story": anime.title_ru or anime.title_en}
    )
    search = BeautifulSoup(response.raise_for_status().text, "lxml")
    titles = {key(x) for x in (anime.title_ru, anime.title_en) if x}
    matches = {
        a["href"]
        for a in search.select(".poster__desc a[href]")
        if key(a.get_text(strip=True)) in titles
        and re.fullmatch(r"https://amd\.online/\d+-[a-z0-9-]+\.html", a["href"])
    }
    if len(matches) != 1:
        return []
    page = await client.get(matches.pop())
    doc = BeautifulSoup(page.raise_for_status().text, "lxml")
    if not any(x.get_text(strip=True) == str(anime.year) for x in doc.select(".amd-meta a, .amd-meta span")):
        return []
    urls = {
        x["data-vlnk"]
        for x in doc.select(f'[data-vid="{number}"][data-vlnk]')
        if re.fullmatch(r"https://aser\.pro/vod/\d+", x["data-vlnk"])
    }
    return [("Animedia", Stream(number, url, "animedia", season, provider="animedia")) for url in sorted(urls)]


async def dreamcast(client, anime, number, season, token):
    base = "https://dreamerscast.com"
    response = await client.post(
        base + "/",
        data={"search": anime.title_ru or anime.title_en, "pageNumber": 1, "pageSize": 16},
        headers={"X-Requested-With": "XMLHttpRequest", "Referer": base + "/"},
    )
    rows = response.raise_for_status().json().get("releases", [])
    release = unique(rows, anime, ("russian", "original"), "dateissue")
    if not release:
        return []
    path = re.search(r"/home/release/\d+-[A-Za-z0-9-]+", release["url"])
    if not path:
        return []
    files = playlist((await client.get(base + path[0])).raise_for_status().text)
    results = []
    for i, item in enumerate(files if isinstance(files, list) else [{"file": files}], 1):
        if not isinstance(item, dict):
            continue
        label = re.search(r"\d+(?:[.,]\d+)?", item.get("title") or "")
        if (float(label[0].replace(",", ".")) if label else i) != number:
            continue
        for url in str(item.get("file") or "").split(" or "):
            url = url.strip()
            for stream in episode_media(number, season, "dreamcast", {}, link=url):
                if stream.kind != "embed":
                    results.append(("DreamCast", stream))
    return results


async def anixart(client, anime, number, season, token):
    base = "https://api-s.anixsekai.com/"
    client.headers.update(
        {"API-Version": "v2", "Accept": "application/json", "User-Agent": "Anipex/1.0 (AnixartParser)"}
    )
    response = await client.post(
        base + "search/releases/0", json={"query": anime.title_ru or anime.title_en, "searchBy": 0}
    )
    release = unique(
        response.raise_for_status().json().get("releases", []),
        anime,
        ("title", "title_ru", "title_original", "title_alt"),
        "year",
    )
    if not release:
        return []
    path = base + "episode/" + str(int(release["id"]))
    # Pace requests across translations. A release can have dozens of dubs.
    limit = asyncio.Semaphore(3)
    gate = asyncio.Lock()
    next_request = 0.0
    errors = []

    async def get(url, k):
        nonlocal next_request
        async with gate:
            await asyncio.sleep(max(0, next_request - monotonic()))
            next_request = monotonic() + 0.2
        response = await client.get(url)
        response.raise_for_status()
        return response.json().get(k, [])

    results = []

    async def episodes(tr, src):
        url = f"{path}/{int(tr['id'])}/{int(src['id'])}"
        for ep in await get(url, "episodes"):
            if str(ep.get("position")) != str(number):
                continue
            # API v2 uses iframe as a boolean. Older responses put the URL there.
            link = ep.get("url") or ep.get("iframe")
            streams = episode_media(number, season, str(tr["id"]), ep, src["name"].lower(), link)
            results.extend((tr["name"], stream) for stream in streams)

    async def sources(tr):
        async with limit:
            try:
                rows = await get(f"{path}/{int(tr['id'])}", "sources")
            except (httpx.HTTPError, ValueError) as exc:
                errors.append(exc)
                return
            for src in rows:
                try:
                    await episodes(tr, src)
                except (httpx.HTTPError, ValueError, KeyError) as exc:
                    errors.append(exc)

    types = await get(path, "types")
    try:
        async with asyncio.timeout(16):
            await asyncio.gather(*(sources(tr) for tr in types))
    except TimeoutError as exc:
        errors.append(exc)
    if errors:
        logging.getLogger(__name__).warning(
            "Anixart release=%s failures=%d streams=%d first=%s",
            release["id"],
            len(errors),
            len(results),
            type(errors[0]).__name__,
        )
        if not results:
            raise errors[0]
    return results


async def alloha(client, anime, number, season, token):
    info = anime.info or {}
    lookup = {"name": anime.title_ru or anime.title_en}
    for field, param, pattern in (
        ("kinopoisk_id", "kp", r"[1-9][0-9]*"),
        ("imdb_id", "imdb", r"tt[0-9]+"),
        ("tmdb_id", "tmdb", r"[1-9][0-9]*"),
    ):
        value = str(info.get(field) or "")
        if re.fullmatch(pattern, value):
            lookup = {param: value}
            break
    try:
        response = await client.get("https://api.alloha.tv/", params={"token": token, **lookup})
    except httpx.HTTPError:
        raise InvalidPayloadError("Alloha unavailable") from None
    if response.status_code != 200:
        raise InvalidPayloadError("Alloha request rejected")
    body = response.json()
    if body.get("status") not in (None, "success"):
        raise InvalidPayloadError("Alloha lookup rejected")
    data = body.get("data") or []
    items = data if isinstance(data, list) else [data]
    param, value = next(iter(lookup.items()))
    if param == "name":
        item = unique(items, anime, ("name", "original_name"), "year")
    else:
        matches = [row for row in items if str(row.get("id_" + param)) == value]
        item = matches[0] if len(matches) == 1 else None
    if not item:
        return []
    if item.get("seasons"):
        item = item["seasons"].get(str(season), {}).get("episodes", {}).get(str(number), {})
    elif number != 1 or season != 1 or anime.kind != "movie":
        return []
    links = item.get("translation_iframe") or item.get("translation")
    if not isinstance(links, dict) or not links:
        links = {"alloha": item}
    return [
        (v.get("translation") if isinstance(v.get("translation"), str) else v.get("name") or "Alloha", stream)
        for k, v in links.items()
        if isinstance(v, dict)
        for stream in episode_media(number, season, str(k), v, link=v.get("iframe"))
    ]


_cooldown = {}

PROVIDERS = {"anilib": anilib, "animedia": animedia, "dreamcast": dreamcast, "anixart": anixart, "alloha": alloha}


async def resolve_extra(ctx, name, anime, ref, number, season):
    if ctx.transport is None and monotonic() < _cooldown.get(name, 0):
        return False
    async with asyncio.timeout(ctx.settings.upstream_operation_timeout_s):
        async with httpx.AsyncClient(timeout=8, transport=ctx.transport) as client:
            try:
                token = {"alloha": ctx.settings.alloha_token, "anilib": ctx.settings.anilib_token}.get(name, "")
                rows = await PROVIDERS[name](client, anime, number, season, token)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                # A forbidden episode does not mean all titles are unavailable.
                # Respect provider-wide rate limits, including explicit retry delays.
                if ctx.transport is None and status in (401, 403, 429):
                    retry = exc.response.headers.get("Retry-After", "")
                    seconds = 900 if status == 401 else 60 if status == 429 else 0
                    if retry.isdecimal():
                        seconds = max(seconds, int(retry))
                    if seconds:
                        _cooldown[name] = max(_cooldown.get(name, 0), monotonic() + seconds)
                    logging.getLogger(__name__).warning(
                        "Player lookup rejected provider=%s status=%s cooldown=%s", name, status, seconds
                    )
                raise
    if not rows:
        return False
    identity = NormalizedExternalId(ref.source, ref.external_id, ref.id_type)
    translations = {s.translation: NormalizedTranslation(s.translation, title, player=name) for title, s in rows}
    bundle = AnimeBundle(
        name,
        NormalizedAnime(external_ids=[identity]),
        episodes=[NormalizedEpisode(number, season=season, is_released=True)],
        translations=list(translations.values()),
        replace_translations=False,
        streams=[s for _, s in rows],
    )
    async with ctx.session_factory.begin() as session:
        actual = await upsert_anime_bundle(session, bundle)
        if actual != anime.id:
            raise InvalidPayloadError("Player identity changed")
    return True
