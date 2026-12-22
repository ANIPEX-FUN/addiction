import ast
import json
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest

from app.core.config import Settings
from app.domain.freshness import utcnow
from app.ingestion.adapters import aniliberty as al
from app.ingestion.adapters import shikimori as sh
from app.ingestion.contracts import SourceAdapter, UpstreamNotFoundError, UpstreamTimeoutError
from app.ingestion.resilience import ResilientClient, SourceLimits, TokenBucket, _parse_retry_after, reset_runtimes


def fixture(name):
    return json.loads((Path("tests/fixtures") / name).read_bytes())


def test_details():
    release = al.normalize_release(fixture("al_release.json"), with_episodes=True, with_translations=True)
    assert len(release.episodes) == 11 and sum(e.is_released for e in release.episodes) == 10
    assert release.translations[0].series_to == 11
    assert any(i.source == "shikimori" and i.external_id == "61014" for i in release.anime.external_ids)
    anime = sh.normalize_anime(fixture("sh_52991.json"))
    assert len(anime.episodes) == 28
    assert anime.episodes[-1].air_date.isoformat() == "2024-03-22"
    assert anime.translations == []
    assert sh.season_param(2026, "autumn") == "fall_2026"


def test_schedule_rollover():
    now = datetime(2026, 12, 22, 13, tzinfo=UTC)
    item = {"release": {"id": 1, "publish_day": {"value": 2}}, "next_release_episode_number": 3}
    _, entries = al.normalize_schedule_items([item], now=now)[0]
    assert entries[0].air_at == now.replace(hour=12) + timedelta(days=7)


async def test_bucket_deadline_does_not_reserve_token():
    clock = [0.0]
    bucket = TokenBucket(1, 1, clock=lambda: clock[0])
    assert await bucket.acquire(deadline=1) == 0
    with pytest.raises(UpstreamTimeoutError):
        await bucket.acquire(deadline=0.1)
    clock[0] = 1.0
    assert await bucket.acquire(deadline=2) == 0


async def test_retry_after_and_permanent_errors(monkeypatch):
    reset_runtimes()
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    async def limits():
        return SourceLimits(burst=5)

    def respond(request):
        if not waits:
            return httpx.Response(429, headers={"Retry-After": "6"})
        if request.url.path == "/missing":
            return httpx.Response(404)
        return httpx.Response(200, json={"id": 1})

    async with ResilientClient(
        source="fixture",
        base_url="https://fixture.invalid",
        settings=Settings(),
        session_factory=None,
        transport=httpx.MockTransport(respond),
        sleep=sleep,
    ) as client:
        monkeypatch.setattr(client, "_load_limits", limits)
        assert (await client.request_json("GET", "/1", operation="detail")).payload["id"] == 1
        with pytest.raises(UpstreamNotFoundError):
            await client.request_json("GET", "/missing", operation="detail")
    assert len(waits) == 1 and waits[0] >= 6
    assert 7 < _parse_retry_after(format_datetime(utcnow() + timedelta(seconds=9))) <= 9


def test_api_import_boundary():
    forbidden = {"anime_parsers_ru", "aiohttp", "requests", "httpx", "app.ingestion", "app.workers.handlers"}
    for path in Path("app/api").rglob("*.py"):
        code = path.read_text(encoding="utf-8-sig")
        for node in ast.walk(ast.parse(code)):
            modules = []
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            if isinstance(node, ast.Import):
                modules = [name.name for name in node.names]
            assert not any(m == f or m.startswith(f + ".") for m in modules for f in forbidden), path
        assert "https://" not in code and "http://" not in code


@pytest.mark.parametrize("cls", [al.AniLibertyAdapter, sh.ShikimoriAdapter])
async def test_protocol(cls):
    async with cls(
        settings=Settings(), session_factory=None, transport=httpx.MockTransport(lambda r: httpx.Response(200))
    ) as adapter:
        assert isinstance(adapter, SourceAdapter)


async def test_same_key_concurrent_misses_share_query():
    import asyncio

    from app.core.redis import Cache

    cache = Cache(Settings(redis_url=""))
    calls = 0

    async def load():
        nonlocal calls
        calls += 1
        await asyncio.sleep(0)
        return {"items": [1]}

    results = await asyncio.gather(*(cache.coalesce("query", load) for _ in range(10)))
    assert all(v == {"items": [1]} for v in results)
    assert calls == 1
    await cache.coalesce("query", load)
    assert calls == 2
