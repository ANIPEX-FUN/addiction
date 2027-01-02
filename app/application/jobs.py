from __future__ import annotations

from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import Call, Result, api_response
from app.application.freshness import local_meta
from app.core.errors import AppError
from app.domain.serializers import job_out
from app.workers.queue import find_job


async def get_job(*, request: Call, job_id: int = Field(..., gt=0), session: AsyncSession) -> Result:
    job = await find_job(session, job_id)
    if job is None:
        raise AppError(404, "not_found", f"Job {job_id} not found")
    meta = local_meta()
    payload = {"item": job_out(job), "meta": meta.model_dump()}
    return api_response(request, payload, meta=meta)
