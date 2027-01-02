from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any

import orjson
from fastapi import Request, Response

from app.api.schemas.common import Meta
from app.application import Call
from app.core.metrics import STALE_SERVED_TOTAL
from app.domain.freshness import ensure_utc, utcnow


def route_label(request: Request) -> str:
    route = request.scope.get("route")
    return str(getattr(route, "path", None) or "unmatched")


def _coerce_meta(meta: Meta | dict[str, Any] | None) -> Meta | None:
    if meta is None:
        return None
    if isinstance(meta, Meta):
        return meta
    return Meta.model_validate(meta)


def cache_control_for(meta: Meta, status_code: int, now: datetime) -> str:
    if status_code != 200:
        return "no-store"
    if meta.freshness == "local":
        return "public, max-age=15"
    if meta.freshness == "stale":
        return "no-cache"
    if meta.freshness == "fresh" and meta.fresh_until is not None:
        remaining = int((ensure_utc(meta.fresh_until) - now).total_seconds())
        return f"public, max-age={max(0, min(remaining, 30))}"
    return "no-store"


def api_response(
    request: Request,
    content: dict[str, Any],
    *,
    meta: Meta | dict[str, Any] | None = None,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> Response:
    """Единый JSON-ответ с request_id, freshness-заголовками и ETag."""
    body = orjson.dumps(content)
    response_headers: dict[str, str] = {"Content-Type": "application/json"}
    request_id = getattr(request.state, "request_id", None)
    if request_id:
        response_headers["X-Request-Id"] = request_id
    if headers:
        response_headers.update(headers)

    now = utcnow()
    resolved_meta = _coerce_meta(meta)
    if resolved_meta is not None:
        response_headers["X-Data-Freshness"] = resolved_meta.freshness
        if resolved_meta.fetched_at is not None:
            age = int(max(0.0, (now - ensure_utc(resolved_meta.fetched_at)).total_seconds()))
            response_headers["X-Data-Age"] = str(age)
        if resolved_meta.job_id is not None:
            response_headers["X-Job-Id"] = str(resolved_meta.job_id)
        response_headers.setdefault("Cache-Control", cache_control_for(resolved_meta, status_code, now))
        if resolved_meta.stale:
            STALE_SERVED_TOTAL.labels(route=route_label(request)).inc()
    elif status_code != 200:
        response_headers.setdefault("Cache-Control", "no-store")

    if status_code == 200 and request.method in ("GET", "HEAD") and resolved_meta is not None:
        etag = '"' + hashlib.sha256(body).hexdigest()[:24] + '"'
        response_headers["ETag"] = etag
        if_none_match = request.headers.get("if-none-match", "")
        if if_none_match and etag in [token.strip() for token in if_none_match.split(",")]:
            return Response(status_code=304, headers=response_headers)

    return Response(content=body, status_code=status_code, headers=response_headers)


async def execute_http(request, operation, **kwargs):
    call = Call(request.app.state, route_label(request), request.scope)
    result = await operation(request=call, **kwargs)
    response = api_response(
        request, result.content, meta=result.meta, status_code=result.status_code, headers=result.headers
    )
    if result.cache_hit and (remember := request.scope.get("remember_metadata")):
        remember(response)
    response.background = result.background
    return response
