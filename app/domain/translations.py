"""Display names for studios. Playback IDs and provider labels stay intact."""

from sqlalchemy import case, func

from app.domain.models import Translation

LIBERTY = "AniLiberty (AniLibria)"
GROUPS = {
    LIBERTY: ("AniLiberty", "AniLibria", "AniLibria.TV", "AniLibria.TV Old"),
    "AniLiberty.Subtitles": ("AniLibria.Subtitles",),
    "DreamCast": ("Dream Cast",),
    "LightFamily": ("Light Family",),
    "AlexFilm": (),
    "AniMedia": (),
    "AnimeGroup": (),
    "AnimeReactor": (),
    "KANSAI": (),
    "MiraiDUB": (),
    "Оригинал": (),
}


def key(name):
    return name.lower().replace(" ", "")


ALIASES = {key(alias): name for name, labels in GROUPS.items() for alias in (name, *labels)}


def display_name(name):
    return ALIASES.get(key(name), name.strip()) if name else name


def studio_key():
    return func.replace(func.lower(Translation.name), " ", "")


def studio_matches(name):
    canonical = display_name(name)
    return studio_key().in_([key(alias) for alias in (canonical, *GROUPS.get(canonical, ()))])


def directory_name():
    return case(ALIASES, value=studio_key(), else_=func.trim(Translation.name))
