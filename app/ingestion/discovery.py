"""Additional anime catalogs. Never replace curated fields from a search snippet."""

from sqlalchemy import select, text

from app.domain.models import Anime, AnimeExternalId
from app.ingestion.contracts import InvalidPayloadError
from app.ingestion.mirror import (
    AnimeBundle,
    NormalizedAnime,
    NormalizedExternalId,
    NormalizedTitle,
    upsert_anime_bundle,
)
from app.ingestion.resilience import ResilientClient

HOSTS = {
    "anilib": "https://api.cdnlibs.org",
    "anilist": "https://graphql.anilist.co",
    "jikan": "https://api.jikan.moe",
    "anixart": "https://api-s.anixsekai.com",
    "dreamcast": "https://dreamerscast.com",
}
QUERY = """query ($q:String!) {Page(perPage:25) {
 media(type:ANIME,search:$q) {id idMal title{romaji english native} synonyms
 startDate{year month day} endDate{year month day} status format episodes tags{name isMediaSpoiler} coverImage{large}}
}}"""


async def fetch(client, source, q, token=""):
    async def request(method, path, **kwargs):
        result = await client.request_json(method, path, operation="remote_search", **kwargs)
        return result.payload

    if source == "anilib":
        token = token.removeprefix("Bearer ").strip()
        if not token:
            return []
        data = await request(
            "GET",
            "/api/anime",
            params={"q": q, "fields[]": "releaseDate", "site_id[]": [1, 3]},
            headers={"Authorization": "Bearer " + token, "Referer": "https://v3.animelib.org/"},
            secret=token,
        )
        return [r for r in data["data"] if r.get("model") == "anime"]
    if source == "anilist":
        data = await request("POST", "/", json_body={"query": QUERY, "variables": {"q": q}})
        if data.get("errors"):
            raise InvalidPayloadError("AniList search failed")
        return data["data"]["Page"]["media"]
    if source == "jikan":
        return (await request("GET", "/v4/anime", params={"q": q, "limit": 25}))["data"]
    if source == "anixart":
        data = await request(
            "POST", "/search/releases/0", headers={"API-Version": "v2"}, json_body={"query": q, "searchBy": 0}
        )
    else:
        data = await request(
            "POST",
            "/",
            headers={"X-Requested-With": "XMLHttpRequest", "Referer": HOSTS[source] + "/"},
            form={"search": q, "pageNumber": 1, "pageSize": 16},
        )
    return data["releases"]


def normalize(source, row):
    if row.get("is_deleted"):
        return None
    rid = row.get("mal_id" if source == "jikan" else "id")
    if not str(rid).isdigit() or int(rid) <= 0:
        return None
    refs = [NormalizedExternalId(source, str(rid))]
    mal = row.get("idMal") or row.get("mal_id")
    if mal:
        refs.append(NormalizedExternalId("mal", str(mal)))
    ru = row.get("title_ru") or row.get("russian")
    en = row.get("title_original") or row.get("original")
    native = None
    aliases = []
    poster = None
    if source == "anilib":
        en, ru = row.get("eng_name") or row.get("name"), row.get("rus_name")
        aliases = [row.get("name")]
        if str(row.get("anilist_id") or "").isdigit() and int(row["anilist_id"]) > 0:
            refs.append(NormalizedExternalId("anilist", str(row["anilist_id"])))
    if source == "anilist":
        names = row.get("title") or {}
        en = names.get("romaji") or names.get("english")
        native = names.get("native")
        aliases = [names.get("english"), *(row.get("synonyms") or [])]
        poster = (row.get("coverImage") or {}).get("large")
    if source == "jikan":
        en = row.get("title")
        native = row.get("title_japanese")
        aliases = [t.get("title") for t in row.get("titles") or []]
        poster = ((row.get("images") or {}).get("jpg") or {}).get("image_url")
    year = (
        (row.get("startDate") or {}).get("year")
        or row.get("year")
        or row.get("dateissue")
        or str(row.get("releaseDate") or "")[:4]
    )
    year = int(year) if str(year).isdigit() and 1900 <= int(year) <= 2100 else None
    if not (en or ru or native):
        return None
    kind = str(row.get("format") or row.get("type") or "").lower()
    fields = dict(title_ru=ru, title_en=en, title_jp=native, year=year, poster_url=poster)
    if kind in {"tv", "movie", "ona", "ova", "special", "music", "tv_special"}:
        fields["kind"] = kind
    if isinstance(row.get("episodes"), int) and row["episodes"] > 0:
        fields["episodes_total"] = row["episodes"]
    titles = [
        NormalizedTitle(s.strip(), lang, "synonym")
        for s, lang in [(ru, "ru"), (en, "en"), (native, "ja"), *((a, "und") for a in aliases)]
        if isinstance(s, str) and s.strip()
    ]
    return AnimeBundle(source=source, anime=NormalizedAnime(fields, refs, titles))


async def merge_result(session, bundle):
    item = bundle.anime
    fields = item.fields
    # Serialize identical title/year discoveries even across unrelated providers.
    name = fields.get("title_en") or fields.get("title_ru") or fields.get("title_jp")
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(search_key(:name), 17))"), {"name": name})
    known = set()
    for ref in item.external_ids:
        known.update(
            await session.scalars(
                select(AnimeExternalId.anime_id).where(
                    AnimeExternalId.source == ref.source, AnimeExternalId.external_id == ref.external_id
                )
            )
        )
    if len(known) > 1:
        return
    if not known and fields["year"]:
        matches = (
            (
                await session.execute(
                    text("""
            SELECT DISTINCT n.anime_id FROM search_names n JOIN anime a ON a.id=n.anime_id
            WHERE a.year=:year AND n.folded IN (search_key(:en),search_key(:ru),search_key(:jp))
            AND n.folded <> '' LIMIT 2
        """),
                    dict(year=fields["year"], en=fields["title_en"], ru=fields["title_ru"], jp=fields["title_jp"]),
                )
            )
            .scalars()
            .all()
        )
        if len(matches) > 1:
            return
        known.update(matches)
    if known:
        anime_id = known.pop()
        refs = (await session.scalars(select(AnimeExternalId).where(AnimeExternalId.anime_id == anime_id))).all()
        if not refs or any(
            a.source == b.source and a.external_id != b.external_id for a in refs for b in item.external_ids
        ):
            return
        anime = await session.get(Anime, anime_id)
        if any(fields.get(k) and getattr(anime, k) and fields[k] != getattr(anime, k)
               for k in ("year", "kind", "episodes_total")):
            return
        anchor = refs[0]
        item.external_ids.append(NormalizedExternalId(anchor.source, anchor.external_id, anchor.id_type))
        item.fields = {k: v for k, v in fields.items() if not getattr(anime, k)}
    elif not fields["year"] and bundle.source in {"anixart", "dreamcast", "anilib"}:
        return
    await upsert_anime_bundle(session, bundle)


async def discover(context, job):
    from app.workers.handlers import _execute

    source = context.source
    client = ResilientClient(
        source=source,
        base_url=context.settings.jikan_base_url if source == "jikan" else HOSTS[source],
        session_factory=context.session_factory,
        settings=context.settings,
        transport=context.transport,
    )

    async def work(adapter, session):
        rows = await fetch(adapter, source, job.payload["query"], context.settings.anilib_token)
        bundles = [b for row in rows if (b := normalize(source, row))]
        for bundle in sorted(
            bundles, key=lambda b: b.anime.fields.get("title_en") or b.anime.fields.get("title_ru") or ""
        ):
            await merge_result(session, bundle)
        return {"operation": "remote_search", "items": len(bundles)}

    await _execute(context, client, work)
