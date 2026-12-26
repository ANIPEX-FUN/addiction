from datetime import timedelta

from app.domain.freshness import utcnow
from app.domain.models import Anime
from app.ingestion.adapters.aniliberty import normalize_release
from app.ingestion.mirror import upsert_anime_bundle
from app.ingestion.profiles import save_profile
