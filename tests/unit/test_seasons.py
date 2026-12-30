from datetime import UTC, datetime
from unittest.mock import AsyncMock

import pytest

from app.ingestion.contracts import InvalidPayloadError, RawResult
from app.ingestion.identity import prepare, same_season_release
from app.ingestion.seasons import fetch_season


def test_season_match_needs_supporting_metadata_and_compatible_ids():
    def release(ref, **changes):
        fields = dict(title_en="New", year=2027, season="winter", kind="tv", refs=[ref], episodes_total=5)
        return prepare({**fields, **changes})

    a = release("anilist=12")
    assert same_season_release(a, release("shikimori=18"))
    assert not same_season_release(a, release("shikimori=18", episodes_total=None))
    assert not same_season_release(a, release("shikimori=18", season="spring"))
    assert not same_season_release(a, release("anilist=14"))
    a["premiere_iso"] = "2027-01-10"
    assert not same_season_release(a, release("mal=14", premiere_iso="2027-01-11"))
    assert same_season_release(a, release("mal=14", premiere_iso="2027-01-10", episodes_total=None))


@pytest.mark.parametrize("source", ["anilist", "jikan"])
async def test_season_pages(source):
    def page(i, more=True):
        if source == "jikan":
            data = {"data": [{"mal_id": i}], "pagination": {"has_next_page": more}}
        else:
            data = {"data": {"Page": {"media": [{"id": i}], "pageInfo": {"hasNextPage": more}}}}
        return RawResult(source, "season.list", data, datetime.now(UTC))

    client = AsyncMock()
    client.request_json.side_effect = [page(1), page(2), page(3, False)]
    rows, _ = await fetch_season(client, source, 2027, "autumn")
    assert len(rows) == 3
    call = client.request_json.call_args
    if source == "anilist":
        assert call.kwargs["json_body"]["variables"] == {"year": 2027, "season": "FALL", "page": 3}
    else:
        assert call.args[1] == "/v4/seasons/2027/fall"
        assert call.kwargs["params"]["page"] == 3
    client.request_json.side_effect = [page(1), page(1)]
    with pytest.raises(InvalidPayloadError):
        await fetch_season(client, source, 2027, "winter")
