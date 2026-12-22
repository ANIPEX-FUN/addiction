from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.metrics import DB_AVAILABLE

logger = logging.getLogger("addiction.errors")

HTTP_ERROR_CODES: dict[int, str] = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    422: "validation_error",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
    504: "gateway_timeout",
}


class AppError(Exception):
    """Прикладная ошибка, превращаемая в JSON {"error": {"code", "message"}}."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.headers = headers or {}


def error_response(
    status_code: int,
    code: str,
    message: str,
    *,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
        headers=headers,
    )


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def _app_error(request: Request, exc: AppError) -> JSONResponse:
        headers = dict(exc.headers)
        request_id = _request_id(request)
        if request_id:
            headers.setdefault("X-Request-Id", request_id)
        return error_response(exc.status_code, exc.code, exc.message, headers=headers)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = HTTP_ERROR_CODES.get(exc.status_code, "http_error")
        detail = exc.detail if isinstance(exc.detail, str) else "Request failed"
        headers = dict(getattr(exc, "headers", None) or {})
        request_id = _request_id(request)
        if request_id:
            headers.setdefault("X-Request-Id", request_id)
        return error_response(exc.status_code, code, detail, headers=headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        loc = ".".join(str(part) for part in first.get("loc", ()) if part != "body")
        msg = first.get("msg", "Invalid request")
        message = f"{loc}: {msg}" if loc else msg
        headers: dict[str, str] = {}
        request_id = _request_id(request)
        if request_id:
            headers["X-Request-Id"] = request_id
        return error_response(422, "validation_error", message, headers=headers)

    @app.exception_handler(SQLAlchemyError)
    async def _database_error(request: Request, exc: SQLAlchemyError) -> JSONResponse:
        DB_AVAILABLE.set(0)
        request_id = _request_id(request)
        logger.warning(
            "database_error",
            extra={
                "event": "database_error",
                "request_id": request_id,
                "route": getattr(request.scope.get("route"), "path", None) or "unmatched",
                "method": request.method,
                "status": 503,
                "error": f"{type(exc).__name__}: {exc}",
            },
        )
        headers: dict[str, str] = {"Retry-After": "3", "Cache-Control": "no-store"}
        if request_id:
            headers["X-Request-Id"] = request_id
        return error_response(
            503,
            "db_unavailable",
            "Database is temporarily unavailable, try again later",
            headers=headers,
        )

    @app.exception_handler(Exception)
    async def _unhandled_error(request: Request, exc: Exception) -> JSONResponse:
        request_id = _request_id(request)
        logger.exception(
            "unhandled_error",
            extra={
                "event": "unhandled_error",
                "request_id": request_id,
                "route": getattr(request.scope.get("route"), "path", None) or "unmatched",
                "method": request.method,
                "status": 500,
            },
        )
        headers: dict[str, str] = {}
        if request_id:
            headers["X-Request-Id"] = request_id
        return error_response(500, "internal_error", "Internal server error", headers=headers)
