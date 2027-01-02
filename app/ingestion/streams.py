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
    headers: dict[str, str] | None = None


def episode_media(number, season, tid, record, provider="", link=None):
    """Only consume media attached to this episode and translation."""
    from app.ingestion.adapters._helpers import parse_datetime

    extensions = {"m3u8": "hls", "mp4": "mp4", "mpd": "dash"}
    record = record if isinstance(record, dict) else {}
    entries = record.get("streams")
    candidates = list(entries) if isinstance(entries, list) else []
    for kind in extensions.values():
        if isinstance(record.get(kind), str):
            candidates.append({"kind": kind, "url": record[kind]})
    fallback = {"url": link}
    if isinstance(link, str) and link.strip():
        candidates.insert(0, fallback)
    for entry in candidates:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not isinstance(url, str) or not url.startswith(("https://", "//")):
            continue
        try:
            parts = urlsplit(url)
            if not parts.hostname or parts.username is not None:
                continue
        except ValueError:
            continue
        detected = extensions.get(parts.path.lower().rpartition(".")[2])
        kind = entry.get("kind") or detected
        if entry is fallback:
            kind = detected or "embed"
        elif (
            kind not in extensions.values()
            or (detected and detected != kind)
            or entry.get("headers")
            or (url == link and not detected)
            or parts.path.lower().endswith((".html", ".htm", ".php"))
        ):
            continue
        quality = entry.get("quality")
        if quality is not None:
            if not str(quality).isdecimal() or len(str(quality)) > 4 or not 1 <= int(quality) <= 4320:
                continue
            quality = int(quality)
        raw = entry.get("expires_at")
        until = parse_datetime(raw)
        if raw is not None and until is None:
            continue
        yield Stream(number, url, tid, season, kind, quality, until, provider=provider)


def expiry(stream, now, source=None):
    # AniLib publishes static upload paths alongside short-lived signed URLs.
    parts = urlsplit(stream.url)
    static_upload = (
        source == "anilib" and stream.kind == "mp4" and "/uploads/" in parts.path and not parts.query
    )
    limit = now + timedelta(hours=12) if stream.kind == "embed" or static_upload else now + timedelta(minutes=15)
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
        until = expiry(stream, now, source)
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
            headers=stream.headers or {},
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
                    for k in ("url", "headers", "resolved_at", "expires_at", "state", "timecodes", "updated_at")
                },
                where=VideoSource.resolved_at.is_(None) | (VideoSource.resolved_at <= now),
            )
        )
    return len(values)
