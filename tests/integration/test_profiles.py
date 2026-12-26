from datetime import timedelta

import httpx

from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId
from app.ingestion.profiles import from_anilist, save_profile
from app.workers.enrichment import shiki_batch
from app.workers.profile_archive import parse


async def test_profiles(app, client):
    factory = app.state.session_factory
    async with factory.begin() as s:
        s.add_all([Anime(title_ru="Пример", description="Оригинал"), Anime(title_ru="Пример")])
        await s.flush()
