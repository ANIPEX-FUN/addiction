"""Replay only public title metadata from already fetched detail responses."""

import asyncio
import json
import logging
from urllib.parse import urlsplit

from sqlalchemy import select, tuple_
from sqlalchemy.exc import OperationalError

from app.domain.models import AnimeExternalId, RawSnapshot
from app.ingestion.adapters import aniliberty, animego, kodik
from app.ingestion.profiles import SCALARS, clean, compact, save_profile, strings

OPERATIONS = (("kodik", "detail"), ("aniliberty", "anime.release"), ("animego", "detail"))


def parse(source, payload, url):
    if source == "animego":
        match = animego.PATH.fullmatch(urlsplit(url or "").path)
        if not match:
            return
        doc = animego.soup(payload)
        for script in doc.select('script[type="application/ld+json"]'):
            try:
                item = json.loads(script.get_text())
            except ValueError:
                continue
            if not isinstance(item, dict) or item.get("@type") not in ("Movie", "TVSeries", "TVSeason", "CreativeWork"):
                continue
            year = str(item.get("datePublished") or "")[:4]
            alt = strings(item.get("alternateName"))
            yield (
                match[1],
                compact(
                    dict(
                        title_ru=clean(item.get("name")),
                        title_en=alt[0] if alt else None,
                        aliases=alt,
                        kind={"Movie": "movie", "TVSeries": "tv"}.get(item.get("@type")),
                        year=int(year) if year.isdecimal() else None,
                        poster_url=item.get("image") if isinstance(item.get("image"), str) else None,
                        genres=strings(item.get("genre")),
                        description=clean(item.get("description")),
                        language="ru",
                    )
                ),
            )
            return
    elif source == "aniliberty":
        normalized = aniliberty.normalize_release(payload).anime
        f = normalized.fields
        info = f.get("info") or {}
        yield (
            str(payload["id"]),
            compact(
                dict(
                    **{k: f.get(k) for k in (*SCALARS, "genres", "poster_url")},
                    aliases=strings(t.title for t in normalized.titles),
                    language="ru",
                    backdrop_url=info.get("backdrop_url"),
                    score=info.get("score_aniliberty"),
                    votes=info.get("votes_aniliberty"),
                    dubbing_team=[
                        dict(name=p["nickname"], role=(p.get("role") or {}).get("description"))
                        for p in payload.get("members") or []
                        if p.get("nickname")
                    ],
                )
            ),
        )
    elif source == "kodik":
        seen = set()
        for row in payload.get("results", []):
            data = row.get("material_data") or {}
            group = row.get("shikimori_id") or row.get("id")
            if not data or group in seen or not row.get("id"):
                continue
            seen.add(group)
            f = kodik.normalize({"results": [row]})[0].anime.fields
