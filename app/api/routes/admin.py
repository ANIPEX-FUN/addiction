from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import verify_admin_key, verify_api_key
from app.api.responses import execute_http
from app.api.schemas.common import AdminRefreshRequest, AdminRefreshResponse
from app.application import admin as service
from app.core.db import get_session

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
    return await execute_http(request, service.admin_refresh, body=body, session=session)
