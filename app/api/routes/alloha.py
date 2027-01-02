from typing import Annotated

from fastapi import APIRouter, Body, Depends, Path, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import execute_http
from app.application import alloha as service
from app.application.alloha import EpisodeEvent, Player, SeasonEvent, Selection, TranslationEvent
from app.core.db import get_session

router = APIRouter(prefix="/anime/{anime_id}/players/alloha", tags=["Alloha"], dependencies=[Depends(verify_api_key)])

responses = {
    202: {"description": "Lookup queued. Retry the same selection after the job completes."},
    404: {"description": "Unknown anime or unavailable selection"},
    503: {"description": "Provider unavailable"},
}


@router.get("", response_model=Player, responses=responses)
async def alloha_player(
    request: Request,
    anime_id: Annotated[int, Path(gt=0)],
    state: Annotated[Selection, Query()],
    session: AsyncSession = Depends(get_session),
):
    return await execute_http(request, service.alloha_player, anime_id=anime_id, state=state, session=session)


@router.post("/events", response_model=Player, responses=responses)
async def alloha_event(
    request: Request,
    anime_id: Annotated[int, Path(gt=0)],
    state: Annotated[Selection, Query()],
    change: Annotated[SeasonEvent | EpisodeEvent | TranslationEvent, Body(discriminator="event")],
    session: AsyncSession = Depends(get_session),
):
    return await execute_http(
        request, service.alloha_event, anime_id=anime_id, state=state, change=change, session=session
    )
