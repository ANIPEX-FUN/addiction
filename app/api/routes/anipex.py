"""Bulk reads and lazily populated title sections for Anipex."""

from collections import defaultdict
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import api_response
from app.api.schemas.common import AnimeDetail, Meta, PendingResponse
from app.api.services.freshness import local_meta, pending_response, try_enqueue_refresh
from app.core.db import get_session
from app.core.errors import AppError
from app.domain.freshness import utcnow
from app.domain.models import Anime, AnimeExternalId, AnimeSection, AnimeTitle, Job, Translation
from app.domain.profiles import enrich_detail, load_sections
from app.domain.repositories import get_anime, get_external_ids
from app.domain.serializers import anime_detail, anime_list_item
from app.domain.translations import GROUPS, directory_name, key
from app.workers.queue import job_key_for

router = APIRouter(tags=["Anipex"], dependencies=[Depends(verify_api_key)])
Session = Annotated[AsyncSession, Depends(get_session)]


class BatchRequest(BaseModel):
    ids: list[Annotated[int, Field(gt=0, le=9223372036854775807)]] = Field(min_length=1, max_length=100)


class BatchResponse(BaseModel):
    items: list[AnimeDetail]
    missing_ids: list[int]
    meta: Meta


@router.post("/anime/batch", response_model=BatchResponse)
async def batch(request: Request, body: BatchRequest, session: Session):
    """До 100 внутренних ID. Сохраняет порядок, повторы пропускает."""
    redirects = dict((await session.execute(
        text("SELECT old_id,anime_id FROM anime_redirects WHERE old_id=ANY(CAST(:keys AS bigint[]))"),
        {"keys": body.ids},
    )).all())
    keys = list(dict.fromkeys(redirects.get(k, k) for k in body.ids))
    rows = {a.id: a for a in await session.scalars(select(Anime).where(Anime.id.in_(keys)))}
    groups = []
    for model in (AnimeExternalId, AnimeTitle):
        group = defaultdict(list)
        for value in await session.scalars(select(model).where(model.anime_id.in_(keys)).order_by(model.id)):
            group[value.anime_id].append(value)
        groups.append(group)
    ids, titles = groups
    sections = await load_sections(session, keys)
    result = BatchResponse(
        items=[enrich_detail(anime_detail(rows[k], ids[k], titles[k]), sections[k]) for k in keys if k in rows],
        missing_ids=[k for k in keys if k not in rows],
        meta=local_meta(),
    )

    return api_response(request, result.model_dump(), meta=result.meta, headers={"Cache-Control": "no-store"})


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


@router.get("/translations", response_model=Directory)
async def translations(
    request: Request,
    session: Session,
    q: str = Query("", max_length=100),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    """Одна строка на студию с числом уникальных тайтлов по всем источникам."""
    labels = select(
        directory_name().label("name"), Translation.source, Translation.type, Translation.anime_id
    ).where(func.trim(Translation.name) != "").subquery()
    cols = labels.c
    stmt = select(
        func.min(cols.name).label("name"),
        func.array_agg(func.distinct(cols.source)).label("sources"),
        func.min(cols.type).label("type"),
        func.count(func.distinct(cols.anime_id)).label("anime_count"),
    ).group_by(func.lower(cols.name)).order_by(func.lower(cols.name))
    items = []
    query = key(q)
    for row in (await session.execute(stmt)).mappings():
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


def endpoint(name):
    async def load(anime_id, request, session, page):
        anime = await get_anime(session, anime_id)
        if anime:
            anime_id = anime.id
        if not anime:
            raise AppError(404, "not_found", "Anime not mirrored")
        ids = {v.source: v.external_id for v in await get_external_ids(session, anime_id)}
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
        row = await session.get(AnimeSection, (anime_id, storage_key))
        job = dict(kind="sync_section", source="shikimori", payload=dict(anime_id=anime_id, section=section, page=page))
        if row is None or row.fetched_at + timedelta(days=30) <= utcnow():
            return await pending_response(request, session, **job)
        data = row.data
        items = data["items"]
        if section == "roles":
            items = [v for v in items if v["kind"] == ("person" if name == "staff" else "character")]
        if section in ("related", "similar", "franchise"):
            keys = [str(v["shikimori_id"]) for v in items]
            mapping = dict(
                (
                    await session.execute(
                        select(AnimeExternalId.external_id, AnimeExternalId.anime_id).where(
                            AnimeExternalId.source == "shikimori", AnimeExternalId.external_id.in_(keys)
                        )
                    )
                ).all()
            )
            items = [dict(v, anime_id=mapping.get(str(v["shikimori_id"]))) for v in items]
            if name == "watch-order":
                items = watch_order(items, data["links"])
        stale = row.fetched_at + timedelta(days=7) <= utcnow()
        job_id = await try_enqueue_refresh(session, **job) if stale else None
        return {
            **data,
            "items": items,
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

    async def read_section(
        anime_id: Annotated[int, Field(gt=0, le=9223372036854775807)],
        request: Request,
        session: Session,
        page: int = Query(1, ge=1, le=100),
    ):
        value = await load(anime_id, request, session, page)
        if not isinstance(value, dict):
            return value
        result = SectionResponse.model_validate(value)
        return api_response(request, result.model_dump(), meta=result.meta)

    read_section.__name__ = "anime_" + name.replace("-", "_")
    return read_section


for name in (
    "related",
    "franchise",
    "watch-order",
    "characters",
    "staff",
    "screenshots",
    "trailers",
    "statistics",
    "similar",
):
    router.add_api_route(
        "/anime/{anime_id}/" + name,
        endpoint(name),
        methods=["GET"],
        response_model=SectionResponse,
        responses={202: {"model": PendingResponse}},
    )
