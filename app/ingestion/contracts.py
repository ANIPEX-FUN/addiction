"""Контракты ingestion-слоя: адаптеры источников, сырые ответы и ошибки.

Модуль не импортируется из ``app.api``: ходить во внешние источники из
request path API запрещено (guardrail ``upstream_calls_from_api_total == 0``).
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol, runtime_checkable

import orjson


class UpstreamError(RuntimeError):
    """Ошибка обращения к источнику. ``retryable`` читает воркер очереди."""

    retryable = True


class UpstreamTimeoutError(UpstreamError):
    retryable = True


class UpstreamNetworkError(UpstreamError):
    retryable = True


class UpstreamHTTPError(UpstreamError):
    """Неуспешный HTTP-ответ после исчерпания retry."""

    def __init__(self, status_code: int, message: str, *, retryable: bool | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        if retryable is not None:
            self.retryable = retryable
        else:
            self.retryable = status_code == 429 or status_code >= 500


class UpstreamNotFoundError(UpstreamError):
    """Источник ответил 404: сущности там нет."""

    retryable = False


class CircuitOpenError(UpstreamError):
    """Circuit breaker открыт: запрос не выполнялся."""

    retryable = True


class SourceDisabledError(UpstreamError):
    """Источник выключен в ``source_state.enabled``."""

    retryable = True


class InvalidPayloadError(UpstreamError):
    """Источник вернул неожиданный формат (не лечится retry)."""

    retryable = False


@dataclass(frozen=True)
class RawSnapshotRecord:
    """Один сырой ответ источника, готовый к записи в ``raw_snapshots``."""

    source: str
    operation: str
    params_hash: str
    source_url: str
    http_status: int
    payload: Any
    payload_bytes: int
    content_hash: str
    fetched_at: datetime
    expires_at: datetime | None = None


@dataclass
class RawResult:
    """Результат операции адаптера: основной payload и все сырые ответы."""

    source: str
    operation: str
    payload: Any
    fetched_at: datetime
    http_status: int = 200
    snapshots: list[RawSnapshotRecord] = field(default_factory=list)
    request: dict[str, Any] = field(default_factory=dict)


def canonical_json(value: Any) -> bytes:
    return orjson.dumps(value, option=orjson.OPT_SORT_KEYS)


def params_hash(parts: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(dict(parts))).hexdigest()[:32]


def content_hash(raw_bytes: bytes) -> str:
    return hashlib.sha256(raw_bytes).hexdigest()


@runtime_checkable
class SourceAdapter(Protocol):
    """Минимальный контракт адаптера источника (architecture.md, раздел 6.1)."""

    source: str

    async def fetch_anime(self, external_id: str) -> RawResult: ...

    async def search(self, query: str, **filters: Any) -> RawResult: ...

    async def schedule(self) -> RawResult: ...


__all__ = [
    "CircuitOpenError",
    "InvalidPayloadError",
    "RawResult",
    "RawSnapshotRecord",
    "SourceAdapter",
    "SourceDisabledError",
    "UpstreamError",
    "UpstreamHTTPError",
    "UpstreamNetworkError",
    "UpstreamNotFoundError",
    "UpstreamTimeoutError",
    "canonical_json",
    "content_hash",
    "params_hash",
]
