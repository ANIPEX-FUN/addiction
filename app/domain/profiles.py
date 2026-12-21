"""Combine public provider data without including private raw responses."""

from collections import defaultdict

from sqlalchemy import or_, select

from app.domain.models import AnimeSection


async def load_sections(session, ids):
    groups = defaultdict(dict)
    if ids:
        stmt = select(AnimeSection).where(
            AnimeSection.anime_id.in_(ids),
            or_(AnimeSection.section.like("profile:%"), AnimeSection.section.in_(("roles", "cast"))),
        )
        for row in await session.scalars(stmt):
            groups[row.anime_id][row.section] = row
    return groups
