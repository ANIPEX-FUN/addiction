from datetime import timedelta

import httpx

from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId
