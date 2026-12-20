"""Resolve release metadata before persisting the row used for filtering and pagination."""

from datetime import date

from app.domain.models import Anime

PRIORITY = {"shikimori": 50, "anilist": 40, "jikan": 30, "kodik": 20, "aniliberty": 10}


def as_date(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def apply_airing(anime: Anime, source: str, data: dict, today: date) -> None:
    info = dict(anime.info or {})
    owners = dict(info.get("airing_sources") or {})

    def accepts(field):
        return PRIORITY.get(source, 0) >= PRIORITY.get(owners.get(field), 0)

    start = as_date(data.get("aired_on"))
    end = as_date(data.get("released_on"))
    year = data.get("year")
    if start and accepts("aired_on"):
        info["aired_on"] = start.isoformat()
        owners["aired_on"] = source
    if end and accepts("released_on"):
        anime.released_on = end
        owners["released_on"] = source
    if type(year) is int and 0 < year < 32768 and accepts("year"):
        anime.year = year
        owners["year"] = source
    if data.get("status") and accepts("status"):
        anime.status = data["status"]
        owners["status"] = source

    # Season labels can refer to January despite a December premiere.
    premiere = as_date(info.get("aired_on"))
    if premiere:
        anime.year = premiere.year
    if (anime.year and anime.year > today.year) or (premiere and premiere > today):
        anime.status = "anons"
    elif anime.status in ("released", "finished") and anime.released_on and anime.released_on > today:
        anime.status = "ongoing" if premiere or info.get("episodes_aired") else "anons"
    if owners:
        info["airing_sources"] = owners
    if info != anime.info:
        anime.info = info
