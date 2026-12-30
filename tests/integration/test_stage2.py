import json
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import func, select, update

from app.core.metrics import REGISTRY
from app.domain.freshness import utcnow
from app.domain.models import (
    Anime,
    AnimeExternalId,
    Episode,
    Job,
    RawSnapshot,
    ScheduleEntry,
    SourceState,
    Translation,
    UpdateEntry,
    VideoSource,
)
from app.ingestion.adapters.kodik import TokenRejected
from app.ingestion.contracts import UpstreamError
from app.ingestion.resilience import reset_runtimes
from app.workers.handlers import register_default_handlers
from app.workers.queue import SOURCE_JOB_KINDS
from app.workers.registry import WorkerContext, handlers_for


def fixture(name):
    return (Path("tests/fixtures") / name).read_bytes()


@pytest.fixture
async def invoke(app):
    reset_runtimes()
    register_default_handlers()
    factory = app.state.session_factory
    async with factory.begin() as session:
        await session.execute(update(SourceState).values(burst=100, rate_limit_rps=100))

    async def run(source, kind, respond, settings=None, **payload):
        ctx = WorkerContext(
            settings or app.state.settings, source, "fixture", app.state.engine, factory, httpx.MockTransport(respond)
        )
        await handlers_for(source)[kind](ctx, Job(source=source, kind=kind, payload=payload))

    yield run
    reset_runtimes()


@pytest.mark.parametrize("prefix", ["", "very-long-" * 10])
async def test_animego_widgets_and_resolution(app, client, invoke, prefix):
    slug = prefix + "kulinarnyye-skitaniya-v-parallel-nom-mire-2-3261"

    def respond(req):
        path = req.url.path
        file = {
            "/anime/" + slug: "animego.html",
            "/player/3261": "agp.json",
            "/": "animego-home.html",
            "/search/anime": "animego-search.html",
            "/anime": "animego-search.html",
        }.get(path)
        if path.startswith("/player/videos/"):
            file = "agv.json"
        return httpx.Response(200, content=fixture(file), headers={"content-type": "text/html; charset=utf-8"})

    await invoke("animego", "sync_anime", respond, external_id=slug)
    assert (await client.get("/api/v2/anime/by-external/animego/" + slug)).status_code == 200
    await invoke("links", "resolve_stream", respond, anime_id=1, number=2, season=1)
    response = await client.get("/api/v2/anime/1/episodes/2/streams?quality=720")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["meta"]["refresh_queued"]
    assert {x["kind"] for x in response.json()["items"]} == {"embed"}
    async with app.state.session_factory.begin() as session:
        await session.execute(update(Job).where(Job.kind == "resolve_stream").values(state="done"))
    again = await client.get("/api/v2/anime/1/episodes/2/streams?quality=720")
    assert not again.json()["meta"]["refresh_queued"]
    for kind in ("sync_schedule", "sync_updates", "remote_search", "backfill"):
        await invoke("animego", kind, respond, query="naruto")
    async with app.state.session_factory() as session:
        assert await session.scalar(select(ScheduleEntry))
        assert await session.scalar(select(UpdateEntry))
        assert await session.scalar(select(func.count()).select_from(RawSnapshot)) == 9
        assert await session.scalar(select(func.count()).select_from(Translation)) == 2


async def test_kodik_credentials_and_links(app, invoke, client):
    token = "test-secret+value"
    settings = app.state.settings.model_copy(
        update={"kodik_token": token, "secret_key": Fernet.generate_key().decode()}
    )

    pages = []

    def respond(req):
        assert token not in str(req.url) and parse_qs(req.content.decode())["token"] == [token]
        data = json.loads(fixture("kodik.json"))
        form = parse_qs(req.content.decode())
        if "with_episodes" in form:
            pages.append(form.get("next", [None])[0])
            data["results"] = data["results"][1:] if "next" in form else data["results"][:1]
        # The second page is terminal. Repeating the cursor simulates a loop.
        data["next_page"] = (
            None if "next" in form else "https://kodik-api.com/list?token=" + token.replace("+", "%2B") + "&next=abc"
        )
        data["results"][0]["material_data"]["next_episode_at"] = (utcnow() + timedelta(hours=2)).isoformat()
        return httpx.Response(200, json=data)

    for kind in (
        "refresh_kodik_token",
        "validate_token",
        "sync_anime",
        "remote_search",
        "sync_schedule",
        "backfill",
        "resolve_stream",
    ):
        await invoke("kodik", kind, respond, settings, external_id="52991", query="frieren", number=1)
    async with app.state.session_factory() as session:
        assert pages == [None, "abc", None, "abc"]
        state = await session.get(SourceState, "kodik")
        assert state.token_checked_at and token not in state.token
        assert Fernet(settings.secret_key.encode()).decrypt(state.token.encode()).decode() == token
        for snap in await session.scalars(select(RawSnapshot)):
            assert token not in str(snap.payload) + snap.source_url
            assert "test-secret" not in str(snap.payload)
        assert await session.scalar(select(func.count()).select_from(VideoSource)) == 4
        assert await session.scalar(select(func.count()).select_from(Translation)) == 2
    result = await client.get("/api/v2/anime/1/episodes/1/streams?source=kodik")
    assert len(result.json()["items"]) == 2
    assert token not in (await client.get("/api/v2/sources")).text
    with pytest.raises(TokenRejected):
        await invoke(
            "kodik", "validate_token", lambda r: httpx.Response(200, json={"error": "invalid token"}), settings
        )
    async with app.state.session_factory() as session:
        assert not (await session.get(SourceState, "kodik")).token_checked_at
    assert REGISTRY.get_sample_value("kodik_token_valid") == 0


async def test_hls_expiry_and_refresh(app, client, invoke):
    data = json.loads(fixture("al_release.json"))
    until = int(utcnow().timestamp()) + 90
    data["episodes"][0]["hls_720"] = "https://cdn.example.invalid/playlist.m3u8?expires=" + str(until)

    def respond(req):
        assert req.url.path.endswith("/anime/releases/10329")
        return httpx.Response(200, json=data)

    await invoke("aniliberty", "sync_anime", respond, external_id="10329")
    await invoke("links", "resolve_stream", respond, anime_id=1, number=1)
    url = "/api/v2/anime/1/episodes/1/streams?quality=720"
    response = await client.get(url)
    assert response.status_code == 200 and len(response.json()["items"]) == 1
    async with app.state.session_factory.begin() as session:
        video = await session.scalar(select(VideoSource))
        assert video.expires_at.timestamp() == until
        video.expires_at = None
    pending = await client.get(url)
    assert pending.status_code == 202 and pending.headers["retry-after"] == "2"
    assert (await client.get(pending.headers["location"])).status_code == 200
    async with app.state.session_factory.begin() as session:
        await session.execute(update(VideoSource).values(expires_at=utcnow() - timedelta(seconds=1)))
    assert (await client.get(url)).status_code == 202


async def test_distributed_rate_limit_and_failure(make_client, test_redis_url):
    if not test_redis_url:
        pytest.skip("Redis required")
    options = dict(redis_ratelimit_url=test_redis_url, rate_limit_rps=0.01, rate_limit_burst=2)
    app, first = await make_client(**options)
    _, second = await make_client(**options)
    route = "/api/v2/catalog/filters"
    assert (await first.get(route)).headers["X-RateLimit-Remaining"] == "1"
    assert (await second.get(route)).headers["X-RateLimit-Remaining"] == "0"
    denied = await first.get(route)
    assert denied.status_code == 429 and int(denied.headers["Retry-After"]) > 0
    assert (await first.get("/healthz")).status_code == 200
    _, offline = await make_client(redis_ratelimit_url="redis://127.0.0.1:1/1")
    assert (await offline.get(route)).status_code == 200


async def test_all_active_sources_have_handlers(invoke):
    assert "jutsu" not in SOURCE_JOB_KINDS
    for source, kinds in SOURCE_JOB_KINDS.items():
        assert set(handlers_for(source)) == kinds


@pytest.mark.parametrize("status", [429, 503, None])
async def test_failure_preserves_mirror(app, client, invoke, status):
    def fail(request):
        if status is None:
            raise httpx.ReadTimeout("offline", request=request)
        return httpx.Response(status)

    settings = app.state.settings.model_copy(update={"upstream_max_attempts": 1})
    await invoke(
        "aniliberty",
        "sync_anime",
        lambda r: httpx.Response(200, content=fixture("al_release.json")),
        external_id="10329",
    )
    with pytest.raises(UpstreamError) as error:
        await invoke("aniliberty", "sync_anime", fail, settings, external_id="10329")
    assert error.value.retryable
    async with app.state.session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(RawSnapshot)) == 1
    assert (await client.get("/api/v2/anime/1")).status_code == 200
    pending = await client.get("/api/v2/anime/1/episodes/99/streams")
    assert pending.status_code == 202
    assert (await client.get(pending.headers["location"])).status_code == 200


async def test_search_sheds_background_work(make_client):
    app, client = await make_client(scheduler_max_queue_depth=1)
    assert (await client.get("/api/v2/search?q=abc")).json()["meta"]["job_id"]
    second = await client.get("/api/v2/search?q=def")
    assert second.status_code == 200 and not second.json()["meta"]["job_id"]


async def test_linked_players_and_partial_failure(app, client, invoke):
    slug = "example-3261"

    def respond(req):
        if "releases" in req.url.path:
            return httpx.Response(404)
        if req.url.path.startswith("/anime/"):
            page = b'<script type="application/ld+json">{"@type":"TVSeries","name":"Example","alternateName":"Example Season 2","datePublished":"2025-01-01"}</script>'
            return httpx.Response(200, content=page)
        data = json.loads(fixture("agp.json" if req.url.path == "/player/3261" else "agv.json"))
        data["data"]["content"] = data["data"]["content"].replace("kodik", "aniboom", 1)
        return httpx.Response(200, json=data)

    await invoke("animego", "sync_anime", respond, external_id=slug)
    async with app.state.session_factory.begin() as session:
        ag = await session.get(Anime, 1)
        session.add(Anime(id=2, title_en="Example 2", year=ag.year))
        await session.flush()
        session.add(AnimeExternalId(anime_id=2, source="aniliberty", external_id="123"))
        ep = Episode(anime_id=2, season=2, number=2)
        session.add(ep)
        await session.flush()
        session.add(
            VideoSource(
                anime_id=2,
                episode_id=ep.id,
                source="kodik",
                kind="embed",
                state="ready",
                stream_key="test",
                url="https://example.invalid/video",
            )
        )
    await invoke("links", "resolve_stream", respond, anime_id=2, season=2, number=2)
    url = "/api/v2/anime/2/episodes/2/streams?season=2"
    for path in (url, "/api/v2/anime/1/episodes/2/streams"):
        response = await client.get(path)
        assert response.status_code == 200
        items = response.json()["items"]
        assert {item["source"] for item in items} == {"kodik", "animego"}
        assert {item["provider"] for item in items} == {"kodik", "aniboom"}
    translation = next(item["translation"]["id"] for item in items if item["source"] == "animego")
    players = await client.get("/api/v2/anime/2/episodes/2/players?season=2")
    assert players.status_code == 200
    aniboom = next(item["translation"] for item in items if item["provider"] == "aniboom")
    kodik = next(item["translation"] for item in items if item["provider"] == "kodik" and item["translation"])
    assert [
        {"provider": p["provider"], "translations": [{k: t[k] for k in ("id", "name")} for t in p["translations"]]}
        for p in players.json()["items"]
    ] == [
        {"provider": "aniboom", "translations": [{"id": aniboom["id"], "name": aniboom["name"]}]},
        {"provider": "kodik", "translations": [{"id": kodik["id"], "name": "AniDUB"}]},
    ]
    filtered = await client.get(url + "&provider=AniBoom")
    assert filtered.status_code == 200
    assert filtered.json()["items"] == [item for item in items if item["provider"] == "aniboom"]
    selected = await client.get(url + f"&source=animego&provider=kodik&translation_id={kodik['id']}")
    assert selected.status_code == 200
    assert [(item["provider"], item["translation"]["id"]) for item in selected.json()["items"]] == [
        ("kodik", kodik["id"])
    ]
    mismatch = await client.get(url + f"&provider=kodik&translation_id={aniboom['id']}")
    assert mismatch.status_code == 202
    await invoke("links", "resolve_stream", respond, anime_id=2, number=2, season=2, translation_id=translation)
    assert len((await client.get(url + f"&translation_id={translation}")).json()["items"]) == 1
    async with app.state.session_factory.begin() as session:
        session.add(Anime(id=3, title_en="Example 2", year=ag.year))
    assert [item["source"] for item in (await client.get(url)).json()["items"]] == ["kodik"]
    players = await client.get("/api/v2/anime/2/episodes/2/players?season=2")
    assert players.json()["items"] == [{"provider": "kodik", "translations": []}]


async def test_selected_kodik_partner_stream(app, client, seeded, invoke):
    settings = app.state.settings.model_copy(
        update={"playback_resolver_url": "https://partner.invalid/resolve", "playback_resolver_token": "private"}
    )
    anime_id = seeded["anime1"]
    tid = seeded["translation1"]
    request = {"anime_id": anime_id, "episode_number": 3, "translation_id": tid, "provider": "Kodik", "quality": 720}
    pending = await client.post("/api/v2/streams/resolve", json=request)
    assert pending.status_code == 202 and pending.headers["Retry-After"]
    job = (await client.get(pending.headers["Location"])).json()["item"]
    assert job["payload"]["provider"] == "kodik"

    def respond(req):
        assert req.url.host == "partner.invalid" and req.headers["authorization"] == "Bearer private"
        (item,) = json.loads(req.content)["items"]
        assert item["number"] == 3 and item["translation_id"] == tid and item["quality"] == 720
        assert item["external_translation_id"] == "tr-1"
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": item["id"],
                        "streams": [
                            {"quality": 720, "kind": "hls", "url": "https://cdn.invalid/3.m3u8"},
                            {"quality": 480, "kind": "mp4", "url": "https://cdn.invalid/3.mp4"},
                        ],
                    }
                ]
            },
        )

    await invoke("links", "resolve_stream", respond, settings, **job["payload"])
    base = f"/api/v2/anime/{anime_id}/episodes/3"
    response = await client.get(f"{base}/streams?provider=kodik&translation_id={tid}")
    assert "private" not in response.text
    items = response.json()["items"]
    assert sorted(x["kind"] for x in items) == ["embed", "hls"]
    assert next(x for x in items if x["kind"] == "hls")["expires_at"]
    assert (await client.get(base + "/players")).json()["items"][0]["translations"][0]["qualities"] == [720]

    def revoke(req):
        (item,) = json.loads(req.content)["items"]
        return httpx.Response(200, json={"items": [{"id": item["id"], "streams": []}]})

    await invoke("links", "resolve_stream", revoke, settings, **job["payload"])
    fallback = (await client.get(f"{base}/streams?provider=kodik&translation_id={tid}")).json()
    assert fallback["embed_only"] is True
    assert [item["kind"] for item in fallback["items"]] == ["embed"]
