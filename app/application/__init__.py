"""Shared request state and structured results for in-process application calls."""

from dataclasses import dataclass, field
from typing import Any

from app.api.schemas.common import Meta


@dataclass(slots=True)
class Call:
    resources: Any
    operation: str
    scope: dict = field(default_factory=dict)


@dataclass(slots=True)
class Result:
    content: dict
    status_code: int
    headers: dict
    meta: Meta | None = None
    cache_hit: bool = False
    background: Any = None


def route_label(request: Call):
    return request.operation


def api_response(request: Call, content: dict, *, meta=None, status_code=200, headers=None) -> Result:
    return Result(content, status_code, headers or {}, Meta.model_validate(meta) if meta is not None else None)


def payload_with_meta(data: dict, meta: Meta):
    return {**data, "meta": meta.model_dump()}
