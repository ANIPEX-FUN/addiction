"""Read-only inventory for Anipex. No provider or job access."""
import asyncio
import json
import os
from pathlib import Path
import asyncpg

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
TARGET = Path('/versions/catalog.json')

async def main():
    url = os.environ['ADDICTION_DATABASE_URL'].replace('postgresql+asyncpg:', 'postgresql:')
    last = None
    while True:
        db = None
        try:
            db = await asyncpg.connect(url,timeout=5,server_settings={
                'default_transaction_read_only':'on','statement_timeout':'5000',
                'application_name':'anipex-catalog-inventory'})
            async with db.transaction(isolation='repeatable_read',readonly=True):
                epoch = await db.fetchval("""SELECT oid::text||':'||pg_relation_filenode('anime'::regclass)::text
                                            FROM pg_database WHERE datname=current_database()""")
                rows = await db.fetch(QUERY)
            payload = json.dumps(dict(epoch=epoch,rows=[list(r) for r in rows]),separators=(',',':'))
            if payload != last or not TARGET.exists():
                tmp = TARGET.with_suffix('.tmp')
                tmp.write_text(payload)
                tmp.replace(TARGET)
                last = payload
                print('Published revisions:',len(rows),flush=True)
        except Exception as exc:
            print('Inventory failed:',type(exc).__name__,flush=True)
        finally:
            if db:
                await db.close()
        await asyncio.sleep(30)

asyncio.run(main())
