"""Read-only inventory for Anipex. No provider or job access."""

import asyncio
import json
import os
from pathlib import Path

import asyncpg
from redis.asyncio import Redis
from redis.exceptions import RedisError

# A single statement sees one MVCC snapshot. Include child IDs to detect deletes
# and moves, including several writes in the same transaction.
QUERY = """
WITH revisions AS (
 SELECT id AS anime_id, 'a:'||xmin::text AS rev FROM anime
 UNION ALL SELECT anime_id,'e:'||id||':'||xmin::text FROM anime_external_ids
 UNION ALL SELECT anime_id,'t:'||id||':'||xmin::text FROM anime_titles
 UNION ALL SELECT anime_id,'s:'||section||':'||xmin::text FROM anime_sections
 WHERE section LIKE 'profile:%' OR section IN ('roles','cast')
)
SELECT anime_id, md5(string_agg(rev,',' ORDER BY rev)) FROM revisions
GROUP BY anime_id ORDER BY anime_id
"""
TARGET = Path("/versions/catalog.json")


async def invalidate(redis, previous, current):
    prefix = os.getenv("ADDICTION_CACHE_PREFIX", "addiction:v2").strip(":")
    if os.getenv("ADDICTION_POSTER_BASE_URL"):
        prefix += ":lazy-posters"
    if prefix:
        prefix += ":"
    changed = [k for k in previous.keys() | current.keys() if previous.get(k) != current.get(k)]
    for start in range(0, len(changed), 256):
        titles = changed[start : start + 256]
        keys = [f"{prefix}{kind}:{k}" for k in titles for kind in ("anime:rich:v2", "anime:sections:v1")]
        async with redis.pipeline() as pipe:
            pipe.delete(*keys)
            pipe.publish(prefix + "changed", json.dumps(titles))
            await pipe.execute()


async def main():
    url = os.environ["ADDICTION_DATABASE_URL"].replace("postgresql+asyncpg:", "postgresql:")
    last = previous = None
    redis_url = os.getenv("ADDICTION_REDIS_URL")
    redis = Redis.from_url(redis_url, socket_timeout=1, socket_connect_timeout=1) if redis_url else None
    while True:
        db = None
        try:
            db = await asyncpg.connect(
                url,
                timeout=5,
                server_settings={
                    "default_transaction_read_only": "on",
                    "statement_timeout": "5000",
                    "application_name": "anipex-catalog-inventory",
                },
            )
            async with db.transaction(isolation="repeatable_read", readonly=True):
                epoch = await db.fetchval("""SELECT oid::text||':'||pg_relation_filenode('anime'::regclass)::text
                                            FROM pg_database WHERE datname=current_database()""")
                rows = await db.fetch(QUERY)
            payload = json.dumps(dict(epoch=epoch, rows=[list(r) for r in rows]), separators=(",", ":"))
            if payload != last or not TARGET.exists():
                tmp = TARGET.with_suffix(".tmp")
                tmp.write_text(payload)
                tmp.replace(TARGET)
                last = payload
                print("Published revisions:", len(rows), flush=True)
            if redis is not None:
                current = dict(rows)
                try:
                    if previous is not None:
                        async with asyncio.timeout(3):
                            await invalidate(redis, previous, current)
                    previous = current
                except (RedisError, TimeoutError, OSError):
                    print("Invalidation delayed", flush=True)
        except Exception as exc:
            print("Inventory failed:", type(exc).__name__, flush=True)
        finally:
            if db:
                await db.close()
        await asyncio.sleep(30)


if __name__ == "__main__":
    asyncio.run(main())
