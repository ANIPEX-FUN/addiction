from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

from starlette.requests import Request

from app.api.responses import api_response, cache_control_for
from app.api.schemas.common import Meta
from app.core.metrics import REGISTRY


def _request(method: str = "GET", headers: dict[str, str] | None = None) -> Request:
    raw_headers = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {
        "type": "http",
        "method": method,
        "path": "/api/v2/anime/1",
        "raw_path": b"/api/v2/anime/1",
        "query_string": b"",
        "headers": raw_headers,
        "scheme": "http",
        "server": ("testserver", 80),
        "root_path": "",
        "state": {"request_id": "req-1"},
    }
    return Request(scope)


def test_api_response_headers_and_etag():
    now = datetime.now(UTC)
    meta = Meta(
        fetched_at=now - timedelta(seconds=42),
        fresh_until=now + timedelta(minutes=10),
        stale_until=now + timedelta(hours=1),
        freshness="fresh",
        sources=["shikimori"],
    )
    request = _request()
    response = api_response(request, {"ok": True}, meta=meta)
    assert response.status_code == 200
    assert response.headers["X-Request-Id"] == "req-1"
    assert response.headers["X-Data-Freshness"] == "fresh"
    age = int(response.headers["X-Data-Age"])
    assert 40 <= age <= 45
    assert response.headers["ETag"].startswith('"')
    assert response.headers["Cache-Control"].startswith("public, max-age=")
    assert json.loads(response.body) == {"ok": True}

    etag = response.headers["ETag"]
    cached = api_response(request, {"ok": True}, meta=meta, headers={})
    assert cached.headers["ETag"] == etag
    not_modified = api_response(
        _request(headers={"If-None-Match": etag}), {"ok": True}, meta=meta
    )
    assert not_modified.status_code == 304
    assert not_modified.body == b""
    assert not_modified.headers["ETag"] == etag


def test_api_response_stale_metrics_and_cache_control():
    before = REGISTRY.get_sample_value("stale_served_total", {"route": "unmatched"}) or 0.0
    meta = Meta(freshness="stale", stale=True)
    response = api_response(_request(), {"ok": 1}, meta=meta)
    after = REGISTRY.get_sample_value("stale_served_total", {"route": "unmatched"}) or 0.0
    assert response.headers["X-Data-Freshness"] == "stale"
    assert response.headers["Cache-Control"] == "no-cache"
    assert after == before + 1


def test_api_response_pending_has_no_etag():
    meta = Meta(freshness="missing", job_id=15, refresh_queued=True)
    response = api_response(
        _request(method="POST"),
        {"status": "pending", "meta": meta.model_dump(mode="json")},
        meta=meta,
        status_code=202,
        headers={"Location": "/api/v2/jobs/15", "Retry-After": "2"},
    )
    assert response.status_code == 202
    assert response.headers["Location"] == "/api/v2/jobs/15"
    assert response.headers["X-Job-Id"] == "15"
    assert response.headers["Cache-Control"] == "no-store"
    assert "ETag" not in response.headers


def test_cache_control_for():
    now = datetime.now(UTC)
    local = Meta(freshness="local")
    assert cache_control_for(local, 200, now) == "public, max-age=15"
    fresh = Meta(freshness="fresh", fresh_until=now + timedelta(seconds=100))
    assert cache_control_for(fresh, 200, now) == "public, max-age=30"
    fresh_short = Meta(freshness="fresh", fresh_until=now + timedelta(seconds=5))
    assert cache_control_for(fresh_short, 200, now) == "public, max-age=5"
    assert cache_control_for(local, 202, now) == "no-store"
