"""Source worker with transactional queue claims and notification wakeups."""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import socket
import time

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging
from app.core.metrics import (
    WORKER_HANDLERS,
    WORKER_UP,
)
from app.core.tracing import configure_tracing, span
from app.domain.models import Job
from app.workers.metrics_server import MetricsServer, start_metrics_server
from app.workers.queue import (
    WORKER_SOURCES,
    claim_job,
    mark_done,
    mark_failed,
    refresh_queue_metrics,
)
from app.workers.registry import JobHandler, WorkerContext, handlers_for
from app.workers.runtime import install_stop_handlers

logger = logging.getLogger("addiction.worker")


async def _wait_or_stop(stop: asyncio.Event, timeout: float) -> None:
    if timeout <= 0:
        await asyncio.sleep(0)
        return
    try:
        await asyncio.wait_for(stop.wait(), timeout=timeout)
    except TimeoutError:
        pass


async def _mark_done(factory: async_sessionmaker[AsyncSession], job: Job) -> None:
    async with factory() as session:
        managed = await session.get(Job, job.id)
        if managed is None or managed.state != "running":
            logger.warning(
                "job_not_running_on_complete",
                extra={"event": "job_not_running_on_complete", "job_id": job.id, "job_kind": job.kind},
            )
            return
        await mark_done(session, managed)
        await session.commit()


async def _mark_failed(
    factory: async_sessionmaker[AsyncSession],
    job: Job,
    error: str,
    *,
    retryable: bool = True,
) -> None:
    try:
        async with factory() as session:
            managed = await session.get(Job, job.id)
            if managed is None or managed.state != "running":
                return
            await mark_failed(session, managed, error, retryable=retryable)
            await session.commit()
    except Exception as exc:  # noqa: BLE001 - recovery вернёт задачу в очередь
        logger.error(
            "job_failure_not_recorded",
            extra={
                "event": "job_failure_not_recorded",
                "job_id": job.id,
                "job_kind": job.kind,
                "source": job.source,
                "error": f"{type(exc).__name__}: {exc}",
            },
        )


async def _process_job(context: WorkerContext, job: Job, handler: JobHandler) -> None:
    started = time.perf_counter()
    try:
        with span("job." + job.kind, parent=job.traceparent, source=job.source, job_id=job.id):
            await handler(context, job)
    except asyncio.CancelledError:
        await _mark_failed(context.session_factory, job, "worker_cancelled", retryable=True)
        raise
    except Exception as exc:  # noqa: BLE001 - любая ошибка handler'а превращается в retry/dead
        logger.exception(
            "job_handler_failed",
            extra={
                "event": "job_handler_failed",
                "job_id": job.id,
                "job_kind": job.kind,
                "source": job.source,
                "error": f"{type(exc).__name__}: {exc}",
            },
        )
        retryable = bool(getattr(exc, "retryable", True))
        await _mark_failed(
            context.session_factory,
            job,
            f"{type(exc).__name__}: {exc}",
            retryable=retryable,
        )
    else:
        await _mark_done(context.session_factory, job)
        logger.info(
            "job_done",
            extra={
                "event": "job_done",
                "job_id": job.id,
                "job_kind": job.kind,
                "source": job.source,
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            },
        )


async def listen_jobs(settings, source, wake):
    import asyncpg

    while True:
        conn = None
        try:
            conn = await asyncpg.connect(
                settings.database_url.replace("postgresql+asyncpg://", "postgresql://"), timeout=3
            )
            disconnected = asyncio.Event()
            conn.add_termination_listener(lambda _, event=disconnected: event.set())

            def notify(connection, pid, channel, payload):
                if source == payload:
                    wake.set()

            await conn.add_listener("addiction_jobs", notify)
            wake.set()
            await disconnected.wait()
        except Exception:
            logger.warning("listen_failed", exc_info=True)
        finally:
            if conn:
                try:
                    await conn.close(timeout=2)
                except (TimeoutError, OSError):
                    conn.terminate()
        await asyncio.sleep(3)


async def run_worker(
    source: str,
    *,
    settings: Settings | None = None,
    metrics_port: int | None = None,
    stop_event: asyncio.Event | None = None,
    install_signals: bool = True,
) -> None:
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)
    configure_tracing(resolved_settings, "worker-" + source)
    if source not in WORKER_SOURCES:
        raise ValueError(f"Unknown source {source!r}; expected one of {', '.join(WORKER_SOURCES)}")

    worker_id = f"{source}-{socket.gethostname()}-{os.getpid()}"[:120]
    engine = create_engine(resolved_settings, pool_size=3, max_overflow=2)
    factory = create_session_factory(engine)
    context = WorkerContext(
        settings=resolved_settings,
        source=source,
        worker_id=worker_id,
        engine=engine,
        session_factory=factory,
    )
    from app.workers.handlers import register_default_handlers

    register_default_handlers()
    handlers = handlers_for(source)
    if source=="kodik" and (resolved_settings.kodik_token or resolved_settings.kodik_token_file or resolved_settings.secret_key):
        from app.workers.queue import enqueue
        async with factory.begin() as session:
            await enqueue(session,"refresh_kodik_token","kodik")
    WORKER_HANDLERS.labels(source=source).set(len(handlers))
    WORKER_UP.labels(source=source).set(1)

    resolved_port = resolved_settings.worker_metrics_port if metrics_port is None else metrics_port
    metrics_server: MetricsServer | None = None
    try:
        metrics_server = start_metrics_server(resolved_port)
    except OSError as exc:
        WORKER_UP.labels(source=source).set(0)
        await engine.dispose()
        raise RuntimeError(f"Cannot start worker metrics server on port {resolved_port}: {exc}") from exc

    stop = stop_event if stop_event is not None else asyncio.Event()
    loop = asyncio.get_running_loop()
    if stop_event is None and install_signals:
        install_stop_handlers(loop, stop)

    logger.info(
        "worker_started",
        extra={
            "event": "worker_started",
            "source": source,
            "job_id": None,
            "cache": "stub" if not handlers else "active",
        },
    )
    if not handlers:
        logger.info(
            "worker_stub_idle",
            extra={"event": "worker_stub_idle", "source": source},
        )

    wake = asyncio.Event()
    listener = asyncio.create_task(listen_jobs(resolved_settings, source, wake)) if handlers else None
    from app.workers.profile_lookup import HOSTS, lookup_loop
    profiles = asyncio.create_task(lookup_loop(context)) if resolved_settings.profile_sync_enabled and source in HOSTS else None
    last_heartbeat = 0.0
    claims = 0
    try:
        while not stop.is_set():
            wake.clear()
            job: Job | None = None
            if handlers:
                try:
                    async with factory() as session:
                        job = await claim_job(
                            session,
                            worker_id=worker_id,
                            sources=[source],
                            kinds=tuple(handlers.keys()),
                            prefer_sections=source == "shikimori" and claims % 3 == 2,
                        )
                        if job is not None:
                            await session.commit()
                            claims += 1
                        else:
                            await session.rollback()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - БД может быть временно недоступна
                    logger.warning(
                        "worker_claim_failed",
                        extra={
                            "event": "worker_claim_failed",
                            "source": source,
                            "error": f"{type(exc).__name__}: {exc}",
                        },
                    )
                    await _wait_or_stop(stop, 1.0)
                    continue

                if job is not None:
                    handler = handlers.get(job.kind)
                    if handler is None:
                        await _mark_failed(
                            context.session_factory,
                            job,
                            f"no handler for job kind {job.kind!r}",
                            retryable=False,
                        )
                    else:
                        await _process_job(context, job, handler)

            now_mono = time.monotonic()
            if now_mono - last_heartbeat >= resolved_settings.worker_heartbeat_seconds:
                try:
                    async with factory() as session:
                        await refresh_queue_metrics(session, sources=[source])
                        await session.commit()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "worker_heartbeat_failed",
                        extra={
                            "event": "worker_heartbeat_failed",
                            "source": source,
                            "error": f"{type(exc).__name__}: {exc}",
                        },
                    )
                last_heartbeat = now_mono

            if job is not None:
                await asyncio.sleep(0)
                continue
            if handlers:
                waits = [asyncio.create_task(event.wait()) for event in (stop, wake)]
                try:
                    await asyncio.wait(
                        waits, timeout=resolved_settings.worker_poll_interval_s, return_when=asyncio.FIRST_COMPLETED
                    )
                finally:
                    for task in waits:
                        task.cancel()
                    await asyncio.gather(*waits, return_exceptions=True)
            else:
                await _wait_or_stop(stop, resolved_settings.worker_heartbeat_seconds)
    finally:
        if profiles:
            profiles.cancel()
            await asyncio.gather(profiles,return_exceptions=True)
        if listener:
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)
        WORKER_UP.labels(source=source).set(0)
        if metrics_server is not None:
            metrics_server.stop()
        await engine.dispose()
        logger.info("worker_stopped", extra={"event": "worker_stopped", "source": source})


def cli() -> None:
    parser = argparse.ArgumentParser(description="Addiction v2 worker")
    parser.add_argument("--source", required=True, choices=WORKER_SOURCES, help="Источник/воркер")
    args = parser.parse_args()
    try:
        asyncio.run(run_worker(args.source))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    cli()
