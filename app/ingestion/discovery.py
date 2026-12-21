"""Additional anime catalogs. Never replace curated fields from a search snippet."""

from sqlalchemy import select, text

from app.domain.models import Anime, AnimeExternalId
from app.ingestion.contracts import InvalidPayloadError
from app.ingestion.mirror import (
    AnimeBundle,
    NormalizedAnime,
    NormalizedExternalId,
    NormalizedTitle,
    upsert_anime_bundle,
)
from app.ingestion.resilience import ResilientClient

HOSTS = {
    "anilib": "https://api.cdnlibs.org",
    "anilist": "https://graphql.anilist.co",
    "jikan": "https://api.jikan.moe",
    "anixart": "https://api-s.anixsekai.com",
    "dreamcast": "https://dreamerscast.com",
}
