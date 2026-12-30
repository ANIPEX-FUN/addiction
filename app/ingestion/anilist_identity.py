"""Persist calendar identities without treating sequels as alternate titles."""

import re
from datetime import date

from sqlalchemy import select, text

from app.domain.models import AnimeExternalId
from app.ingestion.contracts import InvalidPayloadError
from app.ingestion.discovery import normalize
from app.ingestion.identity import COLUMNS, key, prepare
from app.ingestion.mirror import NormalizedExternalId, upsert_anime_bundle

DETAILS = """query ($ids:[Int!]!) {
  Page(perPage:50) {
    media(type:ANIME, id_in:$ids) {
      id idMal title { romaji english native } synonyms startDate { year month day }
      format status episodes coverImage { large }
      relations { edges { relationType node { id } } }
    }
  }
}"""


def title_key(title):
    # Preserve the season number even when switching ordinal conventions.
    return key(re.sub(r"\b(\d+)(?:st|nd|rd|th) season\b", r"season \1", (title or "").casefold()))


def premiere(media):
    start = media.get("startDate") or {}
    try:
        return date(start["year"], start["month"], start["day"]).isoformat()
    except (KeyError, TypeError, ValueError):
        return None


def choose(media, rows):
    names = {title_key(s) for s in [*media["title"].values(), *(media.get("synonyms") or [])]} - {""}
    related = {
        str(edge["node"]["id"])
        for edge in (media.get("relations") or {}).get("edges", [])
        if edge.get("node") and edge["relationType"] in ("PREQUEL", "SEQUEL", "PARENT", "SIDE_STORY")
    }
    candidates = []
    uncertain = False
    start = premiere(media)
    kind = (media.get("format") or "").lower()
    if kind == "tv_short":
        kind = "tv"
    for row in rows:
        ids = row["ids"]
        if related.intersection(ids.get("anilist", ())):
            continue
        shared = names & {title_key(s) for s in [row["title_ru"], row["title_en"], row["title_jp"], *row["aliases"]]}
        if not shared:
            continue
        if kind and row["kind"] and kind != row["kind"]:
            continue
        if start and row["premiere_iso"] and start != str(row["premiere_iso"]):
            continue
        if ids.get("anilist") or (
            media.get("idMal") and any(ids.get(s) and str(media["idMal"]) not in ids[s] for s in ("mal", "shikimori"))
        ):
            continue
        if media.get("episodes") and row["episodes_total"] and media["episodes"] != row["episodes_total"]:
            continue
        if (start and str(row["premiere_iso"]) == start) or (len(shared) >= 2 and kind and kind == row["kind"]):
            candidates.append(row)
        else:
            uncertain = True
    return candidates if candidates or not uncertain else None


async def attach(session, media, owner=None):
    bundle = normalize("anilist", media)
    if not bundle:
        return None
    item = bundle.anime
    fields = item.fields
    start = premiere(media)
    if owner is None:
        if not fields.get("year"):
            return None
        # Fetch only compatible dates. Undated catalog entries can match by two names.
        rows = await session.execute(
            text(
                COLUMNS
                + """
            WHERE a.year=:year AND (CAST(:start AS text) IS NULL OR a.premiere_iso IS NULL
                                    OR a.premiere_iso=:start)
        """
            ),
            {"year": fields["year"], "start": start},
        )
        matches = choose(media, (prepare(row) for row in rows.mappings()))
        if matches is None or len(matches) > 1:
            return None
        if matches:
            owner = matches[0]["id"]
    if owner is not None:
        refs = list(await session.scalars(select(AnimeExternalId).where(AnimeExternalId.anime_id == owner)))
        if not refs or any(
            r.source == ext.source and r.external_id != ext.external_id for r in refs for ext in item.external_ids
        ):
            return None
        anchor = refs[0]
        item.external_ids.append(NormalizedExternalId(anchor.source, anchor.external_id, anchor.id_type))
        # Existing curated metadata must survive a calendar sync.
        item.fields = {}
    else:
        if not start:
            return None
        fields["info"] = {"aired_on": start}
        if media.get("format") == "TV_SHORT":
            fields["kind"] = "tv"
        fields["status"] = {"NOT_YET_RELEASED": "anons", "RELEASING": "ongoing", "FINISHED": "released"}.get(
            media.get("status")
        )
    return await upsert_anime_bundle(session, bundle, match_titles=False)


async def resolve_media(session, client, rows, snapshots):
    media = {m["id"]: m for m in (row["media"] for row in rows)}
    ids = {str(m[k]) for m in media.values() for k in ("id", "idMal") if m.get(k)}
    refs = await session.scalars(
        select(AnimeExternalId).where(
            AnimeExternalId.source.in_(("anilist", "mal", "shikimori")), AnimeExternalId.external_id.in_(ids)
        )
    )
    lookup = {(r.source, r.external_id): r.anime_id for r in refs}
    owners = {}
    missing = []
    for mid, m in sorted(media.items()):
        direct = lookup.get(("anilist", str(mid)))
        via_mal = {lookup[(s, str(m["idMal"]))] for s in ("mal", "shikimori") if (s, str(m.get("idMal"))) in lookup}
        if direct:
            owners[mid] = direct
        elif len(via_mal) == 1:
            owners[mid] = await attach(session, m, via_mal.pop())
        elif not via_mal:
            missing.append(mid)
    for offset in range(0, len(missing), 50):
        batch = missing[offset : offset + 50]
        result = await client.request_json(
            "POST", "/", operation="schedule.identities", json_body={"query": DETAILS, "variables": {"ids": batch}}
        )
        snapshots.extend(result.snapshots)
        if result.payload.get("errors"):
            raise InvalidPayloadError("AniList identity query failed")
        for item in ((result.payload.get("data") or {}).get("Page") or {}).get("media") or []:
            if item["id"] in batch:
                owners[item["id"]] = await attach(session, item)
    # Give titles that only exist on AniList a stable URL without changing curated slugs.
    await session.execute(
        text("""
        UPDATE anime a SET slug='anilist-' || e.external_id
        FROM anime_external_ids e
        WHERE e.source='anilist' AND e.anime_id=a.id AND a.slug IS NULL
          AND e.external_id=ANY(CAST(:ids AS text[]))
          AND NOT EXISTS (SELECT FROM anime b WHERE b.slug='anilist-' || e.external_id)
          AND NOT EXISTS (SELECT FROM anime_redirects r WHERE r.old_slug='anilist-' || e.external_id)
    """),
        {"ids": [str(mid) for mid in owners if owners[mid]]},
    )
    return owners
