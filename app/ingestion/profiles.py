"""Public, normalized title data. Credentials, streams and user fields stay out of profiles."""

import re
from collections.abc import Iterable
from datetime import date
from html import unescape

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.domain.airing import apply_airing
from app.domain.freshness import utcnow
from app.domain.genres import media_tags
from app.domain.models import Anime, AnimeExternalId, AnimeSection, AnimeTitle
from app.domain.ratings import distribution_total
from app.ingestion.mirror import NormalizedExternalId, _lock_external_ids, merge_catalog, merge_info

SCALARS = (
    "title_ru",
    "title_en",
    "title_jp",
    "year",
    "season",
    "kind",
    "status",
    "description",
    "episodes_total",
    "episode_duration",
)
INFO = ("country", "rating", "aired_on", "backdrop_url", "franchise", "screenshots", "trailers", "episodes_aired")


def clean(value):
    if not isinstance(value, str):
        return None
    return unescape(re.sub(r"<[^>]*>", "", re.sub(r"<br\s*/?>", "\n", value, flags=re.I))).strip() or None


def strings(values):
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, Iterable) or isinstance(values, dict):
        return []
    return list(dict.fromkeys(v.strip() for v in values or [] if isinstance(v, str) and v.strip()))


def iso(parts):
    try:
        return date(parts["year"], parts["month"], parts["day"]).isoformat()
    except (TypeError, ValueError, KeyError):
        return None


def compact(data):
    return {k: v for k, v in data.items() if v is not None and v not in ("", [], {})}


def from_anilist(m):
    titles = m.get("title") or {}
    start = m.get("startDate") or {}
    trailer = m.get("trailer") or {}
    trailers = []
    if trailer.get("site") == "youtube" and re.fullmatch(r"[\w-]{11}", trailer.get("id") or ""):
        trailers = [
            dict(
                kind="trailer",
                url="https://www.youtube.com/watch?v=" + trailer["id"],
                image_url=trailer.get("thumbnail"),
            )
        ]
    characters = []
    for edge in (m.get("characters") or {}).get("edges", []):
        node = edge["node"]
        characters.append(
            dict(
                anilist_id=node["id"],
                name=node["name"]["full"],
                role=edge.get("role"),
                image_url=(node.get("image") or {}).get("large"),
                seiyuu=[
                    dict(id=v["id"], name=v["name"]["full"], image_url=(v.get("image") or {}).get("large"))
                    for v in edge.get("voiceActors") or []
                ],
            )
        )
    staff = [
        dict(kind="person", anilist_id=e["node"]["id"], name=e["node"]["name"]["full"], roles=[e["role"]])
        for e in (m.get("staff") or {}).get("edges", [])
    ]
    related = [
        dict(
            anilist_id=e["node"]["id"],
            mal_id=e["node"].get("idMal"),
            type=e["node"]["type"],
            title=e["node"]["title"]["romaji"],
            relation=e["relationType"],
        )
        for e in (m.get("relations") or {}).get("edges", [])
    ]
    return compact(
        dict(
            title_en=titles.get("english") or titles.get("romaji"),
            title_jp=titles.get("native"),
            aliases=strings([*titles.values(), *(m.get("synonyms") or [])]),
            description=clean(m.get("description")),
            language="en",
            country=m.get("countryOfOrigin"),
            year=start.get("year"),
            season=(m.get("season") or "").lower(),
            aired_on=iso(start),
            released_on=iso(m.get("endDate")),
            kind=(m.get("format") or "").lower(),
            status={"FINISHED": "released", "RELEASING": "ongoing", "NOT_YET_RELEASED": "anons"}.get(m.get("status")),
            episodes_total=m.get("episodes"),
            episode_duration=m.get("duration"),
            genres=media_tags(m),
            tags=strings(t.get("name") for t in m.get("tags") or [] if not t.get("isMediaSpoiler")),
            studios=strings(n.get("name") for n in (m.get("studios") or {}).get("nodes", [])),
            source_material=m.get("source"),
            website=m.get("siteUrl"),
            external_links=[
                dict(site=e.get("site"), url=e["url"], type=e.get("type"))
                for e in m.get("externalLinks") or []
                if str(e.get("url") or "").startswith("https://")
            ],
            next_episode=m.get("nextAiringEpisode"),
            backdrop_url=m.get("bannerImage"),
            poster_url=(m.get("coverImage") or {}).get("extraLarge"),
            trailers=trailers,
            score=m["averageScore"] / 10 if m.get("averageScore") else None,
            votes=distribution_total((m.get("stats") or {}).get("scoreDistribution"), "amount"),
            popularity=m.get("popularity"),
            favorites=m.get("favourites"),
            staff=staff,
            characters=characters,
            related=related,
        )
    )


def from_shiki(m):
    staff = []
    characters = []
    for field, kind, items in (("personRoles", "person", staff), ("characterRoles", "character", characters)):
        for edge in m.get(field) or []:
            if node := edge.get(kind):
                items.append(
                    dict(
                        kind=kind,
                        shikimori_id=int(node["id"]),
                        name=node.get("name"),
                        russian=node.get("russian"),
                        roles=edge.get("rolesEn") or [],
                        roles_ru=edge.get("rolesRu") or [],
                    )
                )
    related = [
        dict(
            shikimori_id=int(e["anime"]["id"]),
            title=e["anime"].get("russian") or e["anime"].get("name"),
            relation=e.get("relationKind"),
        )
        for e in m.get("related") or []
        if e.get("anime")
    ]
    start = m.get("airedOn") or {}
    return compact(
        dict(
            title_ru=m.get("russian"),
            title_en=m.get("english") or m.get("name"),
            title_jp=m.get("japanese"),
            aliases=strings([m.get("name"), m.get("english"), m.get("japanese"), *(m.get("synonyms") or [])]),
            year=start.get("year"),
            aired_on=iso(start),
            released_on=iso(m.get("releasedOn")),
            description=clean(m.get("description")),
            language="ru",
            kind=m.get("kind"),
            status=m.get("status"),
            rating=m.get("rating"),
            episodes_total=m.get("episodes"),
            episodes_aired=m.get("episodesAired"),
            episode_duration=m.get("duration"),
            score=m.get("score"),
            franchise=m.get("franchise"),
            poster_url=(m.get("poster") or {}).get("originalUrl"),
            genres=strings(g.get("russian") or g.get("name") for g in m.get("genres") or []),
            studios=strings(s.get("name") for s in m.get("studios") or []),
            screenshots=[
                dict(original=s["originalUrl"], preview=s.get("x332Url"))
                for s in m.get("screenshots") or []
                if s.get("originalUrl")
            ],
            trailers=[
                v for v in m.get("videos") or [] if v.get("kind") in ("pv", "trailer", "teaser", "cm") and v.get("url")
            ],
            staff=staff,
            characters=characters,
            related=related,
        )
    )


async def save_profile(session, anime_id, source, data, refs=None, fetched_at=None):
    """Merge under a row lock. Never reassign a provider ID or replace a newer snapshot."""
    if not compact(data):
        return False
    now = fetched_at or utcnow()
    await _lock_external_ids(
        session,
        [
            NormalizedExternalId(provider, str(ref))
            for provider, ref in sorted((refs or {}).items())
            if ref and str(ref).isdecimal()
        ],
    )
    anime = await session.scalar(
        select(Anime).where(Anime.id == anime_id).with_for_update().execution_options(populate_existing=True)
    )
    if not anime:
        return False
    section = "profile:" + source
    previous = await session.get(AnimeSection, (anime_id, section))
    if previous and previous.fetched_at >= now:
        return False
    for provider, ref in sorted((refs or {}).items()):
        if not ref or not str(ref).isdigit() or int(ref) <= 0:
            continue
        owned = await session.scalar(
            select(AnimeExternalId.anime_id).where(
                AnimeExternalId.source == provider, AnimeExternalId.external_id == str(ref)
            )
        )
        other = await session.scalar(
            select(AnimeExternalId.external_id).where(
                AnimeExternalId.source == provider, AnimeExternalId.anime_id == anime_id
            )
        )
        if owned not in (None, anime_id) or other not in (None, str(ref)):
            return False
    for provider, ref in sorted((refs or {}).items()):
        if ref and str(ref).isdigit() and int(ref) > 0:
            stmt = insert(AnimeExternalId).values(
                anime_id=anime_id, source=provider, external_id=str(ref), id_type="id"
            )
            await session.execute(stmt.on_conflict_do_nothing())
    data = compact(data)
    if previous:
        previous.data = {**previous.data, **data}
        previous.fetched_at = now
    else:
        session.add(AnimeSection(anime_id=anime_id, section=section, data=data, fetched_at=now))
    apply_airing(anime, source, data, utcnow().date())
    for key in SCALARS:
        if key in ("status", "year"):
            continue
        value = data.get(key)
        if not value or getattr(anime, key):
            continue
        if key == "description" and data.get("language") != "ru":
            continue
        if key in {"episodes_total", "episode_duration", "year"} and (type(value) is not int or not 0 < value < 32768):
            continue
        setattr(anime, key, value)
    if not anime.studios and data.get("studios"):
        anime.studios = data["studios"]
    aliases = strings([*(data.get("aliases") or []), data.get("title_en"), data.get("title_jp"), data.get("title_ru")])
    if aliases:
        known = set(await session.scalars(select(AnimeTitle.title).where(AnimeTitle.anime_id == anime_id)))
        additions = [
            dict(anime_id=anime_id, title=t, lang="und", kind="synonym")
            for t in aliases
            if t not in known and len(t) < 512
        ]
        if additions:
            await session.execute(insert(AnimeTitle).values(additions).on_conflict_do_nothing())
    info = {k: data[k] for k in INFO if data.get(k) and not anime.info.get(k)}
    if source in {"anilist", "jikan", "shikimori", "aniliberty"}:
        key = "mal" if source == "jikan" else source
        for metric in ("score", "votes"):
            if data.get(metric) and (source != "shikimori" or not anime.info.get("score_shikimori")):
                info[f"{metric}_{key}"] = data[metric]
    await session.flush()
    await merge_catalog(session, anime_id, source, data.get("genres"), data.get("poster_url"))
    await merge_info(session, anime_id, info)
    return True
