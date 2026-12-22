"""Адаптеры реальных источников (AniLiberty, Shikimori, AnimeGO, Kodik)."""

from app.ingestion.adapters.aniliberty import AniLibertyAdapter
from app.ingestion.adapters.shikimori import ShikimoriAdapter

__all__ = ["AniLibertyAdapter", "ShikimoriAdapter"]
