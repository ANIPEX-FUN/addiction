from __future__ import annotations

import time
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.metrics import REGISTRY
from app.domain.models import AnimeExternalId, Job


async def _jobs(session_factory) -> list[Job]:
    async with session_factory() as session:
        return list((await session.scalars(select(Job).order_by(Job.id))).all())


async def _job_count(session_factory) -> int:
    async with session_factory() as session:
        return int((await session.scalar(select(func.count()).select_from(Job))) or 0)


def _metric(name: str, labels: dict[str, str] | None = None) -> float:
    value = REGISTRY.get_sample_value(name, labels or {})
    return float(value) if value is not None else 0.0


async def test_health_ready_and_metrics_guardrail(app, client):
    health = await client.get("/healthz")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    ready = await client.get("/readyz")
    assert ready.status_code == 200
    body = ready.json()
    assert body["checks"]["database"] == "ok"
    expected_redis = "ok" if app.state.cache.enabled else "disabled"
    assert body["checks"]["redis"] == expected_redis

    metrics = await client.get("/metrics")
    assert metrics.status_code == 200
    assert "upstream_calls_from_api_total" in metrics.text
    assert "http_requests_total" in metrics.text
    assert "queue_depth" in metrics.text
    assert REGISTRY.get_sample_value("upstream_calls_from_api_total") == 0.0


async def test_anime_fresh_card_etag_and_lookup(app, client, seeded):
    anime1 = seeded["anime1"]
    first = await client.get(f"/api/v2/anime/{anime1}", headers={"X-Request-Id": "it-card-1"})
    assert first.status_code == 200
    assert first.headers["X-Request-Id"] == "it-card-1"
    assert first.headers["X-Data-Freshness"] == "fresh"
    assert "X-Data-Age" in first.headers
    assert first.headers["Cache-Control"].startswith("public, max-age=")
    etag = first.headers["ETag"]
    assert etag.startswith('"') and etag.endswith('"')

    body = first.json()
    meta = body["meta"]
    assert meta["freshness"] == "fresh"
    assert meta["stale"] is False
    assert meta["sources"] == ["shikimori"]
    assert meta["job_id"] is None
    item = body["item"]
    assert item["id"] == anime1
    assert item["slug"] == "frieren"
    assert item["title_ru"] == "Провожающая в последний путь Фрирен"
    assert item["kind"] == "tv"
    assert item["status"] == "finished"
    assert item["year"] == 2023
    assert item["score"] == 9.1
    assert item["genres"] == ["Приключения", "Драма", "Фэнтези"]
    assert item["studios"] == ["Madhouse"]
    assert item["episode_duration"] == 24
    assert item["description"]
    assert {t for t in item["titles"]} == {
        "Провожающая в последний путь Фрирен",
        "Sousou no Frieren",
    }
    ext = {(e["source"], e["external_id"], e["id_type"]) for e in item["external_ids"]}
    assert ("shikimori", "52991", "shikimori") in ext
    assert ("aniliberty", "1234", "source") in ext
    assert await _job_count(app.state.session_factory) == 0

    # Повторный запрос с ETag → 304.
    not_modified = await client.get(f"/api/v2/anime/{anime1}", headers={"If-None-Match": etag})
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    assert not_modified.headers["ETag"] == etag

    # При включённом Redis второй GET обслуживается из горячего кэша.
    if app.state.cache.enabled:
        hits_before = _metric("cache_reads_total", {"layer": "redis", "result": "hit"})
        cached = await client.get(f"/api/v2/anime/{anime1}")
        assert cached.status_code == 200
        assert cached.headers["X-Data-Freshness"] == "fresh"
        hits_after = _metric("cache_reads_total", {"layer": "redis", "result": "hit"})
        assert hits_after == hits_before + 1

    by_slug = await client.get("/api/v2/anime/frieren")
    assert by_slug.status_code == 200
    assert by_slug.json()["item"]["id"] == anime1

    by_ext = await client.get("/api/v2/anime/by-external/shikimori/52991")
    assert by_ext.status_code == 200
    assert by_ext.json()["item"]["id"] == anime1

    by_ext_upper = await client.get("/api/v2/anime/by-external/ANILIBERTY/1234")
    assert by_ext_upper.status_code == 200
    assert by_ext_upper.json()["item"]["id"] == anime1


async def test_anime_stale_expired_missing_and_dedupe(app, client, seeded):
    anime2 = seeded["anime2"]
    anime3 = seeded["anime3"]

    stale = await client.get(f"/api/v2/anime/{anime2}")
    assert stale.status_code == 200
    assert stale.headers["X-Data-Freshness"] == "stale"
    assert stale.headers["Cache-Control"] == "no-cache"
    stale_body = stale.json()
    assert stale_body["meta"]["freshness"] == "stale"
    assert stale_body["meta"]["stale"] is True
    assert stale_body["meta"]["refresh_queued"] is True
    job_id = stale_body["meta"]["job_id"]
    assert isinstance(job_id, int)
    assert stale.headers["X-Job-Id"] == str(job_id)

    job_resp = await client.get(f"/api/v2/jobs/{job_id}")
    assert job_resp.status_code == 200
    job = job_resp.json()["item"]
    assert job["id"] == job_id
    assert job["state"] == "queued"
    assert job["kind"] == "sync_anime"
    assert job["source"] == "shikimori"
    assert job["payload"]["anime_id"] == anime2
    assert job["payload"]["external_id"] == "60000"

    # Повторный stale-запрос переиспользует активную задачу.
    again = await client.get(f"/api/v2/anime/{anime2}")
    assert again.status_code == 200
    assert again.json()["meta"]["job_id"] == job_id
    assert len([j for j in await _jobs(app.state.session_factory) if j.kind == "sync_anime"]) == 1

    expired = await client.get(f"/api/v2/anime/{anime3}")
    assert expired.status_code == 202
    expired_body = expired.json()
    assert expired_body["status"] == "pending"
    expired_job_id = expired_body["meta"]["job_id"]
    assert expired.headers["Location"] == f"/api/v2/jobs/{expired_job_id}"
    assert expired.headers["Retry-After"] == "2"
    assert expired.headers["X-Data-Freshness"] == "missing"
    assert expired.headers["X-Job-Id"] == str(expired_job_id)
    assert expired.headers["Cache-Control"] == "no-store"
    assert "ETag" not in expired.headers

    expired_repeat = await client.get(f"/api/v2/anime/{anime3}")
    assert expired_repeat.status_code == 202
    assert expired_repeat.json()["meta"]["job_id"] == expired_job_id
    queued_for_anime3 = [
        j
        for j in await _jobs(app.state.session_factory)
        if j.kind == "sync_anime" and j.payload.get("anime_id") == anime3
    ]
    assert len(queued_for_anime3) == 1
    assert queued_for_anime3[0].source == "shikimori"
    assert queued_for_anime3[0].payload["external_id"] == "60001"

    missing = await client.get("/api/v2/anime/999999")
    assert missing.status_code == 202
    missing_job_id = missing.json()["meta"]["job_id"]
    missing_job = await client.get(f"/api/v2/jobs/{missing_job_id}")
    assert missing_job.json()["item"]["payload"] == {"anime_ref": "999999"}

    ext_missing = await client.get("/api/v2/anime/by-external/shikimori/not-mirrored")
    assert ext_missing.status_code == 202
    ext_job_id = ext_missing.json()["meta"]["job_id"]
    ext_job = await client.get(f"/api/v2/jobs/{ext_job_id}")
    assert ext_job.json()["item"]["payload"] == {
        "source": "shikimori",
        "external_id": "not-mirrored",
    }

    # links не умеет sync_anime — 404; неизвестный источник — тоже 404.
    links = await client.get("/api/v2/anime/by-external/links/abc")
    assert links.status_code == 404
    assert links.json()["error"]["code"] == "not_found"
    unknown = await client.get("/api/v2/anime/by-external/unknownsrc/abc")
    assert unknown.status_code == 404

    # Несуществующий job → 404.
    no_job = await client.get("/api/v2/jobs/999999")
    assert no_job.status_code == 404


async def test_expired_card_without_external_id_stays_local(app, client, seeded):
    anime_id = seeded["anime3"]
    async with app.state.session_factory.begin() as session:
        await session.execute(delete(AnimeExternalId).where(AnimeExternalId.anime_id == anime_id))

    response = await client.get(f"/api/v2/anime/{anime_id}")
    assert response.status_code == 200
    assert response.json()["item"]["id"] == anime_id
    assert not response.json()["meta"]["refresh_queued"]
    assert await _job_count(app.state.session_factory) == 0


async def test_pending_job_is_committed_before_202_response_starts(app, test_db_url, seeded):
    """Job из 202 должен быть виден в БД до отправки заголовков ответа.

    get_session коммитит сессию уже после ответа, поэтому проверяем момент
    http.response.start через отдельное подключение к PostgreSQL.
    """
    path = f"/api/v2/anime/{seeded['anime3']}"
    probe_engine = create_async_engine(test_db_url, poolclass=NullPool)
    observed: dict[str, Any] = {"message_types": [], "job_rows_at_response_start": None}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "query_string": b"",
        "headers": [(b"host", b"testserver")],
        "server": ("testserver", 80),
        "client": ("127.0.0.1", 12345),
        "root_path": "",
    }

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        observed["message_types"].append(message["type"])
        if message["type"] == "http.response.start":
            assert message["status"] == 202
            async with probe_engine.connect() as conn:
                observed["job_rows_at_response_start"] = int(
                    (await conn.scalar(select(func.count()).select_from(Job))) or 0
                )

    try:
        await app(scope, receive, send)
    finally:
        await probe_engine.dispose()

    assert observed["message_types"][0] == "http.response.start"
    assert observed["job_rows_at_response_start"] == 1


async def test_stream_format(app, client, seeded):
    base = f"/api/v2/anime/{seeded['anime1']}/episodes"
    url = f"{base}/1/streams"
    params = {"provider": "Kodik", "translation_id": seeded["translation1"], "quality": 1080}
    for mode, expected in (("auto", "hls"), ("hls", "hls"), ("embed", "embed")):
        response = await client.get(url, params={**params, "format": mode})
        assert response.status_code == 200
        assert [item["kind"] for item in response.json()["items"]] == [expected]
        assert response.json()["embed_only"] is (expected == "embed")
    assert (await client.get(url, params={"format": "unknown"})).status_code == 422
    missing = await client.get(url, params={**params, "format": "dash"})
    assert missing.status_code == 202
    assert missing.headers["Location"]
    async with app.state.session_factory.begin() as session:
        job = await session.get(Job, missing.json()["meta"]["job_id"])
        job.state = "done"
    unavailable = await client.get(url, params={**params, "format": "dash"})
    assert unavailable.status_code == 404
    assert unavailable.json()["error"]["code"] == "format_unavailable"
    fallback = await client.get(f"{base}/3/streams", params={"format": "auto"})
    assert fallback.json()["embed_only"] is True


async def test_episode_players(client, seeded):
    base = f"/api/v2/anime/{seeded['anime1']}/episodes"
    response = await client.get(f"{base}/1/players")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    player, = response.json()["items"]
    assert player["provider"] == "kodik"
    track, = player["translations"]
    assert track["id"] == seeded["translation1"] and track["name"] == "AniLiberty (AniLibria)"
    assert track["modes"] == ["embed", "hls"] and track["qualities"] == [1080]
    assert track["embed_only"] is False
    assert track["source"] == "kodik"
    pending = await client.get(f"{base}/2/players")
    assert pending.status_code == 202
    streams = await client.get(f"{base}/2/streams")
    assert pending.headers["Location"] == streams.headers["Location"]


async def test_episodes_translations_streams_and_resolve(app, client, seeded):
    anime1 = seeded["anime1"]
    anime2 = seeded["anime2"]
    anime3 = seeded["anime3"]
    ep2 = seeded["ep2"]
    ep3 = seeded["ep3"]

    episodes = await client.get(f"/api/v2/anime/{anime1}/episodes")
    assert episodes.status_code == 200
    assert episodes.headers["X-Data-Freshness"] == "fresh"
    items = episodes.json()["items"]
    assert [item["number"] for item in items] == [1, 2, 3]
    assert items[0]["air_date"] == "2023-09-29"
    assert items[0]["is_released"] is True

    season2 = await client.get(f"/api/v2/anime/{anime1}/episodes", params={"season": 2})
    assert season2.status_code == 200
    assert season2.json()["items"] == []

    missing_episodes_freshness = await client.get(f"/api/v2/anime/{anime2}/episodes")
    assert missing_episodes_freshness.status_code == 202
    job_id = missing_episodes_freshness.json()["meta"]["job_id"]
    job_resp = await client.get(f"/api/v2/jobs/{job_id}")
    assert job_resp.json()["item"]["kind"] == "sync_anime"
    assert job_resp.json()["item"]["payload"]["external_id"] == "60000"

    translations = await client.get(f"/api/v2/anime/{anime1}/translations")
    assert translations.status_code == 200
    assert translations.headers["X-Data-Freshness"] == "fresh"
    tr_items = translations.json()["items"]
    assert len(tr_items) == 1
    assert tr_items[0]["name"] == "AniLiberty (AniLibria)"
    assert tr_items[0]["player"] == "kodik"
    assert tr_items[0]["series_from"] == 1

    no_freshness_translations = await client.get(f"/api/v2/anime/{anime3}/translations")
    assert no_freshness_translations.status_code == 202
    job_id = no_freshness_translations.json()["meta"]["job_id"]
    job_resp = await client.get(f"/api/v2/jobs/{job_id}")
    assert job_resp.json()["item"]["payload"]["anime_id"] == anime3

    # Эпизод 1: embed + валидный hls; протухший hls и failed mp4 скрыты.
    streams = await client.get(f"/api/v2/anime/{anime1}/episodes/1/streams", params={"season": 1})
    assert streams.status_code == 200
    stream_body = streams.json()
    assert stream_body["meta"]["freshness"] == "local"
    assert stream_body["meta"]["refresh_queued"]
    kinds = [(s["kind"], s["quality"]) for s in stream_body["items"]]
    assert kinds == [("embed", None), ("hls", 1080)]
    hls = stream_body["items"][1]
    assert hls["url"].startswith("https://cdn.example.invalid/master.m3u8")
    assert hls["headers"] == {"Referer": "https://kodik.example.invalid/"}
    assert hls["translation"]["name"] == "AniLiberty (AniLibria)"
    assert hls["expires_at"] is not None
    by_provider = await client.get(f"/api/v2/anime/{anime1}/episodes/1/streams?provider=kodik")
    assert by_provider.json()["items"] == stream_body["items"]

    # эпизод 2 без потоков → 202 + задача resolve_stream.
    pending_streams = await client.get(f"/api/v2/anime/{anime1}/episodes/2/streams")
    assert pending_streams.status_code == 202
    pending_job_id = pending_streams.json()["meta"]["job_id"]
    assert pending_streams.headers["Location"] == f"/api/v2/jobs/{pending_job_id}"
    pending_job = await client.get(f"/api/v2/jobs/{pending_job_id}")
    pj = pending_job.json()["item"]
    assert pj["kind"] == "resolve_stream"
    assert pj["source"] == "links"
    assert pj["payload"] == {
        "anime_id": anime1,
        "season": 1,
        "number": 2,
        "episode_id": ep2,
    }

    # эпизод 3: только embed → 200, но в фоне ставится resolve_stream.
    embed_only = await client.get(f"/api/v2/anime/{anime1}/episodes/3/streams")
    assert embed_only.status_code == 200
    embed_body = embed_only.json()
    assert len(embed_body["items"]) == 1
    resolve_job_id = embed_body["meta"]["job_id"]
    assert resolve_job_id is not None
    assert embed_body["meta"]["refresh_queued"] is True
    resolve_job = await client.get(f"/api/v2/jobs/{resolve_job_id}")
    rj = resolve_job.json()["item"]
    assert rj["kind"] == "resolve_stream"
    assert rj["payload"]["episode_id"] == ep3

    # эпизод 99 отсутствует → 202, payload без episode_id.
    no_episode = await client.get(f"/api/v2/anime/{anime1}/episodes/99/streams")
    assert no_episode.status_code == 202
    no_episode_job_id = no_episode.json()["meta"]["job_id"]
    no_episode_job = await client.get(f"/api/v2/jobs/{no_episode_job_id}")
    assert no_episode_job.json()["item"]["payload"] == {
        "anime_id": anime1,
        "season": 1,
        "number": 99,
    }

    # Неизвестное аниме → 202 sync_anime.
    no_anime = await client.get("/api/v2/anime/999999/episodes/1/streams")
    assert no_anime.status_code == 202
    no_anime_job_id = no_anime.json()["meta"]["job_id"]
    no_anime_job = await client.get(f"/api/v2/jobs/{no_anime_job_id}")
    assert no_anime_job.json()["item"]["kind"] == "sync_anime"
    assert no_anime_job.json()["item"]["payload"] == {"anime_id": 999999}

    # POST /streams/resolve: 202, Location, дедупликация.
    resolve = await client.post(
        "/api/v2/streams/resolve",
        json={"anime_id": anime1, "episode_number": 2, "season": 1},
    )
    assert resolve.status_code == 202
    resolve_body = resolve.json()
    assert resolve_body["status"] == "pending"
    assert resolve_body["meta"]["freshness"] == "local"
    job_id = resolve_body["job_id"]
    assert resolve.headers["Location"] == f"/api/v2/jobs/{job_id}"
    assert resolve.headers["Retry-After"] == "2"
    assert resolve.headers["X-Data-Freshness"] == "local"
    assert resolve.headers["Cache-Control"] == "no-store"

    resolve_again = await client.post(
        "/api/v2/streams/resolve",
        json={"anime_id": anime1, "episode_number": 2, "season": 1},
    )
    assert resolve_again.status_code == 202
    assert resolve_again.json()["job_id"] == job_id

    resolve_unknown = await client.post(
        "/api/v2/streams/resolve", json={"anime_id": 999999, "episode_number": 1}
    )
    assert resolve_unknown.status_code == 404
    assert resolve_unknown.json()["error"]["code"] == "not_found"

    resolve_invalid = await client.post(
        "/api/v2/streams/resolve", json={"anime_id": anime1, "episode_number": -1}
    )
    assert resolve_invalid.status_code == 422
    assert resolve_invalid.json()["error"]["code"] == "validation_error"


async def test_schedule_updates_season_catalog_and_sources(app, client, seeded):
    now = seeded["now"]
    anime1 = seeded["anime1"]
    anime2 = seeded["anime2"]
    anime3 = seeded["anime3"]
    anime4 = seeded["anime4"]
    season_year = seeded["season_year"]
    season_name = seeded["season_name"]

    schedule = await client.get("/api/v2/schedule")
    assert schedule.status_code == 200
    assert schedule.headers["X-Data-Freshness"] == "fresh"
    schedule_body = schedule.json()
    assert len(schedule_body["items"]) == 1
    entry = schedule_body["items"][0]
    assert entry["anime_id"] == anime1
    assert entry["episode_number"] == 12
    assert entry["anime_slug"] == "frieren"
    assert entry["anime_title"] == "Провожающая в последний путь Фрирен"

    custom_schedule = await client.get(
        "/api/v2/schedule",
        params={
            "from": (now - timedelta(hours=1)).isoformat(),
            "to": (now + timedelta(hours=2)).isoformat(),
            "source": "shikimori",
            "limit": 10,
        },
    )
    assert custom_schedule.status_code == 200
    assert len(custom_schedule.json()["items"]) == 1

    empty_schedule = await client.get(
        "/api/v2/schedule",
        params={
            "from": (now + timedelta(days=3)).isoformat(),
            "to": (now + timedelta(days=4)).isoformat(),
        },
    )
    assert empty_schedule.status_code == 200
    assert empty_schedule.json()["items"] == []

    bad_range = await client.get(
        "/api/v2/schedule",
        params={"from": (now + timedelta(days=2)).isoformat(), "to": now.isoformat()},
    )
    assert bad_range.status_code == 400
    assert bad_range.json()["error"]["code"] == "bad_arguments"

    too_long = await client.get(
        "/api/v2/schedule",
        params={"from": now.isoformat(), "to": (now + timedelta(days=32)).isoformat()},
    )
    assert too_long.status_code == 400

    updates = await client.get("/api/v2/updates")
    assert updates.status_code == 200
    assert updates.headers["X-Data-Freshness"] == "fresh"
    update_items = updates.json()["items"]
    assert len(update_items) == 1
    assert update_items[0]["title"] == "Вышла серия 12"
    assert update_items[0]["anime_id"] == anime1

    season = await client.get("/api/v2/season/current")
    assert season.status_code == 200
    assert season.headers["X-Data-Freshness"] == "fresh"
    season_body = season.json()
    assert season_body["year"] == season_year
    assert season_body["season"] == season_name
    assert [item["id"] for item in season_body["items"]] == [anime4, anime2]

    catalog = await client.get("/api/v2/catalog")
    assert catalog.status_code == 200
    assert catalog.headers["X-Data-Freshness"] == "local"
    cat_body = catalog.json()
    assert cat_body["items"][0]["short_description"] == "Эльфийка-магичка вспоминает путешествие."
    assert cat_body["items"][1]["short_description"] is None
    assert cat_body["total"] == 4
    assert cat_body["page"] == 1
    assert cat_body["limit"] == 20
    # In December the current winter season is labeled with next year.
    expected = [anime1, anime3, anime4, anime2] if season_year > seeded["now"].year else [anime1, anime4, anime2, anime3]
    assert [item["id"] for item in cat_body["items"]] == expected

    filtered = await client.get("/api/v2/catalog", params={"types": "movie"})
    assert filtered.json()["total"] == 1
    assert filtered.json()["items"][0]["id"] == anime2

    by_genre = await client.get("/api/v2/catalog", params={"genres": "drama"})
    assert by_genre.json()["total"] == 2
    assert {item["id"] for item in by_genre.json()["items"]} == {anime1, anime4}

    by_two_genres = await client.get("/api/v2/catalog", params={"genres": "drama, fantasy"})
    assert by_two_genres.json()["total"] == 1
    assert by_two_genres.json()["items"][0]["id"] == anime1

    by_year = await client.get(
        "/api/v2/catalog", params={"year_from": 2020, "year_to": 2020, "sort": "year"}
    )
    assert by_year.json()["total"] == 1
    assert by_year.json()["items"][0]["id"] == anime3

    paged = await client.get("/api/v2/catalog", params={"limit": 2, "page": 2, "sort": "score"})
    assert paged.status_code == 200
    paged_body = paged.json()
    assert paged_body["total"] == 4
    assert [item["id"] for item in paged_body["items"]] == expected[2:]

    bad_years = await client.get("/api/v2/catalog", params={"year_from": 2025, "year_to": 2020})
    assert bad_years.status_code == 400
    assert bad_years.json()["error"]["code"] == "bad_arguments"

    bad_sort = await client.get("/api/v2/catalog", params={"sort": "unknown"})
    assert bad_sort.status_code == 422

    filters = await client.get("/api/v2/catalog/filters")
    assert filters.status_code == 200
    filters_body = filters.json()
    assert filters_body["genres"] == ["Драма", "Комедия", "Приключения", "Фэнтези", "Экшен"]
    assert filters_body["studios"] == ["Madhouse", "Old Studio", "Season Studio", "Studio X"]
    assert filters_body["kinds"] == ["movie", "tv"]
    assert filters_body["statuses"] == ["finished", "ongoing", "released"]
    assert filters_body["seasons"] == ["autumn", "winter"]
    assert filters_body["year_min"] == 2020
    assert filters_body["year_max"] == max(season_year, 2023)

    random_resp = await client.get("/api/v2/catalog/random", params={"limit": 2})
    assert random_resp.status_code == 200
    assert len(random_resp.json()["items"]) == 2

    sources = await client.get("/api/v2/sources")
    assert sources.status_code == 200
    sources_body = sources.json()
    assert [item["source"] for item in sources_body["items"]] == [
        "aniliberty",
        "animego",
        "kodik",
        "links",
        "shikimori",
    ]
    redis_ping = await app.state.cache.ping()
    assert sources_body["redis_available"] is redis_ping
    kodik = next(item for item in sources_body["items"] if item["source"] == "kodik")
    assert kodik["enabled"] is True
    assert kodik["rate_limit_rps"] == 3.0
    assert kodik["queued"] == 0
    assert kodik["running"] == 0


async def test_remote_search_filters_escaping_and_pending(app, client, seeded):
    anime1 = seeded["anime1"]
    anime2 = seeded["anime2"]
    anime4 = seeded["anime4"]
    season_year = seeded["season_year"]

    found = await client.get("/api/v2/search", params={"q": "Фрирен"})
    assert found.status_code == 200
    assert found.headers["X-Data-Freshness"] == "local"
    found_body = found.json()
    assert found_body["items"][0]["short_description"] == "Эльфийка-магичка вспоминает путешествие."
    assert found_body["total"] == 1
    assert found_body["items"][0]["id"] == anime1
    assert found_body["meta"]["job_id"] is None

    by_synonym = await client.get("/api/v2/search", params={"q": "Sousou"})
    assert by_synonym.status_code == 200
    assert by_synonym.json()["total"] == 1
    assert by_synonym.json()["items"][0]["id"] == anime1

    by_title_table = await client.get("/api/v2/search", params={"q": "Сезонное аниме"})
    assert by_title_table.json()["items"][0]["id"] == anime4

    ongoing = await client.get(
        "/api/v2/search", params={"q": "аниме", "status": "ongoing", "kind": "tv"}
    )
    assert ongoing.status_code == 200
    assert [item["id"] for item in ongoing.json()["items"]] == [anime4]

    movies = await client.get(
        "/api/v2/search", params={"q": "аниме", "kind": "movie", "year": season_year}
    )
    assert movies.status_code == 200
    assert [item["id"] for item in movies.json()["items"]] == [anime2]

    with_source = await client.get("/api/v2/search", params={"q": "Фрирен", "source": "shikimori"})
    assert with_source.json()["total"] == 1
    wrong_source = await client.get("/api/v2/search", params={"q": "Фрирен", "source": "jutsu"})
    assert wrong_source.status_code == 200
    assert wrong_source.json()["total"] == 0
    assert wrong_source.json()["meta"]["job_id"] is None

    # Спецсимволы LIKE экранируются и не матчат все подряд.
    percent = await client.get("/api/v2/search", params={"q": "%"})
    assert percent.status_code == 200
    assert percent.json()["total"] == 0
    percent_job_id = percent.json()["meta"]["job_id"]
    assert percent_job_id is not None
    percent_job = await client.get(f"/api/v2/jobs/{percent_job_id}")
    pj = percent_job.json()["item"]
    assert pj["kind"] == "remote_search"
    assert pj["source"] == "shikimori"
    assert pj["payload"]["query"] == "%"
    assert pj["payload"]["filters"] == {
        "kind": None,
        "status": None,
        "year": None,
        "source": None,
    }

    # Пустой результат ставит remote_search с выбранным источником и дедуплицируется.
    missing = await client.get(
        "/api/v2/search", params={"q": "Нет такого тайтла", "source": "aniliberty"}
    )
    assert missing.status_code == 200
    missing_body = missing.json()
    assert missing_body["total"] == 0
    assert missing_body["items"] == []
    assert missing_body["meta"]["refresh_queued"] is True
    job_id = missing_body["meta"]["job_id"]
    assert isinstance(job_id, int)
    repeat = await client.get(
        "/api/v2/search", params={"q": "Нет такого тайтла", "source": "aniliberty"}
    )
    assert repeat.json()["meta"]["job_id"] == job_id
    job_resp = await client.get(f"/api/v2/jobs/{job_id}")
    assert job_resp.json()["item"]["source"] == "aniliberty"
    assert job_resp.json()["item"]["payload"]["query"] == "Нет такого тайтла"
    assert job_resp.json()["item"]["payload"]["filters"]["source"] == "aniliberty"

    jobs = await _jobs(app.state.session_factory)
    remote_jobs = [j for j in jobs if j.kind == "remote_search"]
    assert len(remote_jobs) == len({j.job_key for j in remote_jobs})
    # Два уникальных запроса: '%', 'Нет такого тайтла'.
    assert len(remote_jobs) == 2


async def test_admin_refresh_and_api_keys(make_client, seeded):
    app, client = await make_client(api_key="api-secret", admin_api_key="admin-secret")
    anime1 = seeded["anime1"]

    no_key = await client.get("/api/v2/search", params={"q": "Фрирен"})
    assert no_key.status_code == 401
    assert no_key.json()["error"]["code"] == "unauthorized"
    assert no_key.headers["WWW-Authenticate"] == "ApiKey"

    wrong_key = await client.get(
        "/api/v2/search", params={"q": "Фрирен"}, headers={"X-API-Key": "wrong"}
    )
    assert wrong_key.status_code == 401

    ok = await client.get(
        "/api/v2/search", params={"q": "Фрирен"}, headers={"X-API-Key": "api-secret"}
    )
    assert ok.status_code == 200
    assert ok.json()["total"] == 1

    body = {"kind": "sync_anime", "source": "shikimori", "payload": {"anime_id": anime1}}
    no_admin = await client.post(
        "/api/v2/admin/refresh", json=body, headers={"X-API-Key": "api-secret"}
    )
    assert no_admin.status_code == 401

    wrong_admin = await client.post(
        "/api/v2/admin/refresh",
        json=body,
        headers={"X-API-Key": "api-secret", "X-Admin-Key": "wrong"},
    )
    assert wrong_admin.status_code == 401

    queued = await client.post(
        "/api/v2/admin/refresh",
        json=body,
        headers={"X-API-Key": "api-secret", "X-Admin-Key": "admin-secret"},
    )
    assert queued.status_code == 202
    queued_body = queued.json()
    assert queued_body["status"] == "queued"
    job_id = queued_body["job"]["id"]
    assert queued_body["job"]["state"] == "queued"
    assert queued.headers["Location"] == f"/api/v2/jobs/{job_id}"
    assert queued.headers["Cache-Control"] == "no-store"

    repeat = await client.post(
        "/api/v2/admin/refresh",
        json=body,
        headers={"X-API-Key": "api-secret", "X-Admin-Key": "admin-secret"},
    )
    assert repeat.status_code == 202
    assert repeat.json()["job"]["id"] == job_id

    with_priority = await client.post(
        "/api/v2/admin/refresh",
        json={**body, "priority": 5},
        headers={"X-API-Key": "api-secret", "X-Admin-Key": "admin-secret"},
    )
    assert with_priority.status_code == 202
    assert with_priority.json()["job"]["id"] == job_id

    job_resp = await client.get(f"/api/v2/jobs/{job_id}", headers={"X-API-Key": "api-secret"})
    assert job_resp.status_code == 200
    job = job_resp.json()["item"]
    assert job["priority"] == 5
    assert job["payload"] == {"anime_id": anime1}

    bad_kind = await client.post(
        "/api/v2/admin/refresh",
        json={"kind": "resolve_stream", "source": "shikimori"},
        headers={"X-API-Key": "api-secret", "X-Admin-Key": "admin-secret"},
    )
    assert bad_kind.status_code == 400
    assert bad_kind.json()["error"]["code"] == "bad_arguments"

    bad_source = await client.post(
        "/api/v2/admin/refresh",
        json={"kind": "sync_anime", "source": "nope"},
        headers={"X-API-Key": "api-secret", "X-Admin-Key": "admin-secret"},
    )
    assert bad_source.status_code == 400

    sources = await client.get("/api/v2/sources", headers={"X-API-Key": "api-secret"})
    assert sources.status_code == 200
    shikimori = next(item for item in sources.json()["items"] if item["source"] == "shikimori")
    assert shikimori["queued"] == 1


async def test_api_stays_alive_when_redis_is_unreachable(make_client, seeded):
    app, client = await make_client(
        redis_url="redis://127.0.0.1:1/0",
        redis_socket_timeout_ms=50,
        redis_connect_timeout_ms=50,
        redis_breaker_cooldown_s=1.0,
    )
    anime1 = seeded["anime1"]
    anime2 = seeded["anime2"]

    started = time.perf_counter()
    fresh = await client.get(f"/api/v2/anime/{anime1}")
    assert fresh.status_code == 200
    assert fresh.headers["X-Data-Freshness"] == "fresh"

    stale = await client.get(f"/api/v2/anime/{anime2}")
    assert stale.status_code == 200
    assert stale.headers["X-Data-Freshness"] == "stale"
    assert stale.json()["meta"]["job_id"] is not None
    elapsed = time.perf_counter() - started
    assert elapsed < 2.0

    ready = await client.get("/readyz")
    assert ready.status_code == 200
    assert ready.json()["checks"] == {"database": "ok", "redis": "degraded"}

    sources = await client.get("/api/v2/sources")
    assert sources.status_code == 200
    assert sources.json()["redis_available"] is False
    assert REGISTRY.get_sample_value("redis_available") == 0.0
    assert _metric("cache_reads_total", {"layer": "redis", "result": "error"}) >= 1
