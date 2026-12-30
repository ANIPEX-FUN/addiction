"""Тонкий отказоустойчивый клиент Redis для горячего кэша.

Политика:
- короткие таймауты (по умолчанию 100 мс), без бесконечных ретраев;
- при ошибке circuit breaker открывается на несколько секунд, и все
  последующие чтения/записи мгновенно пропускаются (fail-open → PostgreSQL);
- ошибки Redis никогда не ломают пользовательский запрос.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import OrderedDict
from typing import Any

import orjson
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.metrics import CACHE_READS_TOTAL, CACHE_WRITES_TOTAL, REDIS_AVAILABLE

logger = logging.getLogger("addiction.cache")


class Cache:
    """Кэш с префиксом ключей и fail-open поведением."""

    def __init__(self, settings: Settings) -> None:
        # Repeated metadata reads and expensive public directories only.
        # Never cache stream links or job status locally.
        self._hot: OrderedDict[str, tuple[float, bytes | None]] = OrderedDict()
        self._loads: dict[str | tuple, asyncio.Future] = {}
        self._prefix = settings.cache_prefix.strip(":")
        if settings.poster_base_url:
            self._prefix += ":lazy-posters"
        self._socket_timeout = settings.redis_socket_timeout_ms / 1000
        self._connect_timeout = settings.redis_connect_timeout_ms / 1000
        self._cooldown = settings.redis_breaker_cooldown_s
        self._breaker_open_until = 0.0
        self._degraded_logged = False
        self._client: Redis | None = None
        if settings.redis_url_or_none:
            self._client = Redis.from_url(
                settings.redis_url_or_none,
                socket_connect_timeout=self._connect_timeout,
                socket_timeout=self._socket_timeout,
                retry=Retry(NoBackoff(), 0),
                health_check_interval=30,
                decode_responses=False,
            )

    @property
    def enabled(self) -> bool:
        return self._client is not None

    def _key(self, key: str) -> str:
        return f"{self._prefix}:{key}" if self._prefix else key

    def _breaker_open(self) -> bool:
        return time.monotonic() < self._breaker_open_until

    def _trip(self, exc: BaseException) -> None:
        self._breaker_open_until = time.monotonic() + self._cooldown
        REDIS_AVAILABLE.set(0)
        if not self._degraded_logged:
            self._degraded_logged = True
            logger.warning(
                "redis_degraded",
                extra={"event": "redis_degraded", "error": f"{type(exc).__name__}: {exc}"},
            )

    def _recovered(self) -> None:
        self._breaker_open_until = 0.0
        REDIS_AVAILABLE.set(1)
        if self._degraded_logged:
            self._degraded_logged = False
            logger.info("redis_recovered", extra={"event": "redis_recovered"})

    async def coalesce(self, key, load):
        """Let identical concurrent misses share the first caller's database read."""
        pending = self._loads.get(key)
        if pending is not None:
            return await asyncio.shield(pending)
        future = asyncio.get_running_loop().create_future()
        self._loads[key] = future
        try:
            result = await load()
            future.set_result(result)
            return result
        except BaseException as error:
            future.set_exception(error)
            future.exception()  # The leader re-raises even if there are no followers.
            raise
        finally:
            self._loads.pop(key, None)

    async def popular_archive(self, anime_id: int, day: int) -> bool:
        """Cache one marker per UTC day, shared across endpoints and replicas."""
        if self._client is None or self._breaker_open():
            return False
        try:
            key = self._key(f"demand:{anime_id}")
            async with asyncio.timeout(0.075), self._client.pipeline(transaction=True) as pipe:
                pipe.zremrangebyscore(key, "-inf", day - 7)
                pipe.zadd(key, {str(day): day}, nx=True)
                pipe.expire(key, 7 * 86400)
                pipe.zcard(key)
                return (await pipe.execute())[-1] >= 3
        except (TimeoutError, RedisError, OSError) as exc:
            self._trip(exc)
            return False

    def current(self, marker):
        key, until = marker
        return until > time.monotonic() and self._hot.get(key, (0, None))[0] == until

    def _remember(self, key, until, body):
        self._hot[key] = (until, body)
        self._hot.move_to_end(key)
        if len(self._hot) > 256:
            self._hot.popitem(last=False)

    @staticmethod
    def _directory(key):
        return key.startswith(("catalog:v6:", "directory:translations:"))

    async def get_json(self, key: str, *, scope=None) -> Any | None:
        if self._client is None:
            CACHE_READS_TOTAL.labels(layer="redis", result="disabled").inc()
            return None
        now = time.monotonic()
        until, body = self._hot.get(key, (0, None))
        if until > now and body is not None:
            CACHE_READS_TOTAL.labels(layer="memory", result="hit").inc()
            if scope is not None:
                scope["hot_marker"] = (key, until)
            return orjson.loads(body)
        if self._breaker_open():
            CACHE_READS_TOTAL.labels(layer="redis", result="degraded").inc()
            return None
        try:
            if self._directory(key) or key.startswith(("anime:", "search:", "schedule:", "updates:", "season:")):
                async with self._client.pipeline(transaction=False) as pipe:
                    pipe.get(self._key(key)).pttl(self._key(key))
                    raw, ttl = await pipe.execute()
                if raw and len(raw) <= 65536 and ttl > 0:
                    # Bound by the observed Redis lifetime, including network time.
                    self._remember(key, now + min(60, ttl / 1000), raw if until > now or self._directory(key) else None)
            else:
                raw = await self._client.get(self._key(key))
        except (TimeoutError, RedisError, OSError) as exc:
            CACHE_READS_TOTAL.labels(layer="redis", result="error").inc()
            self._trip(exc)
            return None
        except Exception as exc:  # noqa: BLE001 - кэш никогда не должен ронять запрос
            CACHE_READS_TOTAL.labels(layer="redis", result="error").inc()
            self._trip(exc)
            return None

        self._recovered()
        if raw is None:
            CACHE_READS_TOTAL.labels(layer="redis", result="miss").inc()
            return None
        try:
            value = orjson.loads(raw)
        except orjson.JSONDecodeError:
            self._hot.pop(key, None)
            CACHE_READS_TOTAL.labels(layer="redis", result="invalid").inc()
            return None
        CACHE_READS_TOTAL.labels(layer="redis", result="hit").inc()
        return value

    async def set_json(self, key: str, value: Any, ttl_s: int) -> bool:
        if self._client is None or ttl_s <= 0:
            return False
        try:
            payload = orjson.dumps(value)
            self._hot.pop(key, None)
            if self._directory(key) and len(payload) <= 65536:
                # A Redis timeout must not restart expensive sorts on each request.
                self._remember(key, time.monotonic() + min(60, ttl_s), payload)
            if self._breaker_open():
                CACHE_WRITES_TOTAL.labels(layer="redis", result="degraded").inc()
                return False
            await self._client.set(self._key(key), payload, ex=max(1, int(ttl_s)))
        except (TimeoutError, RedisError, OSError, TypeError) as exc:
            CACHE_WRITES_TOTAL.labels(layer="redis", result="error").inc()
            self._trip(exc)
            return False
        except Exception as exc:  # noqa: BLE001
            CACHE_WRITES_TOTAL.labels(layer="redis", result="error").inc()
            self._trip(exc)
            return False

        self._recovered()
        CACHE_WRITES_TOTAL.labels(layer="redis", result="ok").inc()
        return True

    async def ping(self) -> bool:
        """Проверка для /readyz и /api/v2/sources. Не влияет на breaker."""
        if self._client is None:
            return False
        try:
            pong = await asyncio.wait_for(self._client.ping(), timeout=self._socket_timeout + 0.05)
        except Exception as exc:  # noqa: BLE001
            REDIS_AVAILABLE.set(0)
            logger.debug("redis_ping_failed", extra={"error": f"{type(exc).__name__}: {exc}"})
            return False
        if pong:
            self._recovered()
        return bool(pong)

    async def close(self) -> None:
        if self._client is not None:
            try:
                await asyncio.wait_for(
                    self._client.aclose(),
                    timeout=max(0.5, self._socket_timeout + self._connect_timeout + 0.3),
                )
            except Exception:  # noqa: BLE001 - закрытие кэша не должно блокировать shutdown
                logger.debug("redis_close_failed", exc_info=True)

    def invalidate_local_state(self) -> None:
        """Сброс breaker (используется в тестах)."""
        self._hot.clear()
        self._breaker_open_until = 0.0
        self._degraded_logged = False


def create_cache(settings: Settings) -> Cache:
    return Cache(settings)
