from datetime import timedelta

from sqlalchemy import select

from app.domain.freshness import utcnow
from app.domain.models import RawSnapshot
from app.workers.retention import prune_snapshots


async def test_expiry_batches(app):
    now = utcnow()
    async with app.state.session_factory.begin() as session:
        for ttl in (-2, -1, 60, None):
            session.add(
                RawSnapshot(
                    source="animego",
                    operation="test",
                    params_hash="test",
                    payload={},
                    expires_at=now + timedelta(seconds=ttl) if ttl else None,
                )
            )
        await session.flush()
        assert await prune_snapshots(session, limit=1) == 1
        assert await prune_snapshots(session) == 1
        assert await prune_snapshots(session) == 0
        assert len((await session.scalars(select(RawSnapshot.id))).all()) == 2
