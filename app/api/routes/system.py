from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import __version__
from app.api.deps import get_app_settings, get_cache
from app.core.config import Settings
from app.core.db import check_db, get_session
from app.core.metrics import metrics_content_type, render_metrics
from app.core.redis import Cache

router = APIRouter(tags=["System"])


@router.get("/", summary="Информация о сервисе")
async def root(settings: Settings = Depends(get_app_settings)) -> dict:
    return {
        "name": settings.app_name,
        "version": __version__,
        "api": "/api/v2" if settings.rest_enabled else "addiction.v1",
        "docs": "/docs" if settings.rest_enabled else None,
        "health": "/healthz",
        "readiness": "/readyz",
        "metrics": "/metrics",
    }


@router.get("/healthz", summary="Liveness probe")
async def healthz() -> dict:
    return {"status": "ok"}


@router.get("/readyz", summary="Readiness probe (PostgreSQL обязателен, Redis опционален)")
async def readyz(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: Cache = Depends(get_cache),
) -> Response:
    db_ok = await check_db(session)
    if not db_ok:
        return Response(
            content=b'{"status":"unavailable","checks":{"database":"unavailable","redis":"unknown"}}',
            status_code=503,
            media_type="application/json",
            headers={"Retry-After": "2", "Cache-Control": "no-store"},
        )
    redis_ok = await cache.ping()
    payload = {
        "status": "ok",
        "checks": {
            "database": "ok",
            "redis": "ok" if redis_ok else ("disabled" if not cache.enabled else "degraded"),
        },
        "version": __version__,
    }
    return JSONResponse(payload, headers={"Cache-Control": "no-store"})


@router.get("/metrics", summary="Prometheus metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(content=render_metrics(), media_type=metrics_content_type())
