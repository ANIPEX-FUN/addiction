from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.core.config import Settings
from app.core.metrics import REGISTRY
from app.main import create_app


class _FakeSession:
    def __init__(self, *, db_ok: bool = True) -> None:
        self.db_ok = db_ok
        self.rolled_back = False
        self.committed = False

    async def execute(self, statement, *args, **kwargs):  # noqa: ANN002, ANN003
        if not self.db_ok:
            raise RuntimeError("database is down")
        return SimpleNamespace(scalar=lambda: 1)

    async def rollback(self) -> None:
        self.rolled_back = True

    async def commit(self) -> None:
        self.committed = True


class _FakeSessionContext:
    def __init__(self, session: _FakeSession) -> None:
        self._session = session

    async def __aenter__(self) -> _FakeSession:
        return self._session

    async def __aexit__(self, exc_type, exc, tb) -> bool:  # noqa: ANN001
        if exc_type is not None:
            await self._session.rollback()
        return False


class _FakeSessionFactory:
    def __init__(self, session: _FakeSession) -> None:
        self.session = session
        self.calls = 0

    def __call__(self) -> _FakeSessionContext:
        self.calls += 1
        return _FakeSessionContext(self.session)


class _FakeCache:
    def __init__(self, *, enabled: bool = True, ping_ok: bool = True) -> None:
        self._enabled = enabled
        self._ping_ok = ping_ok
        self.closed = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def ping(self) -> bool:
        return self._ping_ok if self._enabled else False

    async def close(self) -> None:
        self.closed = True

    async def get_json(self, key: str, *, scope=None):  # noqa: ANN201
        _ = key
        return None

    async def set_json(self, key: str, value, ttl_s: int) -> bool:  # noqa: ANN001
        _ = (key, value, ttl_s)
        return False


def _build_app(
    *,
    db_ok: bool = True,
    cache_enabled: bool = True,
    cache_ping: bool = True,
    **settings_kwargs,
):
    settings = Settings(
        database_url="postgresql+asyncpg://addiction:addiction@127.0.0.1:1/addiction_test",
        redis_url="",
        log_level="WARNING",
        **settings_kwargs,
    )
    app = create_app(settings)
    session = _FakeSession(db_ok=db_ok)
    app.state.session_factory = _FakeSessionFactory(session)
    app.state.cache = _FakeCache(enabled=cache_enabled, ping_ok=cache_ping)
    return app, session


def _client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app, raise_app_exceptions=False),
        base_url="http://testserver",
    )


async def test_root_healthz_and_request_id():
    app, _ = _build_app()
    async with _client(app) as client:
        root = await client.get("/")
        assert root.status_code == 200
        assert root.json()["api"] == "/api/v2"
        assert root.json()["version"] == "0.1.0"
        assert root.headers["X-Request-Id"]

        health = await client.get("/healthz", headers={"X-Request-Id": "my-request-1"})
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}
        assert health.headers["X-Request-Id"] == "my-request-1"

        bad_id = await client.get("/healthz", headers={"X-Request-Id": "bad id with spaces!"})
        assert bad_id.headers["X-Request-Id"] != "bad id with spaces!"
        assert len(bad_id.headers["X-Request-Id"]) == 32

        index = await client.get("/api/v2")
        assert index.status_code == 200
        assert index.json()["version"] == "v2"
        assert index.json()["endpoints"]["search"] == "/api/v2/search"


async def test_metrics_endpoint_exposes_prometheus_and_guardrail():
    app, _ = _build_app()
    async with _client(app) as client:
        response = await client.get("/metrics")
    assert response.status_code == 200
    assert "text/plain" in response.headers["content-type"]
    text = response.text
    assert "upstream_calls_from_api_total" in text
    assert "http_requests_total" in text
    assert "db_query_duration_seconds" in text
    assert "queue_depth" in text
    assert REGISTRY.get_sample_value("upstream_calls_from_api_total") == 0.0
    # /metrics и /healthz не учитываются в http_requests_total
    assert REGISTRY.get_sample_value(
        "http_requests_total", {"method": "GET", "route": "/metrics", "status": "200"}
    ) is None


async def test_readyz_ok_degraded_disabled_and_db_down():
    app, session = _build_app(cache_enabled=True, cache_ping=True)
    async with _client(app) as client:
        response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "ok", "redis": "ok"}
    assert response.headers["Cache-Control"] == "no-store"

    app, _ = _build_app(cache_enabled=True, cache_ping=False)
    async with _client(app) as client:
        response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "ok", "redis": "degraded"}

    app, _ = _build_app(cache_enabled=False, cache_ping=False)
    async with _client(app) as client:
        response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "ok", "redis": "disabled"}

    app, session = _build_app(db_ok=False)
    async with _client(app) as client:
        response = await client.get("/readyz")
    assert response.status_code == 503
    assert response.json()["checks"]["database"] == "unavailable"
    assert response.headers["Retry-After"] == "2"
    assert session.rolled_back is True
    assert REGISTRY.get_sample_value("db_available") == 0.0


async def test_error_shapes_not_found_validation_and_unhandled():
    app, _ = _build_app()
    async with _client(app) as client:
        not_found = await client.get("/api/v2/does-not-exist")
        assert not_found.status_code == 404
        assert not_found.json()["error"]["code"] == "not_found"
        assert not_found.headers["X-Request-Id"]

        validation = await client.get("/api/v2/search")
        assert validation.status_code == 422
        body = validation.json()
        assert body["error"]["code"] == "validation_error"
        assert "query" in body["error"]["message"]

        blank = await client.get("/api/v2/search?q=%20%20")
        assert blank.status_code == 400
        assert blank.json()["error"]["code"] == "bad_arguments"

        method = await client.delete("/healthz")
        assert method.status_code == 405
        assert method.json()["error"]["code"] == "method_not_allowed"

        @app.get("/boom")
        async def boom():
            raise RuntimeError("kaboom")

        crashed = await client.get("/boom")
        assert crashed.status_code == 500
        assert crashed.json()["error"]["code"] == "internal_error"
        assert crashed.headers["X-Request-Id"]


async def test_api_key_and_admin_key_enforcement():
    app, _ = _build_app(api_key="secret-key")
    async with _client(app) as client:
        missing = await client.get("/api/v2/search?q=test")
        assert missing.status_code == 401
        assert missing.json()["error"]["code"] == "unauthorized"
        assert missing.headers["WWW-Authenticate"] == "ApiKey"

        wrong = await client.get("/api/v2/search?q=test", headers={"X-API-Key": "nope"})
        assert wrong.status_code == 401

        # Админка без ADDICTION_ADMIN_API_KEY выключена, даже с валидным API-ключом.
        disabled = await client.post(
            "/api/v2/admin/refresh",
            headers={"X-API-Key": "secret-key"},
            json={"kind": "sync_anime", "source": "shikimori"},
        )
        assert disabled.status_code == 403
        assert disabled.json()["error"]["code"] == "admin_disabled"

    app, _ = _build_app(api_key="secret-key", admin_api_key="admin-key")
    async with _client(app) as client:
        no_admin = await client.post(
            "/api/v2/admin/refresh",
            headers={"X-API-Key": "secret-key"},
            json={"kind": "sync_anime", "source": "shikimori"},
        )
        assert no_admin.status_code == 401
        assert no_admin.headers["WWW-Authenticate"] == "ApiKey"

        wrong_admin = await client.post(
            "/api/v2/admin/refresh",
            headers={"X-API-Key": "secret-key", "X-Admin-Key": "bad"},
            json={"kind": "sync_anime", "source": "shikimori"},
        )
        assert wrong_admin.status_code == 401


async def test_cors_preflight_has_request_id_and_cors_headers():
    app, _ = _build_app(cors_origins="https://app.example")
    async with _client(app) as client:
        response = await client.options(
            "/api/v2/search",
            headers={
                "Origin": "https://app.example",
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "X-API-Key",
            },
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "https://app.example"
    assert response.headers["X-Request-Id"]

    app, _ = _build_app(cors_origins="*")
    async with _client(app) as client:
        response = await client.options(
            "/api/v2/search",
            headers={"Origin": "https://any.example", "Access-Control-Request-Method": "GET"},
        )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"


async def test_openapi_contains_v2_routes_and_no_legacy():
    app, _ = _build_app()
    schema = app.openapi()
    paths = set(schema["paths"])
    assert "/api/v2/search" in paths
    assert "/api/v2/anime/{anime_ref}" in paths
    assert "/api/v2/anime/{anime_id}/streams" not in paths
    assert "/api/v2/streams/resolve" in paths
    assert "/api/v2/sources" in paths
    assert "/api/v2/admin/refresh" in paths
    assert all(path == "/" or path == "/healthz" or path == "/readyz" or path.startswith("/api/v2") for path in paths)


@pytest.mark.parametrize("method", ["GET"])
async def test_api_v2_index_is_not_in_schema(method):
    app, _ = _build_app()
    schema = app.openapi()
    assert "/api/v2" not in schema["paths"]
    async with _client(app) as client:
        response = await client.request(method, "/api/v2")
    assert response.status_code == 200
