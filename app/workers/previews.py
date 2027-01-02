"""On-demand episode previews, shared by all API replicas."""

import asyncio
import logging
import tempfile
import time
from collections import Counter, OrderedDict
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sqlalchemy import or_, select

from app.domain.models import Anime, Episode, Job, VideoSource
from app.domain.playback import playback_ids, playback_seasons
from app.workers.preview_frames import extract, ready_image, trusted
from app.workers.queue import enqueue

WEEK = 7 * 86400


def publish_preview(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
    try:
        temp.write_bytes(data)
        temp.chmod(0o644)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def render(fn, *args):
    try:
        with httpx.Client(timeout=8) as client:
            return fn(client, *args)
    except Exception as exc:
        # Signed URLs and upstream headers must stay out of logs.
        logging.info("Preview source unavailable (%s)", type(exc).__name__)
        return None


class PreviewLoader:
    def __init__(self, factory, directory, concurrency=12):
        self.factory = factory
        self.directory = directory / "previews"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.concurrency = concurrency
        self.background_limit = concurrency - min(2, concurrency // 6)
        self.interactive = set()
        self.render_slots = asyncio.Semaphore(min(4, concurrency))
        self.active = Counter()
        self.queues = OrderedDict()
        self.tasks = {}
        self.pending = OrderedDict()
        self.urgent = OrderedDict()
        self.titles = {}
        self.following = OrderedDict()
        self.closing = False

    async def request_title(self, anime_id):
        now = time.monotonic()
        if self.titles.get(anime_id, 0) > now:
            return
        self.titles[anime_id] = now + 300
        try:
            async with self.factory() as session:
                anime = await session.get(Anime, anime_id)
                if anime is None:
                    return
                ids = await playback_ids(session, anime)
                episodes = list(
                    await session.execute(
                        select(Episode.id, Episode.anime_id, Episode.season, Episode.number)
                        .where(Episode.anime_id.in_(ids), Episode.is_released.is_(True))
                        .order_by(Episode.season, Episode.number, Episode.id)
                    )
                )
            by_number = {(e.anime_id, e.season, e.number): e.id for e in episodes}
            for offset in range(0, len(episodes), 32):
                for episode in episodes[offset : offset + 32]:
                    following = by_number.get((episode.anime_id, episode.season, episode.number + 1))
                    if following:
                        self.following[episode.id] = following
                        if len(self.following) > 8192:
                            self.following.popitem(last=False)
                    self.request(episode.id, title=anime_id)
                await asyncio.sleep(0)
        except Exception:
            self.titles.pop(anime_id, None)
            raise

    def dispatch(self):
        while not self.closing and len(self.tasks) < self.concurrency:
            if self.urgent:
                episode_id, title = self.urgent.popitem(last=False)
                self.interactive.add(episode_id)
            else:
                if len(self.tasks) - len(self.interactive) >= self.background_limit:
                    return
                # Rotate after each assignment and reserve room for other titles.
                title = next((k for k in self.queues if self.active[k] < 3), None)
                if title is None:
                    return
                queue = self.queues.pop(title)
                episode_id, _ = queue.popitem(last=False)
                self.pending.pop(episode_id)
                if queue:
                    self.queues[title] = queue
            self.active[title] += 1
            path = self.directory / f"{episode_id}.webp"
            task = asyncio.create_task(self.run(episode_id, path, path.with_suffix(".retry")))
            self.tasks[episode_id] = task
            task.add_done_callback(lambda done, eid=episode_id, key=title: self.finished(eid, key, done))

    def finished(self, episode_id, title, task):
        self.active[title] -= 1
        if not self.active[title]:
            del self.active[title]
        self.tasks.pop(episode_id, None)
        self.interactive.discard(episode_id)
        if not task.cancelled() and task.exception():
            logging.error("Preview task failed episode=%s", episode_id)
        self.dispatch()

    def request(self, episode_id, *, playback=False, automatic=False, title=None):
        if playback:
            # Promote only existing background work, preserving per-title limits.
            following = self.following.get(episode_id)
            owner = self.pending.get(following)
            if owner is not None:
                self.queues[owner].move_to_end(following, last=False)
        if episode_id in self.tasks and title is None and not automatic:
            self.interactive.add(episode_id)
            self.dispatch()
        if self.closing or episode_id in self.tasks:
            return
        path = self.directory / f"{episode_id}.webp"
        if path.is_file():
            return
        wanted = path.with_suffix(".wanted")
        now = time.time()
        if not automatic and (not wanted.exists() or wanted.stat().st_mtime < now - 86400):
            wanted.touch()
        retry = path.with_suffix(".retry")
        backoff = 60 if playback else (21600 if automatic or title is not None else 3600)
        if retry.exists() and retry.stat().st_mtime > now - backoff:
            return
        if episode_id in self.urgent:
            return
        if title is not None:
            if episode_id in self.pending:
                return
            self.pending[episode_id] = title
            self.queues.setdefault(title, OrderedDict())[episode_id] = None
        else:
            title = self.pending.pop(episode_id, None)
            if title is not None:
                queue = self.queues[title]
                del queue[episode_id]
                if not queue:
                    del self.queues[title]
            self.urgent[episode_id] = title
        self.dispatch()

    async def run(self, episode_id, path, retry):
        try:
            if path.is_file():
                return
            data = await self.generate(episode_id)
            if data:
                await asyncio.to_thread(publish_preview, path, data)
                path.with_suffix(".wanted").unlink(missing_ok=True)
                retry.unlink(missing_ok=True)
                return
        except Exception as exc:
            logging.warning("Preview failed episode=%s error=%s", episode_id, type(exc).__name__)
        retry.touch()

    async def videos(self, ids, seasons, number):
        async with self.factory() as session:
            return list(
                await session.scalars(
                    select(VideoSource)
                    .join(Episode, Episode.id == VideoSource.episode_id)
                    .where(
                        VideoSource.anime_id.in_(ids),
                        Episode.anime_id.in_(ids),
                        Episode.season.in_(seasons),
                        Episode.number == number,
                        VideoSource.kind.in_(("hls", "mp4")),
                        VideoSource.state == "ready",
                        or_(VideoSource.expires_at.is_(None), VideoSource.expires_at > datetime.now(UTC)),
                    )
                    .order_by(VideoSource.id.desc())
                    .limit(80)
                )
            )

    async def resolving(self, job_id, episode_id):
        # The links worker may finish while its separate Kodik job is still running.
        async with self.factory() as session:
            return await session.scalar(
                select(
                    select(Job.id)
                    .where(
                        Job.state.in_(("queued", "running")),
                        Job.kind == "resolve_stream",
                        or_(Job.id == job_id, Job.payload["episode_id"].astext == str(episode_id)),
                    )
                    .exists()
                )
            )

    async def generate(self, episode_id):
        async with self.factory() as session:
            episode = await session.get(Episode, episode_id)
            if not episode:
                return None
            anime = await session.get(Anime, episode.anime_id)
            if not anime:
                return None
            ids = await playback_ids(session, anime)
            seasons = await playback_seasons(session, ids, episode.season)
            siblings = list(
                await session.scalars(
                    select(Episode).where(
                        Episode.anime_id.in_(ids), Episode.season.in_(seasons), Episode.number == episode.number
                    )
                )
            )
        info = episode.info or {}
        original = info.get("preview_url") or next(
            (e.info["preview_url"] for e in siblings if e.info.get("preview_url")), None
        )
        if original and trusted(original):
            async with self.render_slots:
                data = await asyncio.to_thread(render, ready_image, original)
            if data:
                return data
        if any(info.get(k) or anime.info.get(k) for k in ("is_blocked_by_geo", "is_blocked_by_copyrights")):
            return None
        videos = await self.videos(ids, seasons, episode.number)
        if not videos and episode.is_released:
            async with self.factory.begin() as session:
                job = await enqueue(
                    session,
                    "resolve_stream",
                    "links",
                    # Separate job key so a preview cannot suppress a full playback refresh.
                    dict(anime_id=anime.id, episode_id=episode.id, season=episode.season,
                         number=episode.number, preview_only=True),
                    priority=35 if episode_id in self.interactive else 60,
                    max_attempts=2,
                )
            for delay in (1, 1, 2, 2, 3, 5, 8, 13, 20):
                await asyncio.sleep(delay)
                # Read streams last so a concurrent completion cannot hide the final result.
                finished = delay >= 2 and not await self.resolving(job.id, episode_id)
                videos = await self.videos(ids, seasons, episode.number)
                if videos or finished:
                    break
        seen = set()
        for video in sorted(videos, key=lambda v: abs((v.quality or 480) - 480)):
            key = video.source, video.kind
            if key in seen or not trusted(video.url):
                continue
            seen.add(key)
            async with self.render_slots:
                data = await asyncio.to_thread(render, extract, video, info)
            if data:
                return data
            if len(seen) >= 3:
                break
        return None

    async def maintain(self):
        while True:
            try:
                now = time.time()
                self.titles = {k: v for k, v in self.titles.items() if v > time.monotonic()}
                missing = []
                for marker in self.directory.glob("*.wanted"):
                    if not marker.stem.isdecimal():
                        continue
                    path = marker.with_suffix(".webp")
                    if path.is_file() or marker.stat().st_mtime < now - WEEK:
                        marker.unlink(missing_ok=True)
                        marker.with_suffix(".retry").unlink(missing_ok=True)
                    else:
                        missing.append(int(marker.stem))
                    await asyncio.sleep(0)
                for offset in range(0, len(missing), 2000):
                    async with self.factory() as session:
                        rows = (
                            await session.execute(
                                select(Episode.id, Episode.anime_id)
                                .where(Episode.id.in_(missing[offset : offset + 2000]))
                                .order_by(Episode.season, Episode.number, Episode.id)
                            )
                        ).all()
                    for episode_id, anime_id in rows:
                        self.request(episode_id, title=anime_id, automatic=True)
            except Exception:
                logging.exception("Preview maintenance failed")
            await asyncio.sleep(3600)
