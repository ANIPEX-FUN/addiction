from datetime import timedelta

from app.domain.freshness import utcnow
from app.domain.models import Anime
from app.ingestion.adapters.aniliberty import normalize_release
from app.ingestion.mirror import upsert_anime_bundle
from app.ingestion.profiles import save_profile


async def test_airing_priority_and_future_pagination(app, client):
    today = utcnow().date()
    future = today.year + 1
    raw = dict(id=11, name={"main": "Show"}, year=future, is_ongoing=False, is_in_production=False, episodes=[])
    bundle = normalize_release(raw)
    assert bundle.anime.fields["status"] == "anons"
    async with app.state.session_factory.begin() as s:
        aid = await upsert_anime_bundle(s, bundle)
        await save_profile(
            s, aid, "shikimori", {"aired_on": today.isoformat(), "year": today.year, "status": "ongoing"}
        )
        await upsert_anime_bundle(s, bundle)
        await save_profile(s, aid, "anilist", {"status": "released", "year": future})
        row = await s.get(Anime, aid)
        assert (row.status, row.year) == ("ongoing", today.year)
        s.add_all([Anime(title_en="Bad", year=future, status="released") for _ in range(60)])
        s.add(
            Anime(
                title_en="Future premiere",
                year=today.year,
                status="released",
                info={"aired_on": (today + timedelta(days=1)).isoformat()},
            )
        )
        s.add(
            Anime(title_en="Future finale", year=today.year, status="released", released_on=today + timedelta(days=1))
        )
        s.add(Anime(title_en="Good", year=2020, status="released"))
    result = (await client.get("/api/v2/catalog?status=released&sort=year&limit=60")).json()
    assert result["total"] == 1
    assert result["items"][0]["title_en"] == "Good"


async def test_future_shiki_and_ongoing_finale(app):
    today = utcnow().date()
    async with app.state.session_factory.begin() as s:
        anime = Anime(title_en="Example", status="released")
        s.add(anime)
        await s.flush()
        await save_profile(
            s, anime.id, "anilist", {"status": "released", "aired_on": (today + timedelta(days=2)).isoformat()}
        )
        assert anime.status == "anons"
        await save_profile(
            s,
            anime.id,
            "shikimori",
            {
                "status": "released",
                "aired_on": today.isoformat(),
                "released_on": (today + timedelta(days=30)).isoformat(),
            },
        )
        assert anime.status == "ongoing"


async def test_repair_dry_run_and_repeat(app):
    from app.domain.models import AnimeSection
    from app.workers.repair_airing import repair

    factory = app.state.session_factory
    now = utcnow()
    async with factory.begin() as s:
        a = Anime(title_en="December", year=now.year + 1, status="released")
        s.add(a)
        await s.flush()
        aid = a.id
        for source, data in [
            ("aniliberty", {"year": now.year + 1, "status": "released"}),
            ("shikimori", {"year": now.year, "aired_on": now.date().isoformat(), "status": "ongoing"}),
        ]:
            s.add(AnimeSection(anime_id=aid, section="profile:" + source, data=data, fetched_at=now))
    assert (await repair(factory))["status"] == 1
    async with factory() as s:
        assert (await s.get(Anime, aid)).status == "released"
    assert (await repair(factory, True))["year"] == 1
    assert await repair(factory, True) == {}
    async with factory() as s:
        a = await s.get(Anime, aid)
        assert (a.year, a.status) == (now.year, "ongoing")
        assert (await s.get(AnimeSection, (aid, "profile:aniliberty"))).data["status"] == "anons"
