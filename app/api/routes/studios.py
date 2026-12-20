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
