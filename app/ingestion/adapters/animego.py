"""AnimeGO HTML metadata and JSON player fragments."""

import asyncio
import json
import re
from datetime import timedelta

from bs4 import BeautifulSoup

from app.ingestion.contracts import InvalidPayloadError, RawResult
from app.ingestion.mirror import (
    AnimeBundle,
    NormalizedAnime,
    NormalizedEpisode,
    NormalizedExternalId,
    NormalizedScheduleEntry,
    NormalizedTitle,
    NormalizedTranslation,
    NormalizedUpdate,
)
from app.ingestion.resilience import ResilientClient
from app.ingestion.streams import episode_media

BASE = "https://animego.me"
PATH = re.compile(r"/anime/([a-z0-9-]+-\d+)(?:#.*)?$")
DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()
AJAX = {"X-Requested-With": "XMLHttpRequest"}


def soup(text):
    return BeautifulSoup(text, "lxml")


def summary(slug, title):
    return AnimeBundle(
        "animego",
        NormalizedAnime(
            {"title_ru": title, "slug": "animego-" + slug[-247:]},
            [NormalizedExternalId("animego", slug, "slug", BASE + "/anime/" + slug)],
            [NormalizedTitle(title)],
        ),
    )


def listing(text):
    doc = soup(text)
    result = {}
    for link in doc.select(
        '.ani-grid__item a[href], .ani-list__item a[href], a.text-line-clamp[href], a[href^="/anime/"][title]'
    ):
        match = PATH.fullmatch(link["href"])
        title = link.get_text(" ", strip=True)
        if match and title and match[1] != "top-250":
            result[match[1]] = summary(match[1], title)
    return list(result.values())


def feed(text, now, schedule):
    doc = soup(text)
    rows = []
    for link in doc.select(".aw-day a.aw-item" if schedule else 'a.aw-item[href$="#player"]'):
        match = PATH.fullmatch(link["href"])
        name = link.select_one(".aw-name")
        if not match or not name:
            continue
        slug = match[1]
        title = name.get_text(" ", strip=True)
        meta = link.select_one(".aw-meta")
        info = " ".join(meta.stripped_strings) if meta else ""
        number = re.search(r"\d+", info)
        number = int(number[0]) if number else 0
        if schedule:
            day = link.find_parent(class_="collapse")["id"].removeprefix("collapse-")
            # Only a weekday is published. Use noon UTC on the corresponding date.
            air = now.replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(
                days=(DAYS.index(day) - now.weekday()) % 7
            )
            entry = NormalizedScheduleEntry(slug, title, air, number)
        else:
            entry = NormalizedUpdate(f"{slug}:{info}"[:512], "episode", f"{title} {info}", BASE + link["href"], now)
        rows.append((summary(slug, title), entry))
    if not rows:
        raise InvalidPayloadError("AnimeGO widget missing")
    return rows


def fragment(payload):
    content = (payload.get("data") or {}).get("content")
    if not isinstance(content, str):
        raise InvalidPayloadError("AnimeGO player fragment missing")
    return soup(content)


def detail(payload):
    slug = payload["slug"]
    doc = soup(payload["page"])
    data = next(
        (
            v
            for tag in doc.select('script[type="application/ld+json"]')
            if isinstance(v := json.loads(tag.string), dict)
            and v.get("@type") in ("TVSeries", "Movie", "TVSeason", "CreativeWork")
        ),
        {},
    )
    heading = doc.select_one("h1")
    title = data.get("name") or (heading and heading.get_text(strip=True))
    if not title:
        raise InvalidPayloadError("AnimeGO title missing")
    bundle = summary(slug, title)
    date = str(data.get("datePublished", ""))
    fields = bundle.anime.fields
    fields.update(
        title_en=next((v for v in data.get("alternateName") if isinstance(v, str)), None)
        if isinstance(data.get("alternateName"), list) else data.get("alternateName"),
        kind={"Movie": "movie", "TVSeries": "tv", "TVSeason": "tv"}.get(data.get("@type")),
        status={"Ended": "released", "Returning Series": "ongoing"}.get(data.get("status")),
        description=data.get("description"),
        poster_url=data.get("image"),
        year=int(date[:4]) if date[:4].isdigit() else None,
        genres=data.get("genre") if isinstance(data.get("genre"), list) else None,
    )
    player = fragment(payload["player"])
    numbers = {
        int(x["data-episode-number"])
        for x in player.select("[data-episode-number]")
        if x["data-episode-number"].isdigit()
    }
    if not numbers and player.select_one("[data-player]"):
        numbers = {1}
    bundle.episodes = [NormalizedEpisode(n, is_released=True) for n in sorted(numbers)]
    fields["episodes_total"] = int(data.get("numberOfEpisodes") or max(numbers, default=0)) or None
    translations = {}
    for x in player.select("[data-translation]"):
        tid = x["data-translation"]
        translations[tid] = NormalizedTranslation(tid, x.get_text(" ", strip=True), player="animego")
    number = payload["number"]
    for x in fragment(payload["videos"]).select("[data-player]"):
        tid = x.get("data-translation-id") or x.get("data-ptranslation")
        provider = (
            (x.get("data-provider-slug") or x.get("data-provider-title") or x.get("data-provider") or "")
            .strip()
            .lower()
        )
        if tid:
            translations[tid] = NormalizedTranslation(tid, x.get("data-translation-title") or tid, player="animego")
        url = x["data-player"]
        record = {kind: x.get(f"data-{kind}") for kind in ("hls", "mp4", "dash")}
        bundle.streams.extend(episode_media(number, 1, tid, record, provider, url))
    bundle.translations = list(translations.values())
    bundle.replace_translations = False
    return bundle


class AnimeGoAdapter(ResilientClient):
    def __init__(self, **kwargs):
        super().__init__(source="animego", base_url=BASE, **kwargs)

    async def page(self, path, operation, params=None):
        return await self.request_json(
            "GET", path, operation=operation, params=params, html=True, headers={"Accept": "text/html"}
        )

    async def search(self, query, **filters):
        return await self.page("/search/anime", "search", {"q": query})

    async def schedule(self):
        return await self.page("/", "schedule")

    async def updates(self):
        return await self.page("/", "updates")

    async def catalog(self, page=1):
        return await self.page("/anime" if page == 1 else f"/anime/{page}", "catalog")

    async def fetch_anime(self, external_id, *, number=None):
        slug = str(external_id)
        if not re.fullmatch(r"[a-z0-9-]+-\d+", slug) or len(slug) > 512:
            raise InvalidPayloadError("AnimeGO requires a release slug")
        page = await self.page("/anime/" + slug, "detail")
        player = await self.request_json("GET", "/player/" + slug.rsplit("-", 1)[1], operation="player", headers=AJAX)
        doc = await asyncio.to_thread(fragment, player.payload)
        selected = doc.select_one("[data-episode].active") or doc.select_one("[data-episode]")
        current = int(selected["data-episode-number"]) if selected else 1
        videos = player
        if number is not None and (number != current or (selected and not doc.select_one("[data-player]"))):
            target = doc.select_one(f'[data-episode-number="{int(number)}"]')
            if not target or not target.get("data-episode", "").isdigit():
                raise InvalidPayloadError("episode missing")
            videos = await self.request_json(
                "GET", "/player/videos/" + target["data-episode"], operation="videos", headers=AJAX
            )
            current = number
        return RawResult(
            self.source,
            "detail",
            dict(slug=slug, page=page.payload, player=player.payload, videos=videos.payload, number=current),
            videos.fetched_at,
            snapshots=page.snapshots + player.snapshots + ([] if videos is player else videos.snapshots),
        )
