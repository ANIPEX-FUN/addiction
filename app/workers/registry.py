from __future__ import annotations

from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.domain.models import Job
from app.workers.queue import validate_job

if TYPE_CHECKING:
    import httpx


@dataclass(frozen=True)
class WorkerContext:
    settings: Settings
    source: str
    worker_id: str
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    transport: httpx.AsyncBaseTransport | None = None


JobHandler = Callable[[WorkerContext, Job], Awaitable[None]]

_HANDLERS: dict[str, dict[str, JobHandler]] = defaultdict(dict)


def register_handler(source: str, kind: str) -> Callable[[JobHandler], JobHandler]:
    """Декоратор регистрации обработчика job kind для source."""
    validate_job(kind, source)

    def decorator(func: JobHandler) -> JobHandler:
        _HANDLERS[source][kind] = func
        return func

    return decorator


def register(source: str, kind: str, handler: JobHandler) -> None:
    validate_job(kind, source)
    _HANDLERS[source][kind] = handler


def handlers_for(source: str) -> dict[str, JobHandler]:
    return dict(_HANDLERS.get(source, {}))


def clear_handlers() -> None:
    """Используется в тестах."""
    _HANDLERS.clear()
