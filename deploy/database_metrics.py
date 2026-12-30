"""Local Addiction database metrics. No row data or query text is exported."""
import asyncio
import os
import time
import re
from contextlib import asynccontextmanager

import asyncpg
import redis.asyncio as redis
import uvicorn
from fastapi import FastAPI, Response


async def metrics():
    lines = list(snapshot)
    try:
        conn = await asyncpg.connect(os.environ["PG_DSN"], timeout=2, command_timeout=3)
        try:
            row = await conn.fetchrow("""
                SELECT numbackends,xact_commit,xact_rollback,blks_hit,blks_read,
                       deadlocks,temp_bytes,tup_returned,tup_fetched,tup_inserted,tup_updated,tup_deleted,temp_files,conflicts,
        sessions,sessions_abandoned,sessions_fatal,sessions_killed,active_time,idle_in_transaction_time,
        current_setting('max_connections')::int as max_connections,
        extract(epoch from pg_postmaster_start_time()) as started_seconds,
        (select count(*) from pg_stat_activity where datname=current_database() and state='active') as active,
        (select count(*) from pg_stat_activity where datname=current_database() and state='idle in transaction') as idle_tx,
        (select coalesce(max(extract(epoch from clock_timestamp()-xact_start)),0) from pg_stat_activity where datname=current_database() and pid<>pg_backend_pid()) as oldest_tx_seconds,
        (select sum(n_dead_tup) from pg_stat_user_tables) as dead_rows,
        (select sum(seq_scan) from pg_stat_user_tables) as seq_scans,
        (select sum(idx_scan) from pg_stat_user_tables) as index_scans,
        (select sum(autovacuum_count) from pg_stat_user_tables) as autovacuums,
        (select sum(autoanalyze_count) from pg_stat_user_tables) as analyzes,
                       pg_database_size(datname) AS size_bytes,
                       (SELECT count(*) FROM pg_stat_activity WHERE
                        datname=current_database() AND wait_event_type='Lock') AS waiting
                FROM pg_stat_database WHERE datname=current_database()
            """)
            lines.extend(f"stack_pg_{k} {v}" for k, v in row.items())
        finally:
            await conn.close(timeout=1)
        lines.append('stack_available{component="postgres"} 1')
    except (OSError, asyncio.TimeoutError, asyncpg.PostgresError):
        lines.append('stack_available{component="postgres"} 0')
    try:
        async with redis.Redis(host="redis", socket_timeout=2, socket_connect_timeout=2) as client:
            info = await client.info()
        for key in ("connected_clients", "used_memory", "maxmemory", "total_commands_processed",
                    "keyspace_hits", "keyspace_misses", "evicted_keys", "expired_keys",
                    "blocked_clients", "rejected_connections",
                    "used_memory_rss", "used_memory_peak", "used_memory_dataset", "used_memory_overhead", "mem_fragmentation_ratio", "allocator_frag_ratio", "total_net_input_bytes", "total_net_output_bytes", "total_connections_received", "total_error_replies", "instantaneous_ops_per_sec", "used_cpu_sys", "used_cpu_user", "uptime_in_seconds", "connected_slaves", "pubsub_channels", "pubsub_patterns", "latest_fork_usec", "rdb_changes_since_last_save", "aof_enabled", "client_recent_max_input_buffer", "client_recent_max_output_buffer", "maxclients", "expired_stale_perc", "total_reads_processed", "total_writes_processed"):
            if key not in info:
                continue
            lines.append(f'stack_redis_{key}{{store="redis"}} {info[key]}')
        lines.append('stack_available{component="redis"} 1')
    except (OSError, asyncio.TimeoutError, redis.RedisError):
        lines.append('stack_available{component="redis"} 0')
    return Response(media_type="text/plain", content="\n".join(lines)+"\n")


snapshot = []
# Aggregate only bounded dimensions. No titles, URLs, tokens or user identifiers.
queries = [
    ("catalog", """SELECT count(*) titles, count(*) filter(where status='ongoing') ongoing,
        count(*) filter(where status='released') released, count(*) filter(where status='anons') announced,
        count(*) filter(where nullif(poster_url,'') is null) missing_poster,
        count(*) filter(where nullif(description,'') is null) missing_description,
        count(*) filter(where year is null) missing_year,
        count(*) filter(where created_at>now()-interval '24 hours') new_24h,
        count(*) filter(where updated_at>now()-interval '24 hours') changed_24h,
        (select count(*) from episodes) episodes,
        (select count(*) from translations) translations,
        (select count(*) from schedule_entries where air_at between now() and now()+interval '7 days') premieres_7d,
        (select count(*) from updates where created_at>now()-interval '24 hours') updates_24h
        FROM anime"""),
    ("video", """SELECT source, count(*) streams, count(distinct anime_id) titles,
        count(*) filter(where state='ready') ready,
        count(*) filter(where expires_at<now()) expired,
        count(*) filter(where created_at>now()-interval '24 hours') new_24h
        FROM video_sources GROUP BY source"""),
    ("freshness", """SELECT source, count(*) records,
        count(*) filter(where fresh_until>now()) fresh,
        count(*) filter(where fresh_until<=now() and stale_until>now()) stale,
        count(*) filter(where stale_until<=now()) expired,
        count(*) filter(where last_error is not null) errors
        FROM data_freshness GROUP BY source"""),
    ("archive", """SELECT source, count(*) snapshots, coalesce(sum(payload_bytes),0) bytes,
        count(*) filter(where expires_at<now()) expired,
        count(*) filter(where http_status>=400) errors
        FROM raw_snapshots GROUP BY source"""),
    ("source", """SELECT source, enabled::int enabled, concurrency, rate_limit_rps,
        extract(epoch from last_success_at) last_success_seconds,
        coalesce((circuit_open_until>now())::int,0) circuit_open
        FROM source_state"""),
    ("tasks", """SELECT source, count(*) filter(where state='queued') queued,
        count(*) filter(where state='running') running,
        count(*) filter(where state='failed') failed,
        count(*) filter(where state='dead') dead,
        count(*) filter(where state='running' and locked_at<now()-interval '15 minutes') locked_15m,
        count(*) filter(where state='done' and updated_at>now()-interval '1 hour') done_1h,
        count(*) filter(where state='dead' and updated_at>now()-interval '1 hour') dead_1h,
        count(*) filter(where state='queued' and not_before<=now()) due
        FROM jobs GROUP BY source""")
]


async def refresh():
    global snapshot
    while True:
        try:
            data = []
            conn = await asyncpg.connect(os.environ["PG_DSN"], timeout=3, command_timeout=5,
                server_settings={"default_transaction_read_only":"on", "statement_timeout":"4500"})
            try:
                for prefix, sql in queries:
                    for row in await conn.fetch(sql):
                        values = dict(row)
                        source = values.pop("source", None)
                        if source and not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", source):
                            continue
                        labels = f'{{source="{source}"}}' if source else ""
                        for key, value in values.items():
                            if value is not None:
                                data.append(f"addiction_{prefix}_{key}{labels} {value}")
                snapshot = data + [f"stack_snapshot_timestamp_seconds {time.time()}"]
            finally:
                await conn.close(timeout=1)
        except Exception as error:
            print("Snapshot failed", type(error).__name__, getattr(error, "sqlstate", ""), flush=True)
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(app):
    task = asyncio.create_task(refresh())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.get("/metrics")(metrics)
uvicorn.run(app, host="0.0.0.0", port=9466, access_log=False)
