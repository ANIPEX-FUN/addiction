from datetime import UTC, datetime, timedelta

from app.domain.models import Anime, ScheduleEntry
from app.domain.schedule import resolve
from app.ingestion.anilist_identity import choose, title_key

MEDIA = dict(
    id=123,
    title={"romaji": "Example Season 4"},
    format="TV_SHORT",
    startDate=dict(year=2026, month=4, day=1),
    synonyms=["Alternative"],
)
ROW = dict(
    id=10,
    title_ru=None,
    title_en="Example 4th Season",
    title_jp=None,
    aliases=[],
    ids={},
    kind="tv",
    episodes_total=None,
    premiere_iso="2026-04-01",
)


def test_season_and_alias_matching():
    assert title_key("Example Season 4") != title_key("Example 3rd Season")
    assert choose(MEDIA, [ROW]) == [ROW]
    assert choose(MEDIA, [dict(ROW, title_en="Other", aliases=["Alternative"])])
    assert choose(MEDIA, [dict(ROW, premiere_iso=None)]) is None
    assert choose(MEDIA, [dict(ROW, premiere_iso=None, aliases=["Alternative"])])
    assert len(choose(MEDIA, [ROW, dict(ROW, id=11)])) == 2


def test_no_cross_season_or_conflicting_identity():
    related = dict(MEDIA, relations={"edges": [dict(relationType="PREQUEL", node={"id": 22})]})
    assert not choose(related, [dict(ROW, ids={"anilist": {"22"}})])
    assert not choose(MEDIA, [dict(ROW, kind="movie")])
    assert not choose(MEDIA, [dict(ROW, premiere_iso="2026-04-02")])
    assert not choose(dict(MEDIA, idMal=20), [dict(ROW, ids={"mal": {"21"}})])


def test_one_broadcast_across_cards_without_merging_ambiguous_titles():
    now = datetime(2026, 12, 30, tzinfo=UTC)
    end = now + timedelta(days=7)

    def make(i, source, episode=1, year=2026):
        entry = ScheduleEntry(id=i, source=source, anime_id=i, episode_number=episode, air_at=end, updated_at=now)
        return entry, Anime(id=i, title_ru="Example", year=year, kind="tv")

    rows = [make(1, "animego"), make(2, "anilist")]
    assert resolve(rows, now, end)[0].sources == ["anilist", "animego"]
    assert len(resolve(rows, now, end, anchored={1})) == 2
    assert len(resolve(rows + [make(3, "shikimori")], now, end)) == 3
    assert len(resolve(rows + [make(4, "aniliberty")], now, end)) == 2
    assert len(resolve([rows[0], make(3, "anilist", episode=2)], now, end)) == 2
    assert len(resolve([rows[0], make(3, "anilist", year=2025)], now, end)) == 2
