from __future__ import annotations

import logging
import re
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import __version__
from app.api.hot import HotMetadata
from app.api.routes import (
    admin,
    alloha,
    anime,
    anipex,
    catalog,
    jobs,
    posters,
    schedule,
    search,
    sources,
    streams,
    studios,
    system,
)
from app.core.admission import Admission, Quota
from app.core.config import Settings, get_settings
from app.core.db import check_db, dispose_db, init_db
from app.core.errors import register_exception_handlers
from app.core.logging import configure_logging, request_id_ctx
from app.core.metrics import (
    HTTP_IN_FLIGHT_REQUESTS,
    HTTP_REQUEST_DURATION_SECONDS,
    HTTP_REQUESTS_TOTAL,
)
from app.core.poster_client import PosterClient
from app.core.redis import Cache, create_cache
from app.core.tracing import configure_tracing, span

logger = logging.getLogger("addiction.http")

_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_UNTRACKED_PATHS = frozenset({"/metrics", "/healthz", "/readyz"})


class ObservabilityMiddleware:
    """Request ID, access-логи и Prometheus-метрики без BaseHTTPMiddleware."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    @staticmethod
    def _incoming_request_id(scope: Scope) -> str | None:
        for name, value in scope.get("headers", []):
            if name == b"x-request-id":
                candidate = value.decode("latin-1").strip()
                if candidate and _REQUEST_ID_RE.match(candidate):
                    return candidate
                break
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        tracked = path not in _UNTRACKED_PATHS
        request_id = self._incoming_request_id(scope) or uuid.uuid4().hex
        scope.setdefault("state", {})["request_id"] = request_id
        token = request_id_ctx.set(request_id)
        started = time.perf_counter()
        status_code = 500
        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code, response_started
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
                response_started = True
                headers = MutableHeaders(scope=message)
                headers["X-Request-Id"] = request_id
            await send(message)

        if tracked:
            HTTP_IN_FLIGHT_REQUESTS.inc()
        try:
            with span("api.request", method=scope["method"], request_id=request_id) as current:
                await self.app(scope, receive, send_wrapper)
                current.set_attribute("http.route", getattr(scope.get("route"), "path", None) or "unmatched")
                current.set_attribute("http.response.status_code", status_code)
        finally:
            duration_s = time.perf_counter() - started
            route = getattr(scope.get("route"), "path", None) or "unmatched"
            method = scope.get("method", "GET")
            if tracked:
                HTTP_REQUEST_DURATION_SECONDS.labels(method=method, route=route).observe(duration_s)
                HTTP_REQUESTS_TOTAL.labels(method=method, route=route, status=str(status_code)).inc()
                HTTP_IN_FLIGHT_REQUESTS.dec()
                logger.info(
                    "http_request",
                    extra={
                        "event": "http_request",
                        "request_id": request_id,
                        "route": route,
                        "method": method,
                        "status": status_code if response_started else 500,
                        "latency_ms": round(duration_s * 1000, 2),
                    },
                )
            request_id_ctx.reset(token)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings: Settings = app.state.settings
    configure_logging(settings.log_level)
    configure_tracing(settings, "api")
    app.state.quota = Quota(settings)
    init_db(app, settings)
    cache: Cache = create_cache(settings)
    app.state.cache = cache
    if settings.poster_base_url:
        app.state.poster_client = PosterClient(settings.poster_grpc_target)

    try:
        async with app.state.session_factory() as session:
            await check_db(session)
    except Exception as exc:  # noqa: BLE001 - API должен подняться даже при недоступной БД
        logger.warning("startup_db_check_failed", extra={"event": "startup_db_check_failed", "error": str(exc)})
    await cache.ping()
    cache.start_listener()

    logger.info(
        "api_started",
        extra={
            "event": "api_started",
            "source": "api",
            "status": 0,
            "cache": "enabled" if cache.enabled else "disabled",
        },
    )
    try:
        from app.grpc_api.server import listener

        async with listener(app.state):
            yield
    finally:
        if settings.poster_base_url:
            await app.state.poster_client.aclose()
        await app.state.quota.close()
        await cache.close()
        await dispose_db(app)
        logger.info("api_stopped", extra={"event": "api_stopped"})


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings or get_settings()
    app = FastAPI(
        title=f"{resolved_settings.app_name} API",
        version=__version__,
        description=(
            "Сервис каталога аниме. Поиск тайтлов, расписание релизов, "
            "эпизоды, переводы и ссылки на потоки."
        ),
        lifespan=lifespan,
        docs_url="/docs" if resolved_settings.rest_enabled else None,
        redoc_url="/redoc" if resolved_settings.rest_enabled else None,
        openapi_url="/openapi.json" if resolved_settings.rest_enabled else None,
        openapi_tags=[
            {"name": "System", "description": "Health, readiness, метрики и информация о сервисе"},
            {"name": "Search", "description": "Поиск по каталогу аниме"},
            {"name": "Anime", "description": "Карточки, эпизоды и переводы"},
            {"name": "Streams", "description": "Потоки эпизодов (embed и прямые ссылки с TTL)"},
            {"name": "Schedule & Updates", "description": "Расписание, обновления и сезон"},
            {"name": "Catalog", "description": "Каталог, фильтры и случайные выборки"},
            {"name": "Jobs", "description": "Статус фоновых задач"},
            {"name": "Sources", "description": "Состояние источников и очередей"},
            {"name": "Admin", "description": "Административные операции"},
        ],
    )
    app.state.settings = resolved_settings

    # CORS добавляется первым (внутренний слой), Observability — последним (внешний),
    # чтобы X-Request-Id и метрики работали и для preflight-запросов.
    app.add_middleware(HotMetadata)
    app.add_middleware(Admission, settings=resolved_settings)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=resolved_settings.cors_origins_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS", "HEAD"],
        allow_headers=["X-API-Key", "X-Admin-Key", "X-Request-Id", "If-None-Match", "Content-Type"],
        expose_headers=[
            "X-Request-Id",
            "X-Data-Freshness",
            "X-Preview-Status",
            "X-Data-Age",
            "X-Job-Id",
            "ETag",
            "Location",
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
        ],
        max_age=600,
    )
    app.add_middleware(ObservabilityMiddleware)
    register_exception_handlers(app)

    if resolved_settings.poster_base_url:
        app.include_router(posters.router, prefix="/api/v2")

        @app.api_route("/api/v2/posters/{digest}.webp", methods=["GET", "HEAD"], include_in_schema=False)
        def webp_file(digest: str):
            path = Path(resolved_settings.poster_dir) / f"{digest}.webp"
            if not re.fullmatch("[0-9a-f]{64}", digest) or not path.is_file():
                raise HTTPException(404)
            return FileResponse(path, media_type="image/webp", headers={"Cache-Control": "public, max-age=31536000, immutable"})

        @app.api_route("/api/v2/posters/{anime_id:int}.jpg", methods=["GET", "HEAD"], include_in_schema=False)
        def poster_file(anime_id: int):
            path = Path(resolved_settings.poster_dir) / f"{anime_id}.jpg"
            if not path.is_file():
                raise HTTPException(404)
            return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})

    app.include_router(system.router)
    if not resolved_settings.rest_enabled:
        app.add_api_route("/api/v2/studios/{slug}/logo", studios.logo, dependencies=studios.router.dependencies,
                          methods=["GET"], include_in_schema=False)
        return app
    app.include_router(search.router, prefix="/api/v2")
    app.include_router(anipex.router, prefix="/api/v2")
    app.include_router(anime.router, prefix="/api/v2")
    app.include_router(alloha.router, prefix="/api/v2")
    app.include_router(streams.router, prefix="/api/v2")
    app.include_router(schedule.router, prefix="/api/v2")
    app.include_router(catalog.router, prefix="/api/v2")
    app.include_router(studios.router, prefix="/api/v2")
    app.include_router(jobs.router, prefix="/api/v2")
    app.include_router(sources.router, prefix="/api/v2")
    app.include_router(admin.router, prefix="/api/v2")

    @app.get("/api/v2", include_in_schema=False)
    async def api_v2_index(request: Request) -> dict[str, Any]:
        _ = request
        return {
            "version": "v2",
            "docs": "/docs",
            "endpoints": {
                "search": "/api/v2/search",
                "anime": "/api/v2/anime/{id}",
                "schedule": "/api/v2/schedule",
                "catalog": "/api/v2/catalog",
                "studios": "/api/v2/studios",
                "jobs": "/api/v2/jobs/{id}",
                "sources": "/api/v2/sources",
            },
        }

    return app


app = create_app()
