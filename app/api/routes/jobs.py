from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import JobEnvelope
from app.application import jobs as service
from app.core.db import get_session

router = APIRouter(tags=["Jobs"], dependencies=[Depends(verify_api_key)])


@router.get("/jobs/{job_id}", response_model=JobEnvelope, summary="Статус задачи очереди")
async def get_job(
    request: Request,
    job_id: int = Path(..., gt=0),
    session: AsyncSession = Depends(get_session),
) -> Any:
    return await execute_http(request, service.get_job, job_id=job_id, session=session)
