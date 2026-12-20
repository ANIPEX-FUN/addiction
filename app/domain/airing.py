"""Resolve release metadata before persisting the row used for filtering and pagination."""

from datetime import date

from app.domain.models import Anime

PRIORITY = {"shikimori": 50, "anilist": 40, "jikan": 30, "kodik": 20, "aniliberty": 10}
