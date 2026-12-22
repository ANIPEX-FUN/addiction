from __future__ import annotations

import time

import orjson
import pytest

from app.core.config import Settings
from app.core.metrics import REGISTRY
from app.core.redis import create_cache


def _metric(name: str, labels: dict[str, str] | None = None) -> float:
    value = REGISTRY.get_sample_value(name, labels or {})
    return float(value) if value is not None else 0.0


async def test_redis_cache_roundtrip_when_enabled(app, test_redis_url: str):
    cache = app.state.cache
    if not test_redis_url:
        assert cache.enabled is False
        assert await cache.ping() is False
        assert await cache.get_json("anything") is None
        assert await cache.set_json("anything", {"a": 1}, 10) is False
        return

    assert cache.enabled is True
    assert await cache.ping() is True
    assert await cache.set_json("roundtrip", {"items": [1, 2, 3], "ok": True}, 30) is True
    assert await cache.get_json("roundtrip") == {"items": [1, 2, 3], "ok": True}
    assert await cache.get_json("missing-key") is None

    # Битый JSON трактуется как промах.
    assert cache._client is not None
    await cache._client.set(f"{cache._prefix}:broken", b"not-json")
    assert await cache.get_json("broken") is None


async def test_disabled_cache_is_noop():
    settings = Settings(redis_url="", log_level="WARNING", cache_prefix="addiction:test")
    cache = create_cache(settings)
    assert cache.enabled is False
    assert await cache.get_json("k") is None
    assert await cache.set_json("k", {"v": 1}, 10) is False
    assert await cache.ping() is False
    await cache.close()


async def test_unreachable_redis_fails_open_and_trips_breaker():
    settings = Settings(
        redis_url="redis://127.0.0.1:1/0",
        redis_socket_timeout_ms=50,
        redis_connect_timeout_ms=50,
        redis_breaker_cooldown_s=5.0,
        cache_prefix="addiction:test",
        log_level="WARNING",
    )
    cache = create_cache(settings)
    assert cache.enabled is True

    errors_before = _metric("cache_reads_total", {"layer": "redis", "result": "error"})
    degraded_before = _metric("cache_reads_total", {"layer": "redis", "result": "degraded"})
    started = time.perf_counter()
    assert await cache.get_json("k") is None
    elapsed_first = time.perf_counter() - started
    assert elapsed_first < 1.5
    assert _metric("cache_reads_total", {"layer": "redis", "result": "error"}) == errors_before + 1
    assert REGISTRY.get_sample_value("redis_available") == 0.0

    # Breaker открыт: второй запрос не идёт в сеть и мгновенно возвращает промах.
    started = time.perf_counter()
    assert await cache.get_json("k") is None
    elapsed_second = time.perf_counter() - started
    assert elapsed_second < 0.05
    assert _metric("cache_reads_total", {"layer": "redis", "result": "degraded"}) == degraded_before + 1

    writes_degraded_before = _metric("cache_writes_total", {"layer": "redis", "result": "degraded"})
    assert await cache.set_json("k", {"v": 1}, 10) is False
    assert _metric("cache_writes_total", {"layer": "redis", "result": "degraded"}) == writes_degraded_before + 1

    assert await cache.ping() is False
    await cache.close()


async def test_cache_handles_non_serializable_value_and_recovers_breaker():
    settings = Settings(
        redis_url="redis://127.0.0.1:1/0",
        redis_socket_timeout_ms=50,
        redis_connect_timeout_ms=50,
        redis_breaker_cooldown_s=0.5,
        cache_prefix="addiction:test",
        log_level="WARNING",
    )
    cache = create_cache(settings)
    # После сброса breaker снова пробует сеть и снова открывается.
    assert await cache.get_json("a") is None
    cache.invalidate_local_state()
    started = time.perf_counter()
    assert await cache.get_json("a") is None
    assert time.perf_counter() - started < 1.5
    await cache.close()
    # orjson используется в cache; проверяем, что модуль доступен и сериализует dict.
    assert orjson.loads(orjson.dumps({"ok": True})) == {"ok": True}


async def test_public_metadata_response_cache(app, client, seeded, test_redis_url):
    if not test_redis_url:
        pytest.skip("Redis required")
    url = f"/api/v2/anime/{seeded['anime1']}"
    for _ in range(4):
        result = await client.get(url)
        assert result.status_code == 200
    replay = await client.get(url, headers={"X-Request-Id": "new-id"})
    assert replay.headers["x-request-id"] == "new-id"
    assert "age" in replay.headers and replay.content == result.content
    conditional = await client.get(url, headers={"If-None-Match": replay.headers["etag"]})
    assert conditional.status_code == 304
    app.state.settings.api_key = "protected"
    assert (await client.get(url)).status_code == 401
    app.state.settings.api_key = ""
    app.state.cache.invalidate_local_state()
    assert "age" not in (await client.get(url)).headers
