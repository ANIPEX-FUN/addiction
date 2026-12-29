from sqlalchemy import delete, select, update

from app.domain.models import Anime, AnimeExternalId, AnimeTitle, Job, SourceState
from app.ingestion.discovery import merge_result, normalize


async def test_search_alias_index_and_pages(app, client):
    async with app.state.session_factory.begin() as s:
        a = Anime(title_ru="Ван Пис", title_en="One Piece")
        s.add(a)
        await s.flush()
        aid = a.id
        s.add(AnimeTitle(anime_id=aid, title="Большой куш"))
        s.add_all([Anime(title_en=f"One Piece Movie {i}") for i in range(105)])

    async def search(q, offset=0):
        response = await client.get("/api/v2/search", params={"q": q, "limit": 100, "offset": offset})
        assert response.status_code == 200
        return response.json()

    for q in ("Ванпис", "van pis", "ONE-PIECE", "Большой куш", "One Pice"):
        assert (await search(q))["items"][0]["id"] == aid
    first, second = await search("one piece"), await search("one piece", 100)
    assert first["total"] == second["total"] == 106
    assert len({row["id"] for row in first["items"] + second["items"]}) == 106
    async with app.state.session_factory.begin() as s:
        await s.execute(update(Anime).where(Anime.id == aid).values(title_ru="Шаман"))
        await s.execute(delete(AnimeTitle).where(AnimeTitle.anime_id == aid))
    assert (await search("Shaman"))["items"][0]["id"] == aid
    assert not (await search("Большой-куш"))["items"]


async def test_search_merges_only_unambiguous_same_year(app, client):
    async with app.state.session_factory.begin() as session:
        for source, year in (("animego", 2020), ("shikimori", 2020), ("animego", 2022)):
            anime = Anime(title_en="Unique Adventure", year=year)
            session.add(anime)
            await session.flush()
            session.add(AnimeExternalId(anime_id=anime.id, source=source, external_id=str(year)))
    data = (await client.get("/api/v2/search", params={"q": "unique adventure", "limit": 1})).json()
    assert data["total"] == 2
    filtered = (await client.get("/api/v2/search", params={"q": "unique adventure", "source": "animego"})).json()
    assert filtered["total"] == 2


async def test_discover_and_merge(app, client):
    async with app.state.session_factory.begin() as s:
        s.add_all([SourceState(source=x) for x in ("anixart", "dreamcast", "anilist", "jikan")])
    r = await client.get("/api/v2/search", params={"q": "Unknown release"})
    assert r.json()["meta"]["refresh_queued"]
    async with app.state.session_factory.begin() as s:
        assert set(await s.scalars(select(Job.source).where(Job.kind == "remote_search"))) == {
            "anixart",
            "dreamcast",
            "anilist",
            "jikan",
            "aniliberty",
            "shikimori",
            "animego",
        }
        await merge_result(
            s, normalize("anilist", dict(id=123, idMal=4, title={"romaji": "Sky Blue"}, startDate={"year": 2024}))
        )
        await merge_result(
            s, normalize("anixart", dict(id=7, title_original="Sky Blue", title_ru="Голубое небо", year=2024))
        )
        await merge_result(s, normalize("jikan", dict(mal_id=4, title="Sky Blue", year=2024)))
        await merge_result(
            s, normalize("dreamcast", dict(id=8, original="Sky Blue", russian="Синее небо", dateissue="2024"))
        )
        await merge_result(s, normalize("anilib", dict(id=12, eng_name="Sky Blue", releaseDate="2024-01-01")))
        assert len((await s.scalars(select(Anime))).all()) == 1
    result = (await client.get("/api/v2/search", params={"q": "Синее небо"})).json()
    assert result["total"] == 1
    assert {ref["source"] for ref in result["items"][0]["external_ids"]} == {
        "anilib",
        "mal",
        "jikan",
        "anilist",
        "anixart",
        "dreamcast",
    }


async def test_catalog_rank(app):
    from app.domain.repositories import catalog_anime
    from app.ingestion.mirror import merge_info

    async with app.state.session_factory.begin() as session:
        for title, status, score, votes in (
            ("announcement", "anons", 10, 500000),
            ("future", "ongoing", 10, 500000),
            ("small", "released", 10, 10),
            ("established", "ongoing", 8.9, 4000),
            ("large", "released", 8.8, 50000),
            ("unknown", "released", 10, None),
        ):
            anime = Anime(title_en=title, status=status, year=9999 if title == "future" else 2020)
            session.add(anime)
            await session.flush()
            await merge_info(session, anime.id, {"score_mal": score, "votes_mal": votes})
        for sort in ("score", "popular"):
            rows, total = await catalog_anime(session, sort=sort, limit=3)
            assert total == 6
            assert [a.title_en for a in rows] == ["large", "established", "small"]
            assert float(rows[0].score) == 8.8
            rows, total = await catalog_anime(session, sort=sort, status="anons")
            assert total == 1 and rows[0].title_en == "announcement"
