from app.workers.deduplicate import candidates


def row(i, ref, **changes):
    return dict(
        {
            "id": i,
            "title_ru": "Боруто",
            "title_en": "Boruto",
            "kind": "tv",
            "year": 2017,
            "episodes_total": 293,
            "refs": [ref],
        },
        **changes,
    )


def test_all_three_must_agree():
    rows = [row(1, "animego=series"), row(2, "anilist=97938"), row(3, "shikimori=34566")]
    assert [(a, b) for a, b, _ in candidates(rows)] == [(3, 1), (3, 2)]
    rows[1]["refs"] = ["shikimori=99"]
    assert not list(candidates(rows))


def test_conflicting_releases_and_incomplete_metadata():
    base = row(1, "shikimori=20", premiere_iso="2017-04-05")
    for change in (
        dict(kind="movie"),
        dict(year=2018),
        dict(episodes_total=12),
        dict(premiere_iso="2017-04-06"),
        dict(title_ru=None, title_en="Other"),
        dict(refs=["mal=20", "mal=21"]),
    ):
        assert not list(candidates([base, row(2, "mal=20", **change)]))
    assert not list(candidates([base, row(2, "anilist=20", episodes_total=None)]))


def test_midnight_offset_requires_three_titles_and_cross_id():
    a = row(1, "mal=20", title_jp="Japanese", premiere_iso="2017-04-05")
    b = row(2, "shikimori=20", title_jp="Japanese", premiere_iso="2017-04-06")
    assert len(list(candidates([a, b]))) == 1
    b["premiere_iso"] = "2017-04-07"
    assert not list(candidates([a, b]))


def test_animego_preview_needs_two_titles_and_compatible_announcement():
    main = row(2, "shikimori=20", status="anons", title_en="Romaji", aliases=["Boruto"], episodes_total=13)
    preview = row(1, "animego=series", status="anons", episodes_total=1)
    assert [(a, b) for a, b, _ in candidates([main, preview])] == [(2, 1)]
    assert list(candidates([preview, dict(main, episodes_total=None)]))
    for change in (dict(status="released"), dict(aliases=[]), dict(kind="movie"), dict(year=2018)):
        assert not list(candidates([preview, {**main, **change}]))
    assert not list(candidates([dict(preview, premiere_iso="2017-04-04"), dict(main, premiere_iso="2017-04-06")]))
