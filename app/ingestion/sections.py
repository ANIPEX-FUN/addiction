"""On-demand Shikimori graph and AniList cast, executed by metadata workers."""

from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.domain.genres import media_tags, normalize
from app.domain.models import AnimeExternalId, AnimeSection
from app.domain.ratings import distribution_total
from app.ingestion.adapters.shikimori import SITE_URL, absolute_url
from app.ingestion.contracts import InvalidPayloadError, UpstreamError
from app.ingestion.mirror import merge_catalog, merge_info, write_raw_snapshots
from app.ingestion.resilience import ResilientClient

CAST_QUERY = """
query ($mal:Int!, $page:Int!) {
  Media(idMal:$mal, type:ANIME) {
    id countryOfOrigin bannerImage averageScore genres coverImage { extraLarge } tags { name rank isMediaSpoiler }
    stats { scoreDistribution { amount } }
    characters(page:$page,perPage:25,sort:[ROLE,RELEVANCE]) {
      pageInfo { hasNextPage }
      edges { role node { id name { full } image { large } }
        voiceActors(language:JAPANESE) { id name { full } image { large } } }
    }
  }
}
"""


def normalize_section(section, payload):
    if section == "franchise":
        if not isinstance(payload, dict) or not isinstance(payload.get("nodes"), list):
            raise InvalidPayloadError("Invalid franchise")
        items = [
            dict(
                shikimori_id=n["id"],
                title=n.get("name"),
                year=n.get("year"),
                kind=n.get("kind"),
                date=n.get("date"),
                poster_url=absolute_url(n.get("image_url"), SITE_URL),
            )
            for n in payload["nodes"]
        ]
        links = [{k: v[k] for k in ("source_id", "target_id", "relation")} for v in payload.get("links", [])]
        return dict(items=items, links=links)
    if not isinstance(payload, list):
        raise InvalidPayloadError("Invalid section")
    items = []
    for row in payload:
        if section == "roles":
            for kind in ("person", "character"):
                if person := row.get(kind):
                    items.append(
                        dict(
                            kind=kind,
                            shikimori_id=person["id"],
                            name=person.get("name"),
                            russian=person.get("russian"),
                            roles=row.get("roles", []),
                            image_url=absolute_url((person.get("image") or {}).get("original"), SITE_URL),
                        )
                    )
            continue
        anime = row.get("anime") if section == "related" else row
        if anime:
            items.append(
                dict(
                    shikimori_id=anime["id"],
                    title=anime.get("russian") or anime.get("name"),
                    kind=anime.get("kind"),
                    aired_on=anime.get("aired_on"),
                    relation=row.get("relation"),
                    poster_url=absolute_url((anime.get("image") or {}).get("original"), SITE_URL),
                )
            )
    return dict(items=items)


async def sync_section(context, job):
    from app.workers.handlers import _execute

    section = job.payload["section"]
    if context.source == "jikan" and section != "mal_score":
        raise InvalidPayloadError("Unsupported Jikan section")
    if section not in ("related", "similar", "roles", "franchise", "cast", "mal_score"):
        raise InvalidPayloadError("Unsupported section")
    anime_id = int(job.payload["anime_id"])
    cast = section == "cast"
    page = int(job.payload.get("page", 1))
    if not 1 <= page <= 100:
        raise InvalidPayloadError("Invalid page")
    storage_key = f"cast-{page}" if cast and page > 1 else section
    mal_score = section == "mal_score"
    source = {"cast": "anilist", "mal_score": "jikan"}.get(section, "shikimori")
    urls = {"anilist": "https://graphql.anilist.co", "jikan": context.settings.jikan_base_url}
    settings = context.settings
    if mal_score:
        settings = settings.model_copy(update={"upstream_max_attempts": 1})
    adapter = ResilientClient(
        source=source,
        base_url=urls.get(source, settings.shikimori_base_url),
        settings=settings,
        session_factory=context.session_factory,
        transport=context.transport,
    )

    async def work(client, session):
        external = await session.scalar(
            select(AnimeExternalId.external_id).where(
                AnimeExternalId.anime_id == anime_id,
                AnimeExternalId.source == ("mal" if cast or mal_score else "shikimori"),
            )
        )
        if not external or not external.isdecimal():
            raise InvalidPayloadError("Missing source ID")
        if mal_score:
            result = await client.request_json("GET", f"/v4/anime/{external}", operation="anime.mal_score")
            media = result.payload.get("data") or {}
            if str(media.get("mal_id")) != external:
                raise InvalidPayloadError("Mismatched MAL ID")
            labels = [
                g.get("name")
                for field in ("genres", "themes", "demographics", "explicit_genres")
                for g in media.get(field) or []
            ]
            await merge_catalog(
                session,
                anime_id,
                "jikan",
                normalize(labels, known_only=True),
                ((media.get("images") or {}).get("jpg") or {}).get("large_image_url"),
            )
            score = media.get("score")
            if score is not None and not (isinstance(score, (int, float)) and 0 <= score <= 10):
                raise InvalidPayloadError("Invalid MAL score")
            await merge_info(session, anime_id, {"score_mal": score, "votes_mal": media.get("scored_by")})
            data = {"score": score}
        elif cast:
            result = await client.request_json(
                "POST",
                "/",
                operation="anime.cast",
                json_body={"query": CAST_QUERY, "variables": {"mal": int(external), "page": page}},
            )
            if result.payload.get("errors"):
                raise UpstreamError("AniList query failed")
            media = result.payload["data"].get("Media") or {}
            await merge_catalog(
                session, anime_id, "anilist", media_tags(media), (media.get("coverImage") or {}).get("extraLarge")
            )
            chars = media.get("characters") or {}
            data = dict(
                items=[
                    dict(
                        anilist_id=e["node"]["id"],
                        name=e["node"]["name"]["full"],
                        image_url=(e["node"].get("image") or {}).get("large"),
                        role=e.get("role"),
                        seiyuu=[
                            dict(id=v["id"], name=v["name"]["full"], image_url=(v.get("image") or {}).get("large"))
                            for v in e["voiceActors"]
                        ],
                    )
                    for e in chars.get("edges", [])
                ],
                has_more=(chars.get("pageInfo") or {}).get("hasNextPage", False),
            )
            await merge_info(
                session,
                anime_id,
                dict(
                    origin=media.get("countryOfOrigin"),
                    backdrop_url=media.get("bannerImage"),
                    votes_anilist=distribution_total((media.get("stats") or {}).get("scoreDistribution"), "amount"),
                    score_anilist=media["averageScore"] / 10 if media.get("averageScore") else None,
                ),
            )
            if media.get("id"):
                await session.execute(
                    insert(AnimeExternalId)
                    .values(anime_id=anime_id, source="anilist", id_type="id", external_id=str(media["id"]))
                    .on_conflict_do_nothing()
                )
        else:
            result = await client.request_json("GET", f"/api/animes/{external}/{section}", operation="anime." + section)
            data = normalize_section(section, result.payload)
        await write_raw_snapshots(session, result.snapshots)
        stmt = insert(AnimeSection).values(
            anime_id=anime_id, section=storage_key, data=data, fetched_at=result.fetched_at
        )
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["anime_id", "section"], set_={"data": data, "fetched_at": result.fetched_at}
            )
        )
        return {"operation": "sync_section"}

    await _execute(replace(context, source=source), adapter, work)
