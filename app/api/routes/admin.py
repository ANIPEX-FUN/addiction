from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_admin_key, verify_api_key
from app.api.responses import api_response
from app.api.schemas.common import AdminRefreshRequest, AdminRefreshResponse
from app.api.services.freshness import enqueue_refresh, local_meta
from app.core.db import get_session
from app.core.errors import AppError
from app.workers.queue import enqueue, validate_job

router = APIRouter(
    prefix="/admin",
    tags=["Admin"],
    dependencies=[Depends(verify_api_key), Depends(verify_admin_key)],
)


@router.post(
    "/refresh",
    response_model=AdminRefreshResponse,
    status_code=202,
    summary="Принудительно поставить задачу синхронизации",
)
async def admin_refresh(
    request: Request,
    body: AdminRefreshRequest,
    session: AsyncSession = Depends(get_session),
) -> Any:
    kind = body.kind.strip().lower()
    source = body.source.strip().lower()
    try:
        validate_job(kind, source)
    except ValueError as exc:
        raise AppError(400, "bad_arguments", str(exc)) from exc
    if body.priority is not None and body.priority < 0:
        raise AppError(400, "bad_arguments", "priority must be non-negative")

    if body.priority is None:
        job_id = await enqueue_refresh(session, kind=kind, source=source, payload=body.payload)
        job_attempts = 0
        job_state = "queued"
    else:
        try:
            ref = await enqueue(session, kind, source, body.payload, priority=body.priority)
            await session.commit()
        except SQLAlchemyError as exc:
            raise AppError(
                503,
                "queue_unavailable",
                "Refresh queue is temporarily unavailable, try again later",
                headers={"Retry-After": "5"},
            ) from exc
        job_id = ref.id
        job_attempts = ref.attempts
        job_state = ref.state

    meta = local_meta(job_id=job_id, refresh_queued=True)
    payload = {
        "status": "queued",
        "job": {"id": job_id, "state": job_state, "attempts": job_attempts},
        "meta": meta.model_dump(),
    }
    headers = {
        "Location": f"/api/v2/jobs/{job_id}",
        "Cache-Control": "no-store",
    }
    return api_response(request, payload, meta=meta, status_code=202, headers=headers)
