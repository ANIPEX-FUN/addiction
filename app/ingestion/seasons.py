"""Seasonal catalog imports. A season assignment does not imply a broadcast time."""

import asyncio

from sqlalchemy import select, text

from app.domain.airing import as_date
from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId
from app.ingestion.anilist_identity import premiere
from app.ingestion.contracts import InvalidPayloadError
from app.ingestion.discovery import HOSTS, normalize
from app.ingestion.identity import match_import
from app.ingestion.mirror import (
    FRESH_SEASON,
    STALE_SEASON,
    NormalizedExternalId,
    set_freshness,
    upsert_anime_bundle,
    write_raw_snapshots,
)
from app.ingestion.resilience import ResilientClient

QUERY = """query ($year:Int!, $season:MediaSeason!, $page:Int!) {
  Page(page:$page, perPage:50) {
    pageInfo { hasNextPage }
    media(type:ANIME, seasonYear:$year, season:$season, isAdult:false, sort:ID) {
      id idMal title { romaji english native } synonyms startDate { year month day }
      format status episodes coverImage { large }
    }
  }
}"""

STATUS = {
    "NOT_YET_RELEASED": "anons",
    "RELEASING": "ongoing",
    "FINISHED": "released",
    "Not yet aired": "anons",
    "Currently Airing": "ongoing",
    "Finished Airing": "released",
}


async def fetch_season(client, source, year, season):
    name = "fall" if season == "autumn" else season
    rows, snapshots = {}, []
    page = 1
    while True:
        if source == "anilist":
            variables = {"year": year, "season": name.upper(), "page": page}
            result = await client.request_json(
                "POST", "/", operation="season.list", json_body={"query": QUERY, "variables": variables}
            )
            if result.payload.get("errors"):
                raise InvalidPayloadError("AniList season query failed")
            data = result.payload["data"]["Page"]
            items, more = data["media"], data["pageInfo"]["hasNextPage"]
            key = "id"
        else:
            result = await client.request_json(
                "GET", f"/v4/seasons/{year}/{name}", operation="season.list", params={"page": page, "sfw": "true"}
            )
            items, more = result.payload["data"], result.payload["pagination"]["has_next_page"]
            key = "mal_id"
        snapshots.extend(result.snapshots)
        previous = len(rows)
        rows.update((item[key], item) for item in items)
        if not more:
            return list(rows.values()), snapshots
        if previous == len(rows):
            raise InvalidPayloadError(f"{source} season page did not advance")
        page += 1


def season_bundle(source, row, year, season):
    bundle = normalize(source, row)
    if not bundle:
        return None
    fields = bundle.anime.fields
    start = premiere(row) if source == "anilist" else str((row.get("aired") or {}).get("from") or "")[:10]
    info = {f"{source}_season": f"{year}:{season}"}
    if as_date(start):
        info["aired_on"] = start
    fields.update(season=season, year=fields.get("year") or year, info=info, status=STATUS.get(row.get("status")))
    if row.get("format") == "TV_SHORT":
        fields["kind"] = "tv"
    if row.get("type") == "TV Special":
        fields["kind"] = "tv_special"
    return bundle


async def import_title(session, bundle):
    item = bundle.anime
    refs = {r.source: r.external_id for r in item.external_ids}
    # MAL IDs also identify Shikimori records, but never invent a Shikimori link.
    anchors = dict(refs)
    if "mal" in refs:
        anchors["shikimori"] = refs["mal"]
    matches = await session.scalars(
        select(AnimeExternalId).where(
            AnimeExternalId.source.in_(anchors.keys()), AnimeExternalId.external_id.in_(anchors.values())
        )
    )
    owners = {r.anime_id for r in matches if anchors[r.source] == r.external_id}
    if len(owners) > 1:
        return None
    owner = next(iter(owners), None)
    if owner is None:
        owner = await match_import(session, item.fields, item.external_ids, item.titles)
    if owner:
        existing = list(await session.scalars(select(AnimeExternalId).where(AnimeExternalId.anime_id == owner)))
        if not existing or any(r.source in anchors and anchors[r.source] != r.external_id for r in existing):
            return None
        anchor = existing[0]
        item.external_ids.append(NormalizedExternalId(anchor.source, anchor.external_id, anchor.id_type))
        anime = await session.get(Anime, owner)
        item.fields = {k: v for k, v in item.fields.items() if k == "info" or not getattr(anime, k)}
        if (anime.info or {}).get("aired_on"):
            item.fields["info"].pop("aired_on", None)
    if not owner or not anime.slug:
        item.fields["slug"] = f"{bundle.source}-{refs[bundle.source]}"
    return await upsert_anime_bundle(session, bundle, match_titles=False)


async def lock_season(session, year):
    # Wait within the worker deadline without exceeding the SQL statement timeout.
    while not await session.scalar(text("SELECT pg_try_advisory_xact_lock(72119, :year)"), {"year": year}):
        await asyncio.sleep(0.1)


async def sync_season(context, job):
    from app.workers.handlers import _execute, _season_payload

    year, season = await _season_payload(job)
    source = context.source
    client = ResilientClient(
        source=source,
        base_url=context.settings.jikan_base_url if source == "jikan" else HOSTS[source],
        session_factory=context.session_factory,
        settings=context.settings,
        transport=context.transport,
    )

    async def work(adapter, session):
        rows, snapshots = await fetch_season(adapter, source, year, season)
        now = utcnow()
        bundles = [b for row in rows if (b := season_bundle(source, row, year, season))]
        # Serialize overlapping imports after the network calls, before resolving owners.
        await lock_season(session, year)
        for bundle in sorted(bundles, key=lambda b: b.anime.external_ids[0].external_id):
            await import_title(session, bundle)
        await write_raw_snapshots(session, snapshots)
        await set_freshness(
            session,
            entity_type="season",
            entity_key=f"{year}:{season}",
            source=source,
            fresh_ttl=FRESH_SEASON,
            stale_ttl=STALE_SEASON,
            now=now,
        )
        return {"operation": "sync_season"}

    await _execute(context, client, work, timeout_s=90)
