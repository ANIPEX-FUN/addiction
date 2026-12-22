"""Only store URLs supplied by upstream metadata. Never request media."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qsl, urlsplit

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.domain.models import Episode, Translation, VideoSource


@dataclass(frozen=True)
class Stream:
    number: int
    url: str
    translation: str | None = None
    season: int = 1
    kind: str = "embed"
    quality: int | None = None
    expires_at: datetime | None = None
    timecodes: dict | None = None
    provider: str = ""


def expiry(stream, now):
    limit = now + timedelta(hours=12) if stream.kind == "embed" else now + timedelta(minutes=15)
    if stream.expires_at:
        limit = min(limit, stream.expires_at)
    for name, value in parse_qsl(urlsplit(stream.url).query, keep_blank_values=True):
        if name.lower() not in {"expires", "expires_at", "expire", "exp", "e"}:
            continue
        try:
            if value.isdecimal():
                timestamp = int(value)
                until = datetime.fromtimestamp(timestamp / 1000 if timestamp >= 10**12 else timestamp, UTC)
            else:
                until = datetime.fromisoformat(value)
            if until.tzinfo is None:
                until = until.replace(tzinfo=UTC)
        except (OverflowError, OSError, ValueError):
            return now
        if not until:
            return now
        limit = min(limit, until)
    return limit


async def save_streams(session, source, anime_id, streams, now):
    if not streams:
        return 0
    episodes = {
        (e.season, e.number): e.id for e in await session.scalars(select(Episode).where(Episode.anime_id == anime_id))
    }
    translations = {
        t.translation_id: t.id
        for t in await session.scalars(
            select(Translation).where(Translation.anime_id == anime_id, Translation.source == source)
        )
    }
    rows = {}
    for stream in streams:
        episode = episodes.get((stream.season, stream.number))
        tr = translations.get(stream.translation)
        if not episode or (stream.translation and not tr):
            continue
        url = stream.url.strip()
        if url.startswith("//"):
            url = "https:" + url
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username
            or parts.path.lower().endswith((".png", ".jpg", ".gif"))
        ):
            continue
        until = expiry(stream, now)
        if until <= now:
            continue
        key = f"{anime_id}:{episode}:{tr or 0}:{source}:{stream.kind}:{stream.quality or 0}:{stream.provider[:40]}"
        rows[key] = dict(
            anime_id=anime_id,
            episode_id=episode,
            translation_id=tr,
            source=source,
            kind=stream.kind,
            quality=stream.quality,
            url=url,
            stream_key=key,
            resolved_at=now,
            expires_at=until,
            state="ready",
            timecodes=stream.timecodes,
        )
    values = list(rows.values())
    for offset in range(0, len(values), 500):
        stmt = insert(VideoSource).values(values[offset : offset + 500])
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["stream_key"],
                set_={
                    k: getattr(stmt.excluded, k)
                    for k in ("url", "resolved_at", "expires_at", "state", "timecodes", "updated_at")
                },
                where=VideoSource.resolved_at.is_(None) | (VideoSource.resolved_at <= now),
            )
        )
    return len(values)
