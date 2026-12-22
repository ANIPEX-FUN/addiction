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
