"""Bound cleanup work on each leader tick. NULL expiry means keep."""

from sqlalchemy import delete, func, select

from app.domain.models import RawSnapshot


async def prune_snapshots(session, limit: int = 1000) -> int:
    expired = (
        select(RawSnapshot.id)
        .where(RawSnapshot.expires_at <= func.now())
        .order_by(RawSnapshot.expires_at, RawSnapshot.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    result = await session.execute(
        delete(RawSnapshot).where(RawSnapshot.id.in_(expired)).execution_options(synchronize_session=False)
    )
    return result.rowcount
