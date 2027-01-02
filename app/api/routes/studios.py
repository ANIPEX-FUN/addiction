from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import execute_http
from app.api.routes.catalog import SortKey
from app.api.schemas.common import CatalogResponse
from app.application import studios as service
from app.application.studios import StudioDetail, StudioDirectory
from app.core.db import get_session
from app.core.errors import AppError
from app.domain.models import AnimeStudio, Studio

router = APIRouter(prefix="/studios", tags=["Studios"], dependencies=[Depends(verify_api_key)])

Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=StudioDirectory, summary="Студии производства")
async def directory(
    request: Request,
    session: Session,
    q: str = Query("", max_length=150),
    page: int = Query(1, ge=1, le=100000),
    limit: int = Query(20, ge=1, le=100),
):
    return await execute_http(request, service.directory, session=session, q=q, page=page, limit=limit)


@router.get("/{slug}", response_model=StudioDetail, summary="Карточка студии")
async def detail(request: Request, session: Session, slug: str):
    return await execute_http(request, service.detail, session=session, slug=slug)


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
    return await execute_http(
        request,
        service.filmography,
        session=session,
        slug=slug,
        exclusive=exclusive,
        genres=genres,
        types=types,
        status=status,
        year_from=year_from,
        year_to=year_to,
        sort=sort,
        page=page,
        limit=limit,
    )
