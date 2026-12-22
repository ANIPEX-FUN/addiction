from decimal import Decimal

import pytest

from app.domain.ratings import anipex_score


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        ({}, None),
        ({"score_mal": 9, "votes_mal": 0}, None),
        ({"score_mal": 9, "score_shikimori": "8.01"}, Decimal("8.51")),
        ({"score_mal": 9, "votes_mal": 10, "score_anilist": 7}, Decimal("9.00")),
        ({"score_mal": 9, "votes_mal": 10, "score_anilist": 7, "votes_anilist": 30}, Decimal("7.50")),
        ({"score_mal": "NaN", "score_anilist": 11, "score_shikimori": "0"}, None),
    ],
)
def test_anipex_score(info, expected):
    assert anipex_score(info) == expected
