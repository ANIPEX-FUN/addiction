import asyncio
from datetime import timedelta
from pathlib import Path

from app.api.routes.streams import _player_items, _select_format
from app.core.admission import Admission
from app.core.config import Settings
from app.domain.freshness import utcnow
from app.domain.models import VideoSource
from app.ingestion.adapters.animego import listing
from app.ingestion.adapters.kodik import next_cursor
from app.ingestion.streams import Stream, expiry


def test_auto_keeps_all_qualities_and_independent_translations():
    items = [
        {"provider": "p", "source": "s", "translation": {"id": tid}, "kind": kind, "quality": quality}
        for tid, kind, quality in [
            (1, "embed", None), (1, "mp4", 1080), (1, "dash", 720),
            (1, "hls", 720), (1, "hls", 480), (2, "mp4", 720), (2, "dash", 720),
            (3, "embed", None), (3, "mp4", 360), (4, "embed", None),
        ]
    ]
    assert _select_format(items, None) == items
    assert _select_format(items, "auto") == [items[i] for i in (3, 4, 6, 8, 9)]
    assert _select_format(items, "mp4") == [items[i] for i in (1, 5, 8)]
    assert _select_format(items, "dash") == [items[i] for i in (2, 6)]


def test_stream_lifetimes():
    now = utcnow()
    url = "https://video1.cdnlibs.org/.%D0%B0s/uploads/demo.mp4"
    static = Stream(1, url, kind="mp4")
    assert expiry(static, now, "anilib") == now + timedelta(hours=12)
    assert expiry(static, now, "other") == now + timedelta(minutes=15)
    assert expiry(Stream(1, url + "?sig=test", kind="mp4"), now, "anilib") == now + timedelta(minutes=15)
    short = now + timedelta(minutes=3)
    assert expiry(Stream(1, url, kind="mp4", expires_at=short), now, "anilib") == short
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


def test_kodik_copies_keep_source_filtered_links():
    def row(source, provider):
        return (
            VideoSource(
                source=source,
                kind="embed",
                stream_key=f"1:2:3:{source}:embed:0:{provider}",
                url=f"https://player.example.invalid/seria/1/hash/720p?site={source}",
            ),
            None,
        )

    native = row("kodik", "")
    copy = row("animego", "kodik")
    other = row("animego", "cvh")
    assert [x["provider"] for x in _player_items([copy, other, native])] == ["cvh", "kodik"]
    assert _player_items([copy])[0]["source"] == "animego"
