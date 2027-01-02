"""Bulk reads and lazily populated title sections for Anipex."""

from collections import defaultdict
from datetime import timedelta
from typing import Annotated

from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.schemas.common import AnimeDetail, Meta
from app.application import Call, Result, api_response
from app.application.freshness import (
    cached_response,
    get_cached,
    local_meta,
    pending_response,
    share_miss,
    try_enqueue_refresh,
)
from app.core.errors import AppError
from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId, AnimeSection, AnimeTitle, Job, Translation
from app.domain.posters import public_poster
from app.domain.profiles import enrich_detail, load_sections
from app.domain.serializers import anime_detail, anime_list_item
from app.domain.translations import GROUPS, directory_name, key
from app.workers.queue import job_key_for


class BatchRequest(BaseModel):
    ids: list[Annotated[int, Field(gt=0, le=9223372036854775807)]] = Field(min_length=1, max_length=100)


class BatchResponse(BaseModel):
    items: list[AnimeDetail]
    missing_ids: list[int]
    meta: Meta


async def batch_revisions(session, ids):
    versions = dict((await session.execute(BATCH_REVISIONS, {"keys": ids})).all())
    await session.commit()
    return versions


async def batch(*, request: Call, body: BatchRequest, session: AsyncSession) -> Result:
    """До 100 внутренних ID. Сохраняет порядок, повторы пропускает."""
    # Include every source of anime_detail and enrich_detail. A stale result
    # here could otherwise be checkpointed permanently by catalog-sync.
    versions = request.scope.get("revisions") or await batch_revisions(session, body.ids)
    cache = request.resources.cache
    keys = {k: f"batch:v1:{k}:{rev}" for k, rev in versions.items() if rev}
    cached = await cache.get_many(list(keys.values()))
    items = {k: cached[key] for k, key in keys.items() if key in cached}
    missing = [k for k in keys if k not in items]
    if missing:
        rows = {a.id: a for a in await session.scalars(select(Anime).where(Anime.id.in_(missing)))}
        groups = []
        for model in (AnimeExternalId, AnimeTitle):
            group = defaultdict(list)
            for value in await session.scalars(select(model).where(model.anime_id.in_(missing)).order_by(model.id)):
                group[value.anime_id].append(value)
            groups.append(group)
        ids, titles = groups
        sections = await load_sections(session, missing)
        writes = {}
        for k, row in rows.items():
            detail = enrich_detail(anime_detail(row, ids[k], titles[k]), sections[k])
            item = AnimeDetail.model_validate(detail).model_dump(mode="json")
            items[k] = item
            writes[keys[k]] = (item, 180 if row.status == "released" else 30)
        await session.commit()
        await cache.put_many(writes)
    meta = local_meta()
    payload = {
        "items": [items[k] for k in versions if k in items],
        "missing_ids": [k for k in versions if k not in items],
        "meta": meta.model_dump(),
    }
    return api_response(request, payload, meta=meta, headers={"Cache-Control": "no-store"})


BATCH_REVISIONS = text("""
WITH requested AS (
 SELECT coalesce(r.anime_id, i.key) AS id, min(i.pos) AS pos
 FROM unnest(CAST(:keys AS bigint[])) WITH ORDINALITY AS i(key,pos)
 LEFT JOIN anime_redirects r ON r.old_id=i.key GROUP BY 1
)
SELECT q.id, CASE WHEN a.id IS NOT NULL THEN md5(concat_ws('|', a.xmin::text, 'titles',
 (SELECT string_agg(id||':'||xmin::text,',' ORDER BY id) FROM anime_titles WHERE anime_id=q.id),
 'external', (SELECT string_agg(id||':'||xmin::text,',' ORDER BY id) FROM anime_external_ids WHERE anime_id=q.id),
 (SELECT string_agg(section||':'||xmin::text,',' ORDER BY section) FROM anime_sections
  WHERE anime_id=q.id AND (section LIKE 'profile:%' OR section IN ('roles','cast')))
)) END
FROM requested q LEFT JOIN anime a ON a.id=q.id ORDER BY q.pos
""")


class Studio(BaseModel):
    source: str
    sources: list[str]
    name: str
    type: str | None
    anime_count: int


class Directory(BaseModel):
    items: list[Studio]
    total: int
    limit: int
    offset: int
    meta: Meta


async def translations(
    *,
    request: Call,
    session: AsyncSession,
    q: str = Field("", max_length=100),
    limit: int = Field(100, ge=1, le=500),
    offset: int = Field(0, ge=0),
) -> Result:
    """Одна строка на студию с числом уникальных тайтлов по всем источникам."""
    cache = request.resources.cache
    cache_key = "directory:translations:v1"

    async def directory():
        cached = await cache.get_json(cache_key)
        if isinstance(cached, list):
            return cached
        labels = (
            select(directory_name().label("name"), Translation.source, Translation.type, Translation.anime_id)
            .where(func.trim(Translation.name) != "")
            .subquery()
        )
        cols = labels.c
        stmt = (
            select(
                func.min(cols.name).label("name"),
                func.array_agg(func.distinct(cols.source)).label("sources"),
                func.min(cols.type).label("type"),
                func.count(func.distinct(cols.anime_id)).label("anime_count"),
            )
            .group_by(func.lower(cols.name))
            .order_by(func.lower(cols.name))
        )
        rows = [dict(row) for row in (await session.execute(stmt)).mappings()]
        await session.commit()
        await cache.set_json(cache_key, rows, min(60, request.resources.settings.cache_max_ttl_s))
        return rows

    items = []
    query = key(q)
    for row in await cache.coalesce(cache_key, directory):
        name = row["name"]
        if query and not any(query in key(alias) for alias in (name, *GROUPS.get(name, ()))):
            continue
        sources = row["sources"]
        items.append(Studio(**row, source=sources[0] if len(sources) == 1 else "multiple"))
    result = Directory(
        items=items[offset : offset + limit], total=len(items), limit=limit, offset=offset, meta=local_meta()
    )
    return api_response(request, result.model_dump(), meta=result.meta)


def watch_order(items, links):
    """Honor explicit sequels. Release date breaks ties and cycles."""
    by_id = {i["shikimori_id"]: i for i in items}
    parents = {k: set() for k in by_id}
    for link in links:
        a, b = link["source_id"], link["target_id"]
        if link["relation"] == "prequel":
            a, b = b, a
        elif link["relation"] != "sequel":
            continue
        if a in by_id and b in by_id:
            parents[b].add(a)
    order = []
    while parents:
        ready = [k for k, p in parents.items() if not p]
        key = min(ready or parents, key=lambda k: (by_id[k].get("year") or 9999, by_id[k].get("date") or 2**40, k))
        order.append(by_id[key])
        del parents[key]
        for p in parents.values():
            p.discard(key)
    return order


class SectionResponse(BaseModel):
    items: list[dict]
    links: list[dict] = Field(default_factory=list)
    has_more: bool = False
    partial: bool = False
    meta: Meta


async def request_mal_score(session, anime_id):
    job = dict(kind="sync_section", source="jikan", payload={"anime_id": anime_id, "section": "mal_score"})
    recent = await session.scalar(
        select(Job.id)
        .where(
            Job.kind == "sync_section", Job.job_key == job_key_for(**job), Job.created_at > utcnow() - timedelta(days=1)
        )
        .limit(1)
    )
    if recent is None:
        return await try_enqueue_refresh(session, **job, priority=90, max_attempts=1, max_queue_depth=100)
    return None


async def section_context(request, anime_id):
    # Detach the read-only snapshot before sharing it. Each caller owns its
    # own transaction for enqueuing work and can roll it back independently.
    async def read():
        async with request.resources.session_factory() as session:
            ext = AnimeExternalId
            sources = (
                select(
                    func.jsonb_object_agg(ext.source, aggregate_order_by(ext.external_id, ext.id_type, ext.external_id))
                )
                .where(ext.anime_id == Anime.id)
                .correlate(Anime)
                .scalar_subquery()
            )
            stmt = select(Anime, sources, AnimeSection).outerjoin(
                AnimeSection,
                (AnimeSection.anime_id == Anime.id)
                & AnimeSection.section.in_(("roles", "cast", "franchise", "related", "similar")),
            )
            rows = (await session.execute(stmt.where(Anime.id == anime_id))).all()
            if not rows:
                target = await session.scalar(
                    text("SELECT anime_id FROM anime_redirects WHERE old_id=:id"), {"id": anime_id}
                )
                if target:
                    rows = (await session.execute(stmt.where(Anime.id == target))).all()
            if not rows:
                raise AppError(404, "not_found", "Anime not mirrored")
            anime, ids, _ = rows[0]
            return anime, ids or {}, {row.section: row for _, _, row in rows if row is not None}

    return await request.resources.cache.coalesce(("sections", anime_id), read)


async def load_section(name, context, request, session, page):
    anime, ids, rows = context
    anime_id = anime.id
    info = anime.info or {}
    if name in ("screenshots", "trailers", "statistics"):
        field = "score_stats" if name == "statistics" else name
        if field not in info and "shikimori" in ids:
            return await pending_response(
                request,
                session,
                kind="sync_anime",
                source="shikimori",
                payload={"anime_id": anime_id, "external_id": ids["shikimori"]},
            )
        if name == "statistics":
            item = anime_list_item(anime)
            job_id = await request_mal_score(session, anime_id) if "mal" in ids else None
            return dict(
                items=[
                    dict(
                        score_stats=info.get(field, []),
                        score=item["score"],
                        scores_by_source=item["scores_by_source"],
                        votes_by_source=item["votes_by_source"],
                    )
                ],
                meta=local_meta(job_id=job_id, refresh_queued=job_id is not None),
            )
        sections = await load_sections(session, [anime.id])
        return dict(items=enrich_detail(anime_detail(anime, [], []), sections[anime.id])[field], meta=local_meta())
    section = {"characters": "cast" if "mal" in ids else "roles", "staff": "roles", "watch-order": "franchise"}.get(
        name, name
    )
    origin = "anilist" if section == "cast" else "shikimori"
    if section == "roles" and name == "characters" and "shikimori" in ids and "score_stats" not in info:
        return await pending_response(
            request,
            session,
            kind="sync_anime",
            source="shikimori",
            payload={"anime_id": anime_id, "external_id": ids["shikimori"]},
        )
    if ("mal" if section == "cast" else "shikimori") not in ids:
        return dict(items=[], meta=local_meta())
    if page > 1 and section != "cast":
        raise AppError(400, "bad_arguments", "Pagination is available for AniList cast only")
    storage_key = f"cast-{page}" if section == "cast" and page > 1 else section
    row = rows.get(storage_key) if page == 1 else await session.get(AnimeSection, (anime_id, storage_key))
    job = dict(kind="sync_section", source="shikimori", payload=dict(anime_id=anime_id, section=section, page=page))
    if row is None or row.fetched_at + timedelta(days=30) <= utcnow():
        try:
            return await pending_response(request, session, **job)
        except AppError as exc:
            # Profiles only contain a subset. Never substitute them for
            # paginated cast, watch order or a different provider.
            if exc.code != "queue_full" or section not in ("related", "roles"):
                raise
            profile = await session.get(AnimeSection, (anime_id, "profile:shikimori"))
            if not profile or profile.fetched_at + timedelta(days=30) <= utcnow():
                raise
            entries = profile.data.get(name)
            if not entries or not all(isinstance(v, dict) and v.get("shikimori_id") for v in entries):
                raise
            if section == "roles" and not all(v.get("kind") for v in entries):
                raise
            row = profile
            data = {"items": entries}
    else:
        data = row.data
    items = data["items"]
    if section == "roles":
        items = [v for v in items if v["kind"] == ("person" if name == "staff" else "character")]
    if section in ("related", "similar", "franchise"):
        keys = [str(v["shikimori_id"]) for v in items]
        rows = await session.execute(
            select(AnimeExternalId.external_id, Anime.id, Anime.info, Anime.poster_url)
            .join(Anime, Anime.id == AnimeExternalId.anime_id)
            .where(AnimeExternalId.source == "shikimori", AnimeExternalId.external_id.in_(keys))
        )
        mapping = {key: (aid, public_poster(aid, info or {}, url, thumbnail=True)) for key, aid, info, url in rows}
        resolved = []
        for item in items:
            aid, poster = mapping.get(str(item["shikimori_id"]), (None, None))
            resolved.append(dict(item, anime_id=aid, poster_url=poster or item.get("poster_url")))
        items = resolved
        if name == "watch-order":
            items = watch_order(items, data["links"])
    stale = row.fetched_at + timedelta(days=7) <= utcnow()
    job_id = None
    if stale and row.section == storage_key:
        job_id = await try_enqueue_refresh(
            session, **job, max_queue_depth=request.resources.settings.section_queue_limit
        )
    return {
        **data,
        "items": items,
        "partial": row.section != storage_key,
        "meta": Meta(
            sources=[origin],
            fetched_at=row.fetched_at,
            fresh_until=row.fetched_at + timedelta(days=7),
            stale_until=row.fetched_at + timedelta(days=30),
            freshness="stale" if stale else "fresh",
            stale=stale,
            job_id=job_id,
            refresh_queued=job_id is not None,
        ),
    }


def endpoint(name):
    async def read_section(
        *,
        anime_id: Annotated[int, Field(gt=0, le=9223372036854775807)],
        request: Call,
        session: AsyncSession,
        page: int = Field(1, ge=1, le=100),
    ):
        cache = request.resources.cache
        key = f"anime:section:v1:{anime_id}:{name}:{page}"
        cached = get_cached(request, cache, await cache.get_json(key, scope=request.scope))
        if cached is not None:
            return cached

        async def load():
            context = await section_context(request, anime_id)
            value = await load_section(name, context, request, session, page)
            if not isinstance(value, dict):
                return value
            result = SectionResponse.model_validate(value)
            await session.commit()
            if result.meta.refresh_queued:
                return api_response(request, result.model_dump(), meta=result.meta)
            ttl = min(10 if result.meta.stale or result.partial else 60, request.resources.settings.cache_max_ttl_s)
            return await cached_response(request, cache, key, result.model_dump(), result.meta, ttl)

        return await share_miss(request, cache, key, load)

    read_section.__name__ = "anime_" + name.replace("-", "_")
    return read_section


SECTION_NAMES = (
    "related",
    "franchise",
    "watch-order",
    "characters",
    "staff",
    "screenshots",
    "trailers",
    "statistics",
    "similar",
)


async def sections(
    *, anime_id: Annotated[int, Field(gt=0, le=9223372036854775807)], request: Call, session: AsyncSession
) -> Result:
    """First pages together. Missing sections carry their own job or retry delay."""
    cache = request.resources.cache
    key = f"anime:sections:v1:{anime_id}"
    cached = get_cached(request, cache, await cache.get_json(key))
    if cached is not None:
        return cached

    async def load():
        context = await section_context(request, anime_id)
        items = {}
        complete = True
        for name in SECTION_NAMES:
            try:
                value = await load_section(name, context, request, session, 1)
            except AppError as exc:
                if exc.code != "queue_full":
                    raise
                items[name] = {"status": 429, "retry_after": int(exc.headers["Retry-After"])}
                complete = False
                continue
            if isinstance(value, dict):
                result = SectionResponse.model_validate(value)
                items[name] = {"status": 200, **result.model_dump()}
                complete &= (
                    not result.partial
                    and not result.meta.refresh_queued
                    and not result.meta.stale
                    and (result.meta.fresh_until is None or result.meta.fresh_until > utcnow() + timedelta(seconds=15))
                )
            else:
                items[name] = {
                    "status": value.status_code,
                    "retry_after": int(value.headers["Retry-After"]),
                    "meta": value.content["meta"],
                }
                complete = False
        meta = local_meta()
        payload = {"items": items, "meta": meta.model_dump()}
        await session.commit()
        if complete:
            return await cached_response(
                request, cache, key, payload, meta, min(15, request.resources.settings.cache_max_ttl_s)
            )
        return api_response(request, payload, meta=meta, headers={"Cache-Control": "no-store"})

    return await share_miss(request, cache, key, load)
