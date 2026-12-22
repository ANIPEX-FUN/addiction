import asyncio
from datetime import timedelta
from pathlib import Path

from app.core.admission import Admission
from app.core.config import Settings
from app.domain.freshness import utcnow
from app.ingestion.adapters.animego import listing
from app.ingestion.adapters.kodik import next_cursor
from app.ingestion.streams import Stream, expiry


def test_stream_lifetimes():
    now = utcnow()
    for kind in ("mp4", "dash", "hls"):
        assert expiry(Stream(1, "https://example.invalid/a", kind=kind), now) == now + timedelta(minutes=15)
    assert expiry(Stream(1, "https://example.invalid/?exp=oops", kind="mp4"), now) == now
    assert expiry(Stream(1, "https://example.invalid/?expires=123"), now) < now
    assert next_cursor({"next_page": "https://example.invalid/?token=redacted&next=abc"}) == "abc"


def test_search_contract():
    rows = listing(Path("tests/fixtures/animego-search.html").read_text(encoding="utf8"))
    assert rows[0].anime.external_ids[0].external_id.endswith("-103")


async def test_load_shedding_keeps_priority_reads():
    started = asyncio.Event()
    release = asyncio.Event()
    statuses = []

    async def inner(scope, receive, send):
        if scope["path"].endswith("search"):
            started.set()
            await release.wait()
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def send(msg):
        if "status" in msg:
            statuses.append(msg["status"])

    middleware = Admission(inner, Settings(max_inflight=1))

    async def call(route):
        await middleware(
            {"type": "http", "path": "/api/v2/" + route, "method": "GET", "app": type("App", (), {"state": None})()},
            None,
            send,
        )

    current = asyncio.create_task(call("search"))
    await started.wait()
    await call("catalog")
    await call("anime/1")
    release.set()
    await current
    assert statuses == [503, 200, 200]
