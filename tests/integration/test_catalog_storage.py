from datetime import timedelta

from sqlalchemy import delete, func, select, text, update

from app.domain.freshness import utcnow
from app.domain.models import Anime, Episode, RawSnapshot, SnapshotPayload, Translation, VideoSource
from app.domain.repositories import catalog_anime
from app.ingestion.adapters.shikimori import normalize_anime
from app.ingestion.mirror import NormalizedEpisode, upsert_anime_bundle
from app.workers.retention import prune_snapshots


async def test_archive_history_and_shared_expiration(app):
    async with app.state.session_factory.begin() as db:
        for i, body in enumerate([{"a": 1, "b": 2}, {"b": 2, "a": 1}, {"a": 3}]):
            db.add(
                RawSnapshot(
                    source="test",
                    operation="test",
                    params_hash=str(i),
                    payload=body,
                    expires_at=utcnow() - timedelta(days=1),
                )
            )
        await db.flush()
        bodies = select(func.count()).select_from(SnapshotPayload)
        assert await db.scalar(bodies) == 2
        row = (await db.execute(select(RawSnapshot.id, RawSnapshot.payload).order_by(RawSnapshot.id))).first()
        assert row.payload == {"a": 1, "b": 2}
        assert list(await db.scalars(select(RawSnapshot.payload).order_by(RawSnapshot.id))) == [
            {"a": 1, "b": 2},
            {"a": 1, "b": 2},
            {"a": 3},
        ]
        assert await prune_snapshots(db, 1) == 1
        assert await db.scalar(bodies) == 2
        assert (await db.scalar(select(RawSnapshot).order_by(RawSnapshot.id))).payload == {"a": 1, "b": 2}
        assert await prune_snapshots(db) == 2
        assert await db.scalar(bodies) == 0


async def test_availability_changes_and_cascades(app):
    async with app.state.session_factory.begin() as db:
        db.add_all([Anime(id=1), Anime(id=2)])
        await db.flush()
        db.add(Episode(id=1, anime_id=1, number=1, is_released=True))
        db.add(Translation(anime_id=1, source="test", translation_id="1"))
        await db.flush()
        for key, kind, expiry in [
            ("a", "embed", None),
            ("b", "hls", utcnow() + timedelta(hours=1)),
            ("c", "hls", None),
        ]:
            db.add(
                VideoSource(
                    anime_id=1,
                    episode_id=1,
                    kind=kind,
                    stream_key=key,
                    expires_at=expiry,
                    source="test",
                    url="https://example.org",
                )
            )
        await db.flush()
        stats = text(
            "SELECT released, translations, has_video, available_episodes FROM title_availability WHERE anime_id=1"
        )
        assert (await db.execute(stats)).one() == (1, 1, True, 1)
        assert (await catalog_anime(db, has_video=True))[1] == 1
        await db.execute(update(VideoSource).where(VideoSource.stream_key == "a").values(state="expired"))
        assert (await db.execute(stats)).one() == (1, 1, True, 1)
        await db.execute(
            update(VideoSource).where(VideoSource.stream_key == "b").values(expires_at=utcnow() - timedelta(hours=1))
        )
        assert (await catalog_anime(db, has_video=False))[1] == 2
        assert (await db.execute(stats)).one() == (1, 1, False, 0)
        await db.execute(delete(Episode))
        await db.execute(delete(Translation))
        assert (await db.execute(stats)).one() == (0, 0, False, 0)
        await db.execute(delete(Anime))
        assert not await db.scalar(text("SELECT count(*) FROM title_stats"))


async def test_estimated_episode_becomes_confirmed(app):
    async with app.state.session_factory.begin() as db:
        bundle = normalize_anime(dict(id=123, episodes=12, episodes_aired=1))
        await upsert_anime_bundle(db, bundle)
        assert list(await db.scalars(select(Episode.is_synthetic))) == [True]
        key = await db.scalar(select(Episode.id))
        confirmed = normalize_anime(dict(id=123, episodes=12, episodes_aired=1))
        confirmed.episodes = [NormalizedEpisode(1, title="real", is_released=True)]
        await upsert_anime_bundle(db, confirmed)
        await upsert_anime_bundle(db, bundle)
        assert (await db.execute(select(Episode.id, Episode.is_synthetic, Episode.title))).one() == (key, False, "real")


async def test_only_scheduled_future_episode_is_persisted(app):
    async with app.state.session_factory.begin() as db:
        bundle = normalize_anime(dict(id=42, episodes=12, episodes_aired=1, next_episode_at="2030-02-01T00:00:00Z"))
        await upsert_anime_bundle(db, bundle)
        rows = (await db.execute(select(Episode).order_by(Episode.number))).scalars().all()
        assert [e.number for e in rows] == [1, 2]
        assert rows[1].is_synthetic and rows[1].air_date.isoformat() == "2030-02-01"
