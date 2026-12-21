"""Additional anime catalogs. Never replace curated fields from a search snippet."""

from sqlalchemy import select, text

from app.domain.models import Anime, AnimeExternalId
