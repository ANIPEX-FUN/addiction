from datetime import timedelta

from app.domain.freshness import utcnow
from app.domain.models import Anime
from app.ingestion.adapters.aniliberty import normalize_release
from app.ingestion.mirror import upsert_anime_bundle
from app.ingestion.profiles import save_profile


async def test_airing_priority_and_future_pagination(app, client):
    today = utcnow().date()
    future = today.year + 1
    raw = dict(id=11, name={"main": "Show"}, year=future, is_ongoing=False, is_in_production=False, episodes=[])
    bundle = normalize_release(raw)
