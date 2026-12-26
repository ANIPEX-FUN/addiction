from datetime import timedelta

from app.domain.freshness import utcnow
from app.domain.models import Anime
from app.ingestion.adapters.aniliberty import normalize_release
