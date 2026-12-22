from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from app.domain.freshness import (
    FreshnessSnapshot,
    assess_freshness,
    combine_freshness,
    ensure_utc,
    ttl_until,
)
from app.domain.season import current_season


def _row(source: str, fetched_at: datetime, fresh_until: datetime, stale_until: datetime, last_error=None):
    return SimpleNamespace(
        source=source,
        fetched_at=fetched_at,
        fresh_until=fresh_until,
        stale_until=stale_until,
        last_error=last_error,
    )


def test_combine_freshness_conservative_across_sources():
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    rows = [
        _row("shikimori", now - timedelta(minutes=10), now + timedelta(minutes=60), now + timedelta(days=1), "old"),
        _row("aniliberty", now - timedelta(minutes=5), now + timedelta(minutes=30), now + timedelta(days=2), None),
    ]
    snapshot = combine_freshness(rows)
    assert snapshot is not None
    assert snapshot.fetched_at == now - timedelta(minutes=5)
    assert snapshot.fresh_until == now + timedelta(minutes=30)
    assert snapshot.stale_until == now + timedelta(days=1)
    assert snapshot.sources == ("aniliberty", "shikimori")
    assert snapshot.last_error is None


def test_combine_freshness_empty_and_naive_datetimes():
    assert combine_freshness([]) is None
    naive = datetime(2026, 1, 1, 12, 0)
    row = _row("shikimori", naive, naive + timedelta(hours=1), naive + timedelta(days=1), "err")
    snapshot = combine_freshness([row])
    assert snapshot is not None
    assert snapshot.fetched_at.tzinfo is UTC
    assert snapshot.last_error == "err"


def test_ensure_utc_converts_timezone():
    msk = datetime(2026, 1, 1, 15, 0, tzinfo=UTC).astimezone()
    assert ensure_utc(msk).tzinfo is UTC
    assert ensure_utc(datetime(2026, 1, 1, 15, 0)).tzinfo is UTC


def test_assess_freshness_states():
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    fresh = FreshnessSnapshot(now - timedelta(minutes=1), now + timedelta(minutes=5), now + timedelta(hours=1))
    stale = FreshnessSnapshot(now - timedelta(hours=1), now - timedelta(minutes=1), now + timedelta(hours=1))
    expired = FreshnessSnapshot(now - timedelta(days=2), now - timedelta(days=1), now - timedelta(minutes=1))

    assert assess_freshness(fresh, has_data=True, now=now) == "fresh"
    assert assess_freshness(stale, has_data=True, now=now) == "stale"
    assert assess_freshness(expired, has_data=True, now=now) == "expired"
    assert assess_freshness(None, has_data=True, now=now) == "stale"
    assert assess_freshness(None, has_data=False, now=now) == "absent"
    assert assess_freshness(fresh, has_data=False, now=now) == "absent"


def test_assess_freshness_boundaries():
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    at_fresh = FreshnessSnapshot(now, now, now + timedelta(hours=1))
    at_stale = FreshnessSnapshot(now, now - timedelta(seconds=1), now)
    assert assess_freshness(at_fresh, has_data=True, now=now) == "stale"
    assert assess_freshness(at_stale, has_data=True, now=now) == "expired"


def test_ttl_until_caps_and_handles_past():
    now = datetime(2026, 12, 22, 12, 0, tzinfo=UTC)
    assert ttl_until(now + timedelta(seconds=120), now=now, max_ttl_s=60) == 60
    assert ttl_until(now + timedelta(seconds=20), now=now, max_ttl_s=60) == 20
    assert ttl_until(now - timedelta(seconds=1), now=now, max_ttl_s=60) == 0


def test_current_season():
    assert current_season(datetime(2026, 12, 15, tzinfo=UTC)) == (2027, "winter")
    assert current_season(datetime(2027, 1, 10, tzinfo=UTC)) == (2027, "winter")
    assert current_season(datetime(2027, 2, 28, tzinfo=UTC)) == (2027, "winter")
    assert current_season(datetime(2026, 3, 1, tzinfo=UTC)) == (2026, "spring")
    assert current_season(datetime(2026, 5, 31, tzinfo=UTC)) == (2026, "spring")
    assert current_season(datetime(2026, 7, 1, tzinfo=UTC)) == (2026, "summer")
    assert current_season(datetime(2026, 10, 1, tzinfo=UTC)) == (2026, "autumn")
    assert current_season(datetime(2026, 11, 30, tzinfo=UTC)) == (2026, "autumn")
