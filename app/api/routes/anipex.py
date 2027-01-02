from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import PendingResponse
from app.application import anipex as service
from app.application.anipex import SECTION_NAMES, BatchRequest, BatchResponse, Directory, SectionResponse
from app.core.db import get_session

router = APIRouter(tags=["Anipex"], dependencies=[Depends(verify_api_key)])

Session = Annotated[AsyncSession, Depends(get_session)]


@router.post("/anime/batch", response_model=BatchResponse)
async def batch(request: Request, body: BatchRequest, session: Session):
    return await execute_http(request, service.batch, body=body, session=session)


@router.get("/translations", response_model=Directory)
async def translations(
    request: Request,
    session: Session,
    q: str = Query("", max_length=100),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
):
    return await execute_http(request, service.translations, session=session, q=q, limit=limit, offset=offset)


def endpoint(name):
    read = service.endpoint(name)

    async def read_section(
        anime_id: Annotated[int, Field(gt=0, le=9223372036854775807)],
        request: Request,
        session: Session,
        page: int = Query(1, ge=1, le=100),
    ):
        return await execute_http(request, read, anime_id=anime_id, session=session, page=page)

    read_section.__name__ = read.__name__
    return read_section


@router.get("/anime/{anime_id}/sections")
async def sections(anime_id: Annotated[int, Field(gt=0, le=9223372036854775807)], request: Request, session: Session):
    return await execute_http(request, service.sections, anime_id=anime_id, session=session)


for name in SECTION_NAMES:
    router.add_api_route(
        "/anime/{anime_id}/" + name,
        endpoint(name),
        methods=["GET"],
        response_model=SectionResponse,
        responses={202: {"model": PendingResponse}},
    )
