"""AniList calendar. Replace the snapshot only after every page succeeds."""

from datetime import UTC, datetime, timedelta

from app.domain.freshness import utcnow
from app.ingestion.anilist_identity import resolve_media
from app.ingestion.contracts import InvalidPayloadError
from app.ingestion.discovery import HOSTS
from app.ingestion.mirror import NormalizedScheduleEntry, replace_schedule_entries, set_freshness, write_raw_snapshots
from app.ingestion.resilience import ResilientClient

QUERY = """query ($page:Int!, $start:Int!, $end:Int!) {
  Page(page:$page, perPage:50) {
    pageInfo { hasNextPage }
    airingSchedules(airingAt_greater:$start, airingAt_lesser:$end, sort:[TIME,ID]) {
      id airingAt episode media { id idMal title { romaji english native } }
    }
  }
}"""


async def calendar(client, now):
    variables = dict(
        page=1, start=int((now - timedelta(hours=6)).timestamp()), end=int((now + timedelta(days=31)).timestamp())
    )
    events, snapshots = {}, []
    while True:
        result = await client.request_json(
            "POST", "/", operation="schedule", json_body={"query": QUERY, "variables": variables.copy()}
        )
        snapshots.extend(result.snapshots)
        if result.payload.get("errors"):
            raise InvalidPayloadError("AniList calendar query failed")
        page = result.payload["data"]["Page"]
        previous = len(events)
        for row in page["airingSchedules"]:
            if row.get("media"):
                events[row["id"]] = row
        if not page["pageInfo"]["hasNextPage"]:
            return list(events.values()), snapshots
        if len(events) == previous:
            raise InvalidPayloadError("AniList calendar page did not advance")
        variables["page"] += 1


async def sync_schedule(context, job):
    from app.workers.deduplicate import merge_scheduled_previews
    from app.workers.handlers import _execute

    async def work(client, session):
        now = utcnow()
        rows, snapshots = await calendar(client, now)
        await merge_scheduled_previews(session)
        owners = await resolve_media(session, client, rows, snapshots)
        entries = []
        for row in rows:
            media = row["media"]
            key = str(media["id"])
            anime_id = owners.get(media["id"])
            names = media["title"]
            title = names.get("romaji") or names.get("english") or names.get("native")
            entries.append(
                (
                    anime_id,
                    NormalizedScheduleEntry(key, title, datetime.fromtimestamp(row["airingAt"], UTC), row["episode"]),
                )
            )
        await replace_schedule_entries(session, source="anilist", entries=entries, now=now)
        await write_raw_snapshots(session, snapshots)
        await set_freshness(
            session,
            entity_type="schedule",
            entity_key="all",
            source="anilist",
            fresh_ttl=timedelta(minutes=15),
            stale_ttl=timedelta(hours=2),
            now=now,
        )
        return {"operation": "sync_schedule"}

    await _execute(
        context,
        ResilientClient(
            source="anilist",
            base_url=HOSTS["anilist"],
            session_factory=context.session_factory,
            settings=context.settings,
            transport=context.transport,
        ),
        work,
        timeout_s=90,
    )
