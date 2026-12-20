"""Production studios and their local filmographies."""

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import api_response, payload_with_meta
from app.api.routes.catalog import SortKey
from app.api.schemas.common import CatalogResponse, Meta
from app.api.services.freshness import local_meta
from app.core.db import get_session
from app.core.errors import AppError
from app.domain.models import AnimeStudio, Studio
from app.domain.refresh import parse_csv
from app.domain.repositories import catalog_anime
from app.domain.serializers import list_items

router = APIRouter(prefix="/studios", tags=["Studios"], dependencies=[Depends(verify_api_key)])
Session = Annotated[AsyncSession, Depends(get_session)]


class StudioItem(BaseModel):
    id: int
    slug: str
    name: str
    logo: str | None
    anime_count: int


class StudioDetail(StudioItem):
    mal_id: int | None
    description: str | None
    description_language: str | None
    established: date | None
    website: str | None
    meta: Meta


class StudioDirectory(BaseModel):
    items: list[StudioItem]
    total: int
    page: int
    limit: int
    meta: Meta


def credits():
    return (
        select(
            Studio.id,
            Studio.slug,
            Studio.name,
            Studio.logo.is_not(None).label("has_logo"),
            func.count().label("anime_count"),
        )
        .join(AnimeStudio, AnimeStudio.studio_id == Studio.id)
        .group_by(Studio.id)
    )


def item(row):
    return StudioItem(
        id=row.id,
        slug=row.slug,
        name=row.name,
        anime_count=row.anime_count,
        logo=f"/api/v2/studios/{row.slug}/logo" if row.has_logo else None,
    )


@router.get("", response_model=StudioDirectory, summary="Студии производства")
async def directory(
    request: Request,
    session: Session,
    q: str = Query("", max_length=150),
    page: int = Query(1, ge=1, le=100000),
    limit: int = Query(20, ge=1, le=100),
):
    stmt = credits()
    if q.strip():
        stmt = stmt.where(Studio.name.icontains(q.strip(), autoescape=True))
    total = await session.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = await session.execute(
        stmt.order_by(func.lower(Studio.name), Studio.id).offset((page - 1) * limit).limit(limit)
    )
    result = StudioDirectory(items=[item(row) for row in rows], total=total, page=page, limit=limit, meta=local_meta())
    return api_response(request, result.model_dump(), meta=result.meta)


async def lookup(session, slug):
    stmt = credits().add_columns(
        Studio.mal_id, Studio.description, Studio.description_ru, Studio.established, Studio.website
    )
    row = (await session.execute(stmt.where(Studio.slug == slug.lower()))).one_or_none()
    if not row:
        raise AppError(404, "not_found", "Studio not found")
    return row


@router.get("/{slug}", response_model=StudioDetail, summary="Карточка студии")
async def detail(request: Request, session: Session, slug: str):
    row = await lookup(session, slug)
    result = StudioDetail(
        **item(row).model_dump(),
        mal_id=row.mal_id,
        description=row.description_ru or row.description,
        description_language="ru" if row.description_ru else "en" if row.description else None,
        established=row.established,
        website=row.website,
        meta=local_meta(),
    )
    return api_response(request, result.model_dump(), meta=result.meta)


@router.get("/{slug}/logo", response_class=Response, responses={200: {"content": {"image/webp": {}}}})
async def logo(session: Session, slug: str):
    data = await session.scalar(
        select(Studio.logo).where(
            Studio.slug == slug.lower(), select(AnimeStudio.anime_id).where(AnimeStudio.studio_id == Studio.id).exists()
        )
    )
    if not data:
        raise AppError(404, "not_found", "Studio logo not found")
    return Response(data, media_type="image/webp", headers={"Cache-Control": "public, max-age=86400"})


@router.get("/{slug}/anime", response_model=CatalogResponse, summary="Фильмография студии")
async def filmography(
    request: Request,
    session: Session,
    slug: str,
    exclusive: bool = Query(False, description="Исключить совместные работы"),
    genres: str | None = None,
    types: str | None = None,
    status: str | None = None,
    year_from: int | None = Query(None, ge=1900, le=2100),
    year_to: int | None = Query(None, ge=1900, le=2100),
    sort: SortKey = "popular",
    page: int = Query(1, ge=1, le=100000),
    limit: int = Query(20, ge=1, le=100),
):
    if year_from and year_to and year_from > year_to:
        raise AppError(400, "bad_arguments", "year_from must not be greater than year_to")
    studio = await lookup(session, slug)
    rows, total = await catalog_anime(
        session,
        studio_id=studio.id,
        exclusive=exclusive,
        genres=parse_csv(genres),
        types=[s.lower() for s in parse_csv(types)],
        status=status,
        year_from=year_from,
        year_to=year_to,
        sort=sort,
        page=page,
        limit=limit,
    )
    meta = local_meta()
    payload = payload_with_meta(
        dict(
            items=await list_items(session, rows, include_short_description=True), total=total, page=page, limit=limit
        ),
        meta,
    )
    return api_response(request, payload, meta=meta)
