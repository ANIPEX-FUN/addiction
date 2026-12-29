"""Conservative identity checks shared by live imports and catalog repair."""

import re
from collections import defaultdict
from datetime import date as calendar_date

from sqlalchemy import text

SINGLE = {"mal", "shikimori", "anilist", "jikan", "aniliberty", "animego", "anilib", "anixart", "dreamcast"}
NAMES = ("title_ru", "title_en", "title_jp")
COLUMNS = """SELECT a.id, a.year, a.kind, a.episodes_total, a.title_ru, a.title_en, a.title_jp,
    a.premiere_iso, ARRAY(SELECT t.title FROM anime_titles t WHERE t.anime_id=a.id) aliases,
    ARRAY(SELECT e.source || '=' || e.external_id FROM anime_external_ids e WHERE e.anime_id=a.id) refs
    FROM anime a"""


def key(name):
    return re.sub(r"[\s.,:!?'’\-–—]+", "", (name or "").casefold().replace("ё", "е"))


def prepare(row):
    data = dict(row)
    data["names"] = {key(data.get(k)) for k in NAMES} - {""}
    data["all_names"] = data["names"] | {key(t) for t in data.get("aliases", []) if t}
    refs = defaultdict(set)
    for ref in data["refs"]:
        source, value = ref.split("=", 1)
        refs[source].add(value)
    data["ids"] = dict(refs)
    return data


def evidence(a, b):
    left, right = a["ids"], b["ids"]
    # Several voice releases may already be linked on one side. Never join
    # two independently sourced AniLiberty releases by their names.
    if any(len(left.get(s, set()) | right.get(s, set())) > 1 for s in SINGLE - {"aniliberty"}):
        return None
    if "aniliberty" in left and "aniliberty" in right and left["aniliberty"] != right["aniliberty"]:
        return None
    for field in ("year", "kind", "episodes_total"):
        if a.get(field) and b.get(field) and a[field] != b[field]:
            return None
    if not a.get("year") or not b.get("year"):
        return None
    shared = (a["names"] & b["all_names"]) | (b["names"] & a["all_names"])
    if not shared:
        return None
    cross = (left.get("mal", set()) & right.get("shikimori", set())) or (
        right.get("mal", set()) & left.get("shikimori", set())
    )
    date = a.get("premiere_iso") and b.get("premiere_iso")
    if date and a["premiere_iso"] != b["premiere_iso"]:
        if not (
            cross
            and len(a["names"] & b["names"]) == 3
            and a.get("kind") == b.get("kind") == "tv"
            and a.get("episodes_total")
            and b.get("episodes_total")
        ):
            return None
        try:
            delta = calendar_date.fromisoformat(str(a["premiere_iso"])) - calendar_date.fromisoformat(
                str(b["premiere_iso"])
            )
        except ValueError:
            return None
        if abs(delta.days) != 1:
            return None
        return "MAL/Shikimori + three titles + series metadata + one-day offset"
    if cross and (date or (a.get("kind") and b.get("kind"))):
        return "MAL/Shikimori + title + year"
    if not all(x.get("kind") and (x.get("episodes_total") or 0) > 0 for x in (a, b)):
        return None
    if date or len(shared) >= 2:
        return "title + year + format + episodes + date/second title"
    return None


async def match_import(session, fields, refs, titles):
    if not fields.get("year") or not refs:
        return None
    incoming = prepare(
        dict(
            fields,
            refs=[f"{r.source}={r.external_id}" for r in refs],
            aliases=[t.title for t in titles],
            premiere_iso=(fields.get("info") or {}).get("aired_on"),
        )
    )
    if not incoming["names"]:
        return None
    if not fields.get("kind") and not incoming["ids"].keys() & {"shikimori", "mal"}:
        return None
    rows = await session.execute(
        text(
            COLUMNS
            + """
        WHERE a.year=:year AND (CAST(:kind AS text) IS NULL OR a.kind IS NULL OR a.kind=:kind)
        AND (CAST(:episodes AS integer) IS NULL OR a.episodes_total IS NULL OR a.episodes_total=:episodes)
    """
        ),
        {"year": fields["year"], "kind": fields.get("kind"), "episodes": fields.get("episodes_total")},
    )
    matches = [r["id"] for r in rows.mappings() if evidence(incoming, prepare(r))]
    return matches[0] if len(matches) == 1 else None
