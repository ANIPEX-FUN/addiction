from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import Request
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings
from app.core.metrics import (
    DB_AVAILABLE,
    DB_POOL_CONNECTIONS,
    DB_QUERIES_TOTAL,
    DB_QUERY_DURATION_SECONDS,
)

logger = logging.getLogger("addiction.db")

_KNOWN_OPERATIONS = {"select", "insert", "update", "delete", "with", "begin", "commit", "rollback", "set", "show"}


def _statement_operation(statement: str) -> str:
    stripped = statement.lstrip()
    if not stripped:
        return "other"
    token = stripped.split(None, 1)[0].lower().strip("(")
    return token if token in _KNOWN_OPERATIONS else "other"


def _refresh_pool_metrics(sync_engine: Any) -> None:
    pool = sync_engine.pool
    try:
        DB_POOL_CONNECTIONS.labels(state="checked_out").set(pool.checkedout())
    except Exception:  # noqa: BLE001 - метрики не должны ломать пул
        return
    try:
        size = float(pool.size())
        overflow = float(pool.overflow())
    except Exception:  # noqa: BLE001
        return
    DB_POOL_CONNECTIONS.labels(state="idle").set(max(0.0, size - pool.checkedout()))
    DB_POOL_CONNECTIONS.labels(state="overflow").set(max(0.0, overflow))
    DB_POOL_CONNECTIONS.labels(state="size").set(size)


def _instrument_engine(engine: AsyncEngine) -> None:
    sync_engine = engine.sync_engine

    @event.listens_for(sync_engine, "before_cursor_execute")
    def _before(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        conn.info["addiction_query_started"] = time.perf_counter()
        conn.info["addiction_query_operation"] = _statement_operation(statement)

    @event.listens_for(sync_engine, "after_cursor_execute")
    def _after(conn: Any, cursor: Any, statement: str, parameters: Any, context: Any, executemany: bool) -> None:
        started = conn.info.pop("addiction_query_started", None)
        operation = conn.info.pop("addiction_query_operation", "other")
        if started is not None:
            DB_QUERY_DURATION_SECONDS.labels(operation=operation).observe(time.perf_counter() - started)
        DB_QUERIES_TOTAL.labels(operation=operation, result="ok").inc()

    @event.listens_for(sync_engine, "handle_error")
    def _error(exception_context: Any) -> None:
        conn = exception_context.connection
        if conn is None:
            return
        operation = conn.info.pop("addiction_query_operation", "other")
        conn.info.pop("addiction_query_started", None)
        DB_QUERIES_TOTAL.labels(operation=operation, result="error").inc()

    @event.listens_for(sync_engine, "checkout")
    def _checkout(dbapi_connection: Any, connection_record: Any, connection_proxy: Any) -> None:
        _refresh_pool_metrics(sync_engine)

    @event.listens_for(sync_engine, "checkin")
    def _checkin(dbapi_connection: Any, connection_record: Any) -> None:
        _refresh_pool_metrics(sync_engine)


def create_engine(settings: Settings, *, pool_size: int | None = None, max_overflow: int | None = None) -> AsyncEngine:
    url = settings.database_url
    kwargs: dict[str, Any] = {
        "pool_pre_ping": True,
        "pool_recycle": 1800,
        "echo": False,
    }

    if url.startswith("postgresql"):
        kwargs["pool_size"] = pool_size if pool_size is not None else settings.db_pool_size
        kwargs["max_overflow"] = max_overflow if max_overflow is not None else settings.db_max_overflow
        kwargs["pool_timeout"] = settings.db_pool_timeout_s
        kwargs["connect_args"] = {
            "timeout": settings.db_connect_timeout_s,
            "server_settings": {
                "application_name": "addiction",
                "pg_trgm.similarity_threshold": "0.25",
                "statement_timeout": f"{settings.db_statement_timeout_ms}ms",
                "timezone": "UTC",
            },
        }
    elif url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}

    engine = create_async_engine(url, **kwargs)
    _instrument_engine(engine)
    return engine


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


def init_db(app: Any, settings: Settings) -> None:
    engine = create_engine(settings)
    app.state.engine = engine
    app.state.session_factory = create_session_factory(engine)


async def dispose_db(app: Any, timeout_s: float = 5.0) -> None:
    import asyncio

    engine: AsyncEngine | None = getattr(app.state, "engine", None)
    if engine is not None:
        try:
            await asyncio.wait_for(engine.dispose(), timeout=timeout_s)
        except TimeoutError:
            logger.warning("db_dispose_timeout", extra={"event": "db_dispose_timeout"})


async def check_db(session: AsyncSession, timeout_s: float = 1.0) -> bool:
    import asyncio

    try:
        await asyncio.wait_for(session.execute(text("SELECT 1")), timeout=timeout_s)
    except Exception as exc:  # noqa: BLE001
        DB_AVAILABLE.set(0)
        try:
            await session.rollback()
        except Exception:  # noqa: BLE001
            pass
        logger.warning("db_unavailable", extra={"event": "db_unavailable", "error": f"{type(exc).__name__}: {exc}"})
        return False
    DB_AVAILABLE.set(1)
    return True


async def get_session(request: Request):
    """Зависимость FastAPI: сессия SQLAlchemy с commit/rollback/close."""
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        try:
            yield session
            if session.in_transaction():
                await session.commit()
        except Exception:
            await session.rollback()
            raise
