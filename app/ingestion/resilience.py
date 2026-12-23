"""Resilience-слой исходящих запросов к источникам.

Содержит:
- token bucket на источник (rate_limit_rps / burst из ``source_state``);
- ограничение параллельных запросов (``concurrency``);
- circuit breaker: N ошибок → open на cooldown (30–120 с) → half-open проба;
- HTTP-клиент с явными таймаутами (шаг 2–5 с, операция 15–20 с), retry с
  exponential backoff + jitter на сетевые ошибки/5xx/429 и ``Retry-After``;
- метрики ``upstream_*`` и ``circuit_breaker_state``;
- формирование ``RawSnapshotRecord`` для каждого успешного JSON-ответа.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import quote, quote_plus

import httpx
import orjson
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.metrics import (
    CIRCUIT_BREAKER_STATE,
    UPSTREAM_LATENCY_SECONDS,
    UPSTREAM_RATE_LIMIT_HITS_TOTAL,
    UPSTREAM_REQUESTS_TOTAL,
)
from app.core.tracing import span
from app.domain.freshness import ensure_utc, utcnow
from app.domain.models import SourceState
from app.ingestion.contracts import (
    CircuitOpenError,
    RawResult,
    RawSnapshotRecord,
    SourceDisabledError,
    UpstreamError,
    UpstreamHTTPError,
    UpstreamNetworkError,
    UpstreamNotFoundError,
    UpstreamTimeoutError,
    content_hash,
    params_hash,
)

logger = logging.getLogger("addiction.ingestion.resilience")


@dataclass(frozen=True)
class SourceLimits:
    enabled: bool = True
    rate_limit_rps: float = 1.0
    burst: int = 1
    concurrency: int = 1
    circuit_open_until: datetime | None = None


class TokenBucket:
    """Асинхронный token bucket с резервированием слотов (rate + burst)."""

    def __init__(self, rate: float, burst: int, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = asyncio.Lock()
        self._rate = max(0.01, float(rate))
        self._burst = max(1, int(burst))
        self._tokens = float(self._burst)
        self._updated = self._clock()

    def configure(self, rate: float, burst: int) -> None:
        new_rate = max(0.01, float(rate))
        new_burst = max(1, int(burst))
        now = self._clock()
        elapsed = max(0.0, now - self._updated)
        self._tokens = min(float(new_burst), self._tokens + elapsed * self._rate)
        self._rate = new_rate
        self._burst = new_burst
        self._updated = now

    async def acquire(self, *, deadline: float) -> float:
        """Резервирует слот; спит, если нужно. Возвращает суммарное ожидание."""
        async with self._lock:
            now = self._clock()
            elapsed = max(0.0, now - self._updated)
            if elapsed > 0:
                self._tokens = min(float(self._burst), self._tokens + elapsed * self._rate)
                self._updated = now
            if self._tokens >= 1.0:
                self._tokens -= 1.0
                return 0.0
            wait = (1.0 - self._tokens) / self._rate
            if now + wait > deadline:
                raise UpstreamTimeoutError("rate limit wait exceeds operation deadline")
            self._tokens -= 1.0
            self._updated = now
        if wait > 0:
            await asyncio.sleep(wait)
        return wait


class SourceRuntime:
    """Процесс-локальное состояние источника: bucket, semaphore, счётчик ошибок."""

    def __init__(self, source: str, limits: SourceLimits) -> None:
        self.source = source
        self._bucket = TokenBucket(limits.rate_limit_rps, limits.burst)
        self._semaphore = asyncio.Semaphore(max(1, limits.concurrency))
        self._semaphore_size = max(1, limits.concurrency)
        self._consecutive_failures = 0
        self._open_count = 0
        self._configured = False

    def configure(self, limits: SourceLimits) -> None:
        if self._configured:
            self._bucket.configure(limits.rate_limit_rps, limits.burst)
        else:
            self._bucket = TokenBucket(limits.rate_limit_rps, limits.burst)
        self._configured = True
        size = max(1, int(limits.concurrency))
        if size != self._semaphore_size:
            # Новый лимит применяется со следующего запроса; уже идущие запросы
            # завершаются на старом семафоре.
            self._semaphore = asyncio.Semaphore(size)
            self._semaphore_size = size

    async def acquire(self, *, deadline: float) -> float:
        waited = await self._bucket.acquire(deadline=deadline)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise UpstreamTimeoutError("operation deadline exceeded while waiting for token")
        try:
            await asyncio.wait_for(self._semaphore.acquire(), timeout=remaining)
        except TimeoutError as exc:
            raise UpstreamTimeoutError("operation deadline exceeded while waiting for concurrency slot") from exc
        return waited

    def release(self) -> None:
        self._semaphore.release()

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    def record_success(self) -> None:
        self._consecutive_failures = 0
        self._open_count = 0
        CIRCUIT_BREAKER_STATE.labels(source=self.source).set(0)

    def record_client_error(self) -> None:
        """Источник ответил (например, 404) — значит, он жив и доступен."""
        self.record_success()

    def register_failure(self, *, threshold: int) -> int:
        self._consecutive_failures += 1
        if self._consecutive_failures >= threshold:
            self._open_count += 1
        return self._open_count

    def breaker_cooldown_s(self, *, base_s: float, max_s: float) -> float:
        exponent = max(0, self._open_count - 1)
        return float(min(max_s, base_s * (2**exponent)))


_RUNTIMES: dict[str, SourceRuntime] = {}


def get_runtime(source: str, limits: SourceLimits) -> SourceRuntime:
    runtime = _RUNTIMES.get(source)
    if runtime is None:
        runtime = SourceRuntime(source, limits)
        _RUNTIMES[source] = runtime
    runtime.configure(limits)
    return runtime


def reset_runtimes() -> None:
    """Сбрасывает процесс-локальное состояние источников (используется в тестах)."""
    _RUNTIMES.clear()


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(value.strip())
    except ValueError:
        try:
            seconds = (ensure_utc(parsedate_to_datetime(value)) - utcnow()).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return None
    if seconds < 0:
        return 0.0
    return seconds


class ResilientClient:
    """HTTP-клиент источника, применяющий лимиты, retry и circuit breaker."""

    def __init__(
        self,
        *,
        source: str,
        base_url: str,
        session_factory: async_sessionmaker[AsyncSession],
        settings: Settings,
        transport: httpx.AsyncBaseTransport | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self.source = source
        self.base_url = base_url.rstrip("/")
        self._session_factory = session_factory
        self._settings = settings
        self._clock = clock
        self._sleep = sleep
        timeout = httpx.Timeout(
            settings.upstream_http_timeout_s,
            connect=min(2.0, settings.upstream_http_timeout_s),
        )
        headers = {
            "User-Agent": settings.upstream_user_agent,
            "Accept": "application/json",
        }
        proxy = settings.proxy.strip() or None
        client_kwargs: dict[str, Any] = {
            "timeout": timeout,
            "headers": headers,
            "follow_redirects": True,
            "transport": transport,
        }
        if proxy is not None:
            client_kwargs["proxy"] = proxy
        self._client = httpx.AsyncClient(**client_kwargs)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> ResilientClient:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    def url_for(self, path: str) -> str:
        return f"{self.base_url}/{path.lstrip('/')}"

    async def _load_limits(self) -> SourceLimits:
        async with self._session_factory() as session:
            row = await session.get(SourceState, self.source)
            if row is None:
                return SourceLimits()
            return SourceLimits(
                enabled=bool(row.enabled),
                rate_limit_rps=float(row.rate_limit_rps or 0.0) or 1.0,
                burst=int(row.burst or 1),
                concurrency=int(row.concurrency or 1),
                circuit_open_until=row.circuit_open_until,
            )

    async def _open_breaker(self, runtime: SourceRuntime, message: str, *, cooldown_s: float) -> None:
        now = utcnow()
        open_until = now + timedelta(seconds=cooldown_s)
        try:
            async with self._session_factory() as session:
                row = await session.get(SourceState, self.source)
                if row is not None:
                    row.circuit_open_until = open_until
                    row.last_error = message[:2000]
                    await session.commit()
        except Exception as exc:  # noqa: BLE001 - breaker не должен маскировать исходную ошибку
            logger.warning(
                "breaker_persist_failed",
                extra={
                    "event": "breaker_persist_failed",
                    "source": self.source,
                    "error": f"{type(exc).__name__}: {exc}",
                },
            )
        CIRCUIT_BREAKER_STATE.labels(source=self.source).set(2)
        logger.warning(
            "circuit_breaker_opened",
            extra={
                "event": "circuit_breaker_opened",
                "source": self.source,
                "cooldown_s": cooldown_s,
                "error": message[:300],
            },
        )

    async def _record_failure(self, runtime: SourceRuntime, error: UpstreamError) -> None:
        settings = self._settings
        open_count = runtime.register_failure(threshold=settings.upstream_breaker_failures)
        if open_count > 0:
            cooldown = runtime.breaker_cooldown_s(
                base_s=settings.upstream_breaker_cooldown_s,
                max_s=settings.upstream_breaker_max_cooldown_s,
            )
            await self._open_breaker(runtime, f"{type(error).__name__}: {error}", cooldown_s=cooldown)

    async def request_json(
        self,
        method: str,
        path_or_url: str,
        *,
        operation: str,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        deadline: float | None = None,
        params_for_hash: dict[str, Any] | None = None,
        html: bool = False,
        form: dict | None = None,
        headers: dict | None = None,
        secret: str | None = None,
    ) -> RawResult:
        """Выполняет JSON-запрос к источнику с retry/breaker/лимитами."""
        settings = self._settings
        url = path_or_url if path_or_url.startswith("http") else self.url_for(path_or_url)
        if deadline is None:
            deadline = self._clock() + settings.upstream_operation_timeout_s

        limits = await self._load_limits()
        if not limits.enabled:
            UPSTREAM_REQUESTS_TOTAL.labels(source=self.source, operation=operation, result="disabled").inc()
            raise SourceDisabledError(f"source {self.source!r} is disabled in source_state")
        runtime = get_runtime(self.source, limits)

        now = utcnow()
        breaker_until = ensure_utc(limits.circuit_open_until) if limits.circuit_open_until else None
        if breaker_until is not None and breaker_until > now:
            CIRCUIT_BREAKER_STATE.labels(source=self.source).set(2)
            UPSTREAM_REQUESTS_TOTAL.labels(source=self.source, operation=operation, result="circuit_open").inc()
            raise CircuitOpenError(f"circuit breaker is open for {self.source!r} until {breaker_until.isoformat()}")
        half_open = breaker_until is not None
        if half_open:
            # Atomically lease the single probe across worker replicas.
            lease = now + timedelta(seconds=settings.upstream_operation_timeout_s)
            async with self._session_factory.begin() as session:
                claimed = await session.scalar(
                    update(SourceState)
                    .where(SourceState.source == self.source, SourceState.circuit_open_until == breaker_until)
                    .values(circuit_open_until=lease)
                    .returning(SourceState.source)
                )
                if not claimed:
                    raise CircuitOpenError("probe already claimed")

        CIRCUIT_BREAKER_STATE.labels(source=self.source).set(1 if half_open else 0)

        max_attempts = 1 if half_open else max(1, int(settings.upstream_max_attempts))
        attempt = 1
        last_error: UpstreamError | None = None

        while attempt <= max_attempts:
            remaining = deadline - self._clock()
            if remaining <= 1e-6:
                last_error = UpstreamTimeoutError(f"operation deadline exceeded before {operation} attempt {attempt}")
                break
            try:
                await runtime.acquire(deadline=deadline)
            except UpstreamError as exc:
                last_error = exc
                break

            started = time.perf_counter()
            retry_after: float | None = None
            try:
                http_timeout = min(settings.upstream_http_timeout_s, max(0.05, deadline - self._clock()))
                try:
                    async with asyncio.timeout(http_timeout):
                        with span("source.request", source=self.source, operation=operation):
                            response = await self._client.request(
                                method,
                                url,
                                params=params,
                                json=json_body,
                                data=form,
                                headers=headers,
                                follow_redirects=not secret,
                            )
                except (TimeoutError, httpx.TimeoutException) as exc:
                    UPSTREAM_LATENCY_SECONDS.labels(source=self.source, operation=operation).observe(
                        time.perf_counter() - started
                    )
                    UPSTREAM_REQUESTS_TOTAL.labels(source=self.source, operation=operation, result="timeout").inc()
                    last_error = UpstreamTimeoutError(
                        f"{operation} timed out after {settings.upstream_http_timeout_s:.1f}s ({type(exc).__name__}): {exc}"
                    )
                    retry_after = None
                except httpx.HTTPError as exc:
                    UPSTREAM_LATENCY_SECONDS.labels(source=self.source, operation=operation).observe(
                        time.perf_counter() - started
                    )
                    UPSTREAM_REQUESTS_TOTAL.labels(
                        source=self.source, operation=operation, result="network_error"
                    ).inc()
                    last_error = UpstreamNetworkError(f"{operation} transport error: {exc}")
                else:
                    latency = time.perf_counter() - started
                    UPSTREAM_LATENCY_SECONDS.labels(source=self.source, operation=operation).observe(latency)
                    status = response.status_code
                    if half_open and status < 500 and status != 429:
                        async with self._session_factory.begin() as session:
                            await session.execute(
                                update(SourceState)
                                .where(SourceState.source == self.source, SourceState.circuit_open_until == lease)
                                .values(circuit_open_until=None)
                            )
                    if 200 <= status < 300:
                        try:
                            raw_bytes = response.content
                            if secret:
                                for value in (quote(secret, safe=""), quote_plus(secret), secret):
                                    raw_bytes = raw_bytes.replace(value.encode(), b"REDACTED")
                            payload = response.text if html else orjson.loads(raw_bytes)
                        except ValueError as exc:
                            UPSTREAM_REQUESTS_TOTAL.labels(
                                source=self.source, operation=operation, result="invalid_json"
                            ).inc()
                            raise UpstreamError(f"{operation} returned invalid JSON: {exc}") from exc
                        UPSTREAM_REQUESTS_TOTAL.labels(source=self.source, operation=operation, result="ok").inc()
                        runtime.record_success()
                        fetched_at = utcnow()

                        snapshot = RawSnapshotRecord(
                            source=self.source,
                            operation=operation,
                            params_hash=params_hash(
                                params_for_hash
                                if params_for_hash is not None
                                else {
                                    "method": method.upper(),
                                    "url": url,
                                    "params": params or {},
                                    "json": json_body,
                                }
                            ),
                            source_url=str(response.request.url),
                            http_status=status,
                            payload=payload,
                            payload_bytes=len(raw_bytes),
                            content_hash=content_hash(raw_bytes),
                            fetched_at=fetched_at,
                            expires_at=fetched_at + timedelta(days=settings.raw_snapshot_ttl_days),
                        )
                        return RawResult(
                            source=self.source,
                            operation=operation,
                            payload=payload,
                            fetched_at=fetched_at,
                            http_status=status,
                            snapshots=[snapshot],
                            request={
                                "method": method.upper(),
                                "url": url,
                                "params": params or {},
                                "json": json_body,
                            },
                        )
                    if status == 404:
                        UPSTREAM_REQUESTS_TOTAL.labels(
                            source=self.source, operation=operation, result="not_found"
                        ).inc()
                        runtime.record_client_error()
                        raise UpstreamNotFoundError(f"{operation}: {url} returned HTTP 404")
                    if status == 429:
                        UPSTREAM_RATE_LIMIT_HITS_TOTAL.labels(source=self.source).inc()
                        UPSTREAM_REQUESTS_TOTAL.labels(
                            source=self.source, operation=operation, result="rate_limited"
                        ).inc()
                        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                        last_error = UpstreamHTTPError(429, f"{operation} rate limited (HTTP 429)", retryable=True)
                    elif status >= 500:
                        retry_after = _parse_retry_after(response.headers.get("Retry-After"))
                        UPSTREAM_REQUESTS_TOTAL.labels(
                            source=self.source, operation=operation, result="http_error"
                        ).inc()
                        last_error = UpstreamHTTPError(status, f"{operation} failed with HTTP {status}", retryable=True)
                    else:
                        UPSTREAM_REQUESTS_TOTAL.labels(
                            source=self.source, operation=operation, result="http_error"
                        ).inc()
                        runtime.record_client_error()
                        raise UpstreamHTTPError(
                            status,
                            f"{operation} failed with HTTP {status}",
                            retryable=False,
                        )
            finally:
                runtime.release()

            assert last_error is not None
            if retry_after is not None and (attempt >= max_attempts or retry_after + 0.55 >= deadline - self._clock()):
                await self._open_breaker(runtime, str(last_error), cooldown_s=retry_after)
                raise last_error
            if attempt >= max_attempts:
                break
            base = settings.upstream_retry_base_delay_s
            delay = min(settings.upstream_retry_max_delay_s, base * (2 ** (attempt - 1)))
            if retry_after is not None:
                delay = retry_after
            delay += random.uniform(0.0, min(max(delay * 0.25, 0.05), 0.5))
            if deadline - self._clock() <= delay + 0.05:
                break
            await self._sleep(delay)
            attempt += 1

        error = last_error or UpstreamError(f"{operation} failed")
        if half_open:
            runtime.register_failure(threshold=1)
            await self._open_breaker(
                runtime,
                str(error),
                cooldown_s=runtime.breaker_cooldown_s(
                    base_s=settings.upstream_breaker_cooldown_s, max_s=settings.upstream_breaker_max_cooldown_s
                ),
            )
        else:
            await self._record_failure(runtime, error)
        raise error


__all__ = [
    "ResilientClient",
    "SourceLimits",
    "SourceRuntime",
    "TokenBucket",
    "get_runtime",
    "reset_runtimes",
]
