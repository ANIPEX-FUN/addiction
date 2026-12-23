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
