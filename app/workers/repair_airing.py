"""Reconcile catalog rows with saved profiles. Preview by default, persist with --apply."""

import argparse
import asyncio
from collections import Counter

from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.core.db import create_engine, create_session_factory
from app.domain.airing import PRIORITY, apply_airing
from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeSection


async def repair(factory, persist=False):
    today = utcnow().date()
    counts = Counter()
    cursor = 0
    async with factory() as session:
        end = await session.scalar(select(func.max(Anime.id))) or 0
    while cursor < end:
        async with factory.begin() as session:
            stmt = (
                select(Anime.id, Anime.year, Anime.status, Anime.released_on, Anime.info)
                .where(Anime.id > cursor, Anime.id <= end)
                .order_by(Anime.id)
                .limit(100)
            )
            rows = (await session.execute(stmt.with_for_update() if persist else stmt)).all()
            if not rows:
                break
            cursor = rows[-1].id
            fields = ("year", "aired_on", "released_on", "status")
            profiles = {}
