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
