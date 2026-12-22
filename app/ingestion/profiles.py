"""Public, normalized title data. Credentials, streams and user fields stay out of profiles."""

import re
from collections.abc import Iterable
from datetime import date
from html import unescape

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.domain.airing import apply_airing
from app.domain.freshness import utcnow
from app.domain.genres import media_tags
from app.domain.models import Anime, AnimeExternalId, AnimeSection, AnimeTitle
from app.domain.ratings import distribution_total
from app.ingestion.mirror import NormalizedExternalId, _lock_external_ids, merge_catalog, merge_info

SCALARS = (
    "title_ru",
    "title_en",
    "title_jp",
    "year",
    "season",
    "kind",
    "status",
    "description",
    "episodes_total",
    "episode_duration",
)
