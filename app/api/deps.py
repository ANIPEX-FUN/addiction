from __future__ import annotations

import secrets

from fastapi import Depends, Request, Security
from fastapi.security import APIKeyHeader

from app.core.config import Settings
from app.core.errors import AppError
from app.core.redis import Cache

api_key_header = APIKeyHeader(
    name="X-API-Key",
    auto_error=False,
    description="Необязательный ключ доступа. Проверяется, только если задан ADDICTION_API_KEY.",
)
admin_key_header = APIKeyHeader(
    name="X-Admin-Key",
    auto_error=False,
    description="Обязательный административный ключ ADDICTION_ADMIN_API_KEY для /admin/*.",
)


async def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


async def get_cache(request: Request) -> Cache:
    return request.app.state.cache


def _matches(provided: str | None, expected: str) -> bool:
    return bool(provided) and secrets.compare_digest(provided, expected)


async def verify_api_key(
    request: Request,
    x_api_key: str | None = Security(api_key_header),
) -> None:
    settings: Settings = request.app.state.settings
    if settings.api_key and not _matches(x_api_key, settings.api_key):
        raise AppError(
            401,
            "unauthorized",
            "Invalid or missing X-API-Key",
            headers={"WWW-Authenticate": "ApiKey"},
        )


async def verify_admin_key(
    request: Request,
    x_admin_key: str | None = Security(admin_key_header),
) -> None:
    settings: Settings = request.app.state.settings
    if not settings.admin_api_key:
        raise AppError(403, "admin_disabled", "Admin API is disabled: ADDICTION_ADMIN_API_KEY is not configured")
    if not _matches(x_admin_key, settings.admin_api_key):
        raise AppError(
            401,
            "unauthorized",
            "Invalid or missing X-Admin-Key",
            headers={"WWW-Authenticate": "ApiKey"},
        )


SettingsDep = Depends(get_app_settings)
CacheDep = Depends(get_cache)
