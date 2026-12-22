from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Path, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_api_key
from app.api.responses import api_response
from app.api.schemas.common import JobEnvelope
from app.api.services.freshness import local_meta
from app.core.db import get_session
from app.core.errors import AppError
from app.domain.serializers import job_out
from app.workers.queue import find_job

router = APIRouter(tags=["Jobs"], dependencies=[Depends(verify_api_key)])


@router.get("/jobs/{job_id}", response_model=JobEnvelope, summary="Статус задачи очереди")
async def get_job(
    request: Request,
    job_id: int = Path(..., gt=0),
    session: AsyncSession = Depends(get_session),
) -> Any:
    job = await find_job(session, job_id)
    if job is None:
        raise AppError(404, "not_found", f"Job {job_id} not found")
    meta = local_meta()
    payload = {"item": job_out(job), "meta": meta.model_dump()}
    return api_response(request, payload, meta=meta)
