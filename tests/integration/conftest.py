from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
import pytest_asyncio
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.config import Settings
from app.main import create_app
from tests.integration.seed import seed_mirror

PROJECT_ROOT = Path(__file__).resolve().parents[2]

_TRUNCATE_SQL = """
TRUNCATE TABLE
    studios,
    video_sources,
    translations,
    episodes,
    anime_titles,
    anime_external_ids,
    schedule_entries,
    updates,
    data_freshness,
    raw_snapshots,
    snapshot_payloads,
    jobs,
    anime,
    source_state
RESTART IDENTITY CASCADE
"""

_SEED_SOURCES_SQL = """
INSERT INTO source_state (source, enabled, rate_limit_rps, burst, concurrency) VALUES
    ('aniliberty', true, 3.0, 5, 2),
    ('shikimori', true, 1.0, 2, 1),
    ('animego', true, 1.0, 2, 1),
    ('kodik', true, 3.0, 4, 2),
    ('links', true, 2.0, 3, 2)
"""


@pytest.fixture(scope="session")
def test_db_url() -> str:
    url = os.getenv("ADDICTION_TEST_DATABASE_URL", "").strip()
    if not url:
        pytest.skip("ADDICTION_TEST_DATABASE_URL is not set")
    return url


@pytest.fixture(scope="session")
def test_redis_url() -> str:
    return os.getenv("ADDICTION_TEST_REDIS_URL", "").strip()


@pytest.fixture(scope="session", autouse=True)
def migrated_db(test_db_url: str) -> None:
    env = os.environ.copy()
    env["ADDICTION_DATABASE_URL"] = test_db_url
    env.pop("ADDICTION_REDIS_URL", None)
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise AssertionError(
            f"alembic upgrade head failed ({result.returncode}):\n{result.stdout}\n{result.stderr}"
        )


@pytest_asyncio.fixture(autouse=True)
async def clean_db(test_db_url: str):
    engine = create_async_engine(test_db_url, pool_size=1, max_overflow=0)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(_TRUNCATE_SQL))
            await conn.execute(text(_SEED_SOURCES_SQL))
    finally:
        await engine.dispose()
    yield


@pytest_asyncio.fixture(autouse=True)
async def flush_redis(test_redis_url: str):
    if not test_redis_url:
        yield
        return
    redis = Redis.from_url(test_redis_url)
    try:
        await redis.flushdb()
    finally:
        await redis.aclose()
    yield


@pytest.fixture()
def make_settings(test_db_url: str, test_redis_url: str):
    def _make(**overrides) -> Settings:
        values = {
            "database_url": test_db_url,
            "redis_url": test_redis_url,
            "api_key": "",
            "admin_api_key": "",
            "log_level": "WARNING",
            "worker_metrics_port": 0,
            "worker_heartbeat_seconds": 0.5,
            "cache_prefix": "addiction:test",
        }
        values.update(overrides)
        return Settings(**values)

    return _make


@pytest_asyncio.fixture
async def app(make_settings):
    application = create_app(make_settings())
    async with application.router.lifespan_context(application):
        yield application


@pytest_asyncio.fixture
async def client(app):
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http_client:
        yield http_client


@pytest_asyncio.fixture
async def seeded(app):
    return await seed_mirror(app.state.session_factory)


@pytest_asyncio.fixture
async def make_client(make_settings):
    """Фабрика приложений с собственными настройками (API-ключи, Redis и т.п.)."""
    clients = []

    async def _make(**overrides):
        application = create_app(make_settings(**overrides))
        lifespan = application.router.lifespan_context(application)
        await lifespan.__aenter__()
        transport = httpx.ASGITransport(app=application, raise_app_exceptions=False)
        http_client = httpx.AsyncClient(transport=transport, base_url="http://testserver")
        clients.append((lifespan, http_client))
        return application, http_client

    try:
        yield _make
    finally:
        for lifespan, http_client in clients:
            await http_client.aclose()
            await lifespan.__aexit__(None, None, None)
