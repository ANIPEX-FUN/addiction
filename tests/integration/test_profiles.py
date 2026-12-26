from datetime import timedelta

import httpx

from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId
from app.ingestion.profiles import from_anilist, save_profile
from app.workers.enrichment import shiki_batch
