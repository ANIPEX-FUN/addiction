"""Periodic scheduler with a PostgreSQL advisory lock and stalled job recovery."""

from __future__ import annotations

import argparse
import asyncio
import logging
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from app.core.config import Settings, get_settings
from app.core.db import create_engine, create_session_factory
from app.core.logging import configure_logging
from app.core.metrics import RETENTION_LAST_SUCCESS, SCHEDULER_LEADER, SNAPSHOTS_PRUNED
from app.core.tracing import configure_tracing, span
from app.workers.metrics_server import MetricsServer, start_metrics_server
from app.workers.periodic import schedule_due
from app.workers.queue import recover_stuck_jobs, refresh_queue_metrics
from app.workers.retention import compact_snapshots, prune_snapshots
from app.workers.runtime import install_stop_handlers

logger = logging.getLogger("addiction.scheduler")

# Произвольный стабильный 64-битный ключ advisory lock для scheduler.
SCHEDULER_LOCK_KEY = 0x415045584C495354


async def _wait_or_stop(stop: asyncio.Event, timeout: float) -> None:
    if timeout <= 0:
        await asyncio.sleep(0)
        return
    try:
        await asyncio.wait_for(stop.wait(), timeout=timeout)
    except TimeoutError:
        pass


async def _release_leader(conn: AsyncConnection) -> None:
    try:
        await conn.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": SCHEDULER_LOCK_KEY})
        await conn.commit()
    except Exception:  # noqa: BLE001 - соединение могло уже умереть
        pass
    finally:
        try:
            await conn.close()
        except Exception:  # noqa: BLE001
            pass


async def run_scheduler(
    *,
    settings: Settings | None = None,
    metrics_port: int | None = None,
    stop_event: asyncio.Event | None = None,
    install_signals: bool = True,
    stalled_after_s: float = 120.0,
    recovery_interval_s: float = 60.0,
) -> None:
    resolved_settings = settings or get_settings()
    configure_logging(resolved_settings.log_level)
    configure_tracing(resolved_settings, "scheduler")

    engine: AsyncEngine = create_engine(resolved_settings, pool_size=2, max_overflow=1)
    factory = create_session_factory(engine)
    resolved_port = resolved_settings.worker_metrics_port if metrics_port is None else metrics_port
    metrics_server: MetricsServer | None = None
    try:
        metrics_server = start_metrics_server(resolved_port)
    except OSError as exc:
        await engine.dispose()
        raise RuntimeError(f"Cannot start scheduler metrics server on port {resolved_port}: {exc}") from exc

    stop = stop_event if stop_event is not None else asyncio.Event()
    loop = asyncio.get_running_loop()
    if stop_event is None and install_signals:
        install_stop_handlers(loop, stop)

    heartbeat_s = max(0.5, resolved_settings.worker_heartbeat_seconds)
    leader_conn: AsyncConnection | None = None
    standby_logged = False
    last_heartbeat = 0.0
    last_recovery = 0.0
    due = {}

    logger.info("scheduler_started", extra={"event": "scheduler_started", "source": "scheduler"})
    try:
        while not stop.is_set():
            if leader_conn is None:
                try:
                    conn = await engine.connect()
                    try:
                        acquired = bool(
                            await conn.scalar(
                                text("SELECT pg_try_advisory_lock(:key)"),
                                {"key": SCHEDULER_LOCK_KEY},
                            )
                        )
                    except Exception:
                        await conn.close()
                        raise
                    if acquired:
                        # Закрываем неявную транзакцию, чтобы лидерское соединение
                        # не висело в idle in transaction. Advisory lock сессионный
                        # и переживает COMMIT.
                        await conn.commit()
                        leader_conn = conn
                        last_heartbeat = 0
                        due.clear()
                        standby_logged = False
                        SCHEDULER_LEADER.set(1)
                        logger.info(
                            "scheduler_leader_acquired",
                            extra={"event": "scheduler_leader_acquired", "source": "scheduler"},
                        )
                    else:
                        await conn.close()
                        SCHEDULER_LEADER.set(0)
                        if not standby_logged:
                            standby_logged = True
                            logger.info(
                                "scheduler_standby",
                                extra={"event": "scheduler_standby", "source": "scheduler"},
                            )
                        await _wait_or_stop(stop, min(heartbeat_s, 5.0))
                        continue
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    SCHEDULER_LEADER.set(0)
                    logger.warning(
                        "scheduler_lock_failed",
                        extra={
                            "event": "scheduler_lock_failed",
                            "source": "scheduler",
                            "error": f"{type(exc).__name__}: {exc}",
                        },
                    )
                    await _wait_or_stop(stop, 2.0)
                    continue

            now = time.monotonic()
            if now - last_heartbeat >= heartbeat_s:
                try:
                    await leader_conn.scalar(text("SELECT 1"))
                    await leader_conn.commit()
                    async with factory() as session:
                        await refresh_queue_metrics(session)
                        with span("scheduler.tick"):
                            pending = await schedule_due(session, resolved_settings, due, now)
                        await session.commit()
                        due = pending
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "scheduler_heartbeat_failed",
                        extra={
                            "event": "scheduler_heartbeat_failed",
                            "source": "scheduler",
                            "error": f"{type(exc).__name__}: {exc}",
                        },
                    )
                    # Если лидерское соединение умерло, освобождаем лидерство и
                    # пробуем переподключиться на следующей итерации.
                    try:
                        await leader_conn.scalar(text("SELECT 1"))  # type: ignore[union-attr]
                        await leader_conn.commit()  # type: ignore[union-attr]
                    except Exception:  # noqa: BLE001
                        logger.warning(
                            "scheduler_leader_lost",
                            extra={"event": "scheduler_leader_lost", "source": "scheduler"},
                        )
                        await _release_leader(leader_conn)  # type: ignore[arg-type]
                        leader_conn = None
                        SCHEDULER_LEADER.set(0)
                last_heartbeat = now

            if leader_conn is not None and now - last_recovery >= recovery_interval_s:
                try:
                    async with factory() as session:
                        recovered = await recover_stuck_jobs(session, stalled_after_s=stalled_after_s)
                        await session.commit()
                    if recovered:
                        logger.info(
                            "stuck_jobs_recovered",
                            extra={"event": "stuck_jobs_recovered", "source": "scheduler", "status": recovered},
                        )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "scheduler_recovery_failed",
                        extra={
                            "event": "scheduler_recovery_failed",
                            "source": "scheduler",
                            "error": f"{type(exc).__name__}: {exc}",
                        },
                    )
                last_recovery = now
                try:
                    async with factory.begin() as session:
                        count = await prune_snapshots(session)
                    async with factory.begin() as session:
                        await compact_snapshots(session)
                    SNAPSHOTS_PRUNED.inc(count)
                    RETENTION_LAST_SUCCESS.set(time.time())
                except Exception:
                    logger.exception("snapshot_retention_failed")

            if leader_conn is not None:
                await _wait_or_stop(stop, min(heartbeat_s, resolved_settings.scheduler_tick_s))
            else:
                await _wait_or_stop(stop, 2.0)
    finally:
        if leader_conn is not None:
            await _release_leader(leader_conn)
            leader_conn = None
        SCHEDULER_LEADER.set(0)
        if metrics_server is not None:
            metrics_server.stop()
        await engine.dispose()
        logger.info("scheduler_stopped", extra={"event": "scheduler_stopped", "source": "scheduler"})


def cli() -> None:
    parser = argparse.ArgumentParser(description="Addiction v2 scheduler")
    parser.parse_args()
    try:
        asyncio.run(run_scheduler())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    cli()
