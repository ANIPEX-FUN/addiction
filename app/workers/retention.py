"""Bound cleanup work on each leader tick. NULL expiry means keep."""

from sqlalchemy import delete, func, select, text

from app.domain.models import RawSnapshot, SnapshotPayload


async def prune_snapshots(session, limit: int = 1000) -> int:
    expired = (
        select(RawSnapshot.id)
        .where(RawSnapshot.expires_at <= func.now())
        .order_by(RawSnapshot.expires_at, RawSnapshot.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    removed = list(
        await session.scalars(
            delete(RawSnapshot)
            .where(RawSnapshot.id.in_(expired))
            .returning(RawSnapshot.payload_digest)
            .execution_options(synchronize_session=False)
        )
    )
    keys = sorted({key for key in removed if key is not None})
    if keys:
        # Serialize with the insert trigger before checking references in a fresh snapshot.
        await session.execute(
            select(SnapshotPayload.digest)
            .where(SnapshotPayload.digest.in_(keys))
            .order_by(SnapshotPayload.digest)
            .with_for_update()
        )
        await session.execute(
            delete(SnapshotPayload)
            .where(
                SnapshotPayload.digest.in_(keys),
                ~select(RawSnapshot.id).where(RawSnapshot.payload_digest == SnapshotPayload.digest).exists(),
            )
            .execution_options(synchronize_session=False)
        )
    return len(removed)


async def compact_snapshots(session, limit: int = 100) -> int:
    """Let the insert/update trigger move legacy bodies in small, restartable batches."""
    result = await session.execute(
        text("""
        UPDATE raw_snapshots SET payload = payload
        WHERE id IN (
            SELECT id FROM raw_snapshots WHERE payload_digest IS NULL
            ORDER BY id LIMIT :batch FOR UPDATE SKIP LOCKED
        )
    """),
        {"batch": limit},
    )
    return result.rowcount
