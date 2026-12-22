"""Shared refresh policy for detail jobs and on-demand archive reads."""

from datetime import date, timedelta

from sqlalchemy import and_, case, or_

from app.domain.models import Anime

ONGOING = timedelta(minutes=25)
ANNOUNCED = timedelta(hours=6)
DAILY = timedelta(days=1)
ARCHIVE = timedelta(days=7)
RECENT = timedelta(days=90)
ANNOUNCEMENTS = ("anons", "announced", "upcoming")


def interval(anime: Anime, today: date) -> timedelta:
    if anime.status == "ongoing":
        return ONGOING
    if anime.status in ANNOUNCEMENTS:
        return ANNOUNCED
    if anime.released_on:
        recent = anime.released_on >= today - RECENT
    else:
        recent = anime.year is not None and anime.year >= (today - RECENT).year
    return DAILY if recent else ARCHIVE


def periodic_interval(today: date):
    """SQL equivalent of interval, with NULL for on-demand titles."""
    cutoff = today - RECENT
    return case(
        (Anime.status == "ongoing", ONGOING),
        (Anime.status.in_(ANNOUNCEMENTS), ANNOUNCED),
        (or_(Anime.released_on >= cutoff, and_(Anime.released_on.is_(None), Anime.year >= cutoff.year)), DAILY),
    )
