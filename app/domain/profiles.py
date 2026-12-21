"""Combine public provider data without including private raw responses."""

from collections import defaultdict

from sqlalchemy import or_, select

from app.domain.models import AnimeSection


async def load_sections(session, ids):
    groups = defaultdict(dict)
    if ids:
        stmt = select(AnimeSection).where(
            AnimeSection.anime_id.in_(ids),
            or_(AnimeSection.section.like("profile:%"), AnimeSection.section.in_(("roles", "cast"))),
        )
        for row in await session.scalars(stmt):
            groups[row.anime_id][row.section] = row
    return groups


def profiles(sections):
    return {
        key.removeprefix("profile:"): row
        for key, row in sorted(sections.items())
        if key.startswith("profile:") and row.data
    }


def enrich_detail(item, sections):
    records = profiles(sections)
    data = {name: row.data for name, row in records.items()}
    shiki = data.get("shikimori", {})
    ani = data.get("anilist", {})
    item["metadata_sources"] = list(data)
    item["source_material"] = ani.get("source_material") or data.get("jikan", {}).get("source_material")
    item["tags"] = ani.get("tags", [])
    item["descriptions_by_source"] = {name: d["description"] for name, d in data.items() if d.get("description")}
    if not item.get("description"):
        item["description"] = next(
            (d["description"] for d in data.values() if d.get("language") == "ru" and d.get("description")),
            ani.get("description") or data.get("jikan", {}).get("description"),
        )
    item["posters_by_source"] = {name: d["poster_url"] for name, d in data.items() if d.get("poster_url")}
    item["dubbing_team"] = data.get("aniliberty", {}).get("dubbing_team", [])
    item["related_titles"] = shiki.get("related") or ani.get("related") or []
    roles = sections["roles"].data.get("items", []) if "roles" in sections else []
    cast = sections["cast"].data.get("items", []) if "cast" in sections else []
    item["staff"] = [p for p in roles if p.get("kind") == "person"] or shiki.get("staff") or ani.get("staff") or None
    item["characters"] = (
        cast
        or ani.get("characters")
        or [p for p in roles if p.get("kind") == "character"]
        or shiki.get("characters")
        or None
    )
    item["seiyuu"] = (
        list({v["id"]: v for c in (cast or ani.get("characters") or []) for v in c.get("seiyuu") or []}.values())
        or None
    )
    for field, key in (("screenshots", "original"), ("trailers", "url")):
        result = list(item.get(field) or [])
        seen = {entry.get(key) for entry in result if isinstance(entry, dict)}
        for d in data.values():
            for entry in d.get(field) or []:
                if entry.get(key) and entry[key] not in seen:
                    seen.add(entry[key])
                    result.append(entry)
        item[field] = result
    return item
