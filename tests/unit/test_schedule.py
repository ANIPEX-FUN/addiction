from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest

from app.domain.models import Anime, ScheduleEntry
from app.domain.schedule import card_entry, resolve
from app.ingestion.adapters.kodik import KodikAdapter
from app.ingestion.anilist_schedule import calendar
from app.ingestion.contracts import InvalidPayloadError, RawResult

NOW = datetime(2026, 12, 30, tzinfo=UTC)
END = NOW + timedelta(days=7)


def row(source, number=2, hours=1):
    return ScheduleEntry(
        id=number,
        source=source,
        anime_id=1,
        external_id="1",
        episode_number=number,
        air_at=NOW + timedelta(hours=hours),
        updated_at=NOW,
    ), Anime(id=1, status="ongoing")


def test_merge_before_date_filter_preserves_dubs_and_distinct_episodes():
    rows = [row("animego", hours=3), row("anilist"), row("shikimori"), row("aniliberty"), row("animego", 3)]
    original, dub, other = resolve(rows, NOW, END)
    assert original.sources == ["shikimori", "anilist", "animego"]
    assert original.warnings == ["different_times"]
    assert original.time_precision == "source"
    assert dub.release_type == "dub" and dub.time_precision == "estimated"
    assert other.time_precision == "day"
    assert resolve(rows, NOW + timedelta(hours=2), END) == []
    assert resolve(rows, NOW, END, "dub") == [dub]


def test_stale_kodik_next_date_cannot_hide_future_catalog_event():
    rows = [row("kodik", hours=-48), row("catalog")]
    assert [event.entry.source for event in resolve(rows, NOW, END)] == ["catalog"]


def test_no_item_cap():
    assert len(resolve([row("shikimori", i) for i in range(1, 302)], NOW, END)) == 301


def test_card_and_validation():
    anime = Anime(
        id=9, status="ongoing", episodes_total=12, info={"episodes_aired": 11, "next_episode_at": END.isoformat()}
    )
    card = card_entry(anime, NOW)
    assert card.episode_number == 12
    assert resolve([(card, anime)], NOW, END)[0].time_precision == "estimated"
    anime.status = "released"
    assert card_entry(anime, NOW) is None
    assert resolve([(card, anime)], NOW, END)[0].warnings == ["completed_title"]
    assert not resolve([(row("animego", 13)[0], anime), row("kodik", 0)], NOW, END)


@pytest.mark.asyncio
async def test_kodik_schedule_pagination():
    client = object.__new__(KodikAdapter)
    first = RawResult("kodik", "schedule", {"results": [1], "next_page": "https://example.org/?next=abc"}, NOW)
    last = RawResult("kodik", "schedule", {"results": [2]}, NOW)
    client.call = AsyncMock(side_effect=[first, last])
    assert (await client.schedule()).payload["results"] == [1, 2]
    assert client.call.call_args.kwargs["next"] == "abc"
    client.call = AsyncMock(side_effect=[first, first])
    with pytest.raises(InvalidPayloadError):
        await client.schedule()


@pytest.mark.asyncio
async def test_anilist_schedule_pages():
    def page(i):
        data = {"pageInfo": {"hasNextPage": i == 1}, "airingSchedules": [{"id": i, "media": {"id": 1}}]}
        return RawResult("anilist", "schedule", {"data": {"Page": data}}, NOW)

    client = AsyncMock()
    client.request_json.side_effect = [page(1), page(2)]
    rows, _ = await calendar(client, NOW)
    assert [r["id"] for r in rows] == [1, 2]
    variables = client.request_json.call_args.kwargs["json_body"]["variables"]
    assert variables["page"] == 2
    assert variables["end"] == int((NOW + timedelta(days=31)).timestamp())
