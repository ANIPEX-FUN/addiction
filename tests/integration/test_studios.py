from io import BytesIO

import httpx
from PIL import Image
from sqlalchemy import update

from app.domain.models import Anime, Studio
from app.workers.studios import refresh_one

BASE = "/api/v2/studios"


async def test_credits(app, client, seeded):
    async with app.state.session_factory.begin() as session:
        session.add(Anime(title_ru="Joint", kind="movie", studios=[" MADHOUSE ", "Studio X", "Madhouse"]))
        session.add(Anime(title_ru="Another", studios=["Studio-X"]))
    directory = (await client.get(BASE, params={"q": "madHOUSE"})).json()
    assert directory["total"] == 1
    assert directory["items"][0]["anime_count"] == 2
    assert directory["items"][0]["slug"] == "madhouse"
    assert directory["items"][0]["logo"] is None
    assert (await client.get("/api/v2/catalog?studio=Madhouse")).json()["total"] == 2
    slugs = {s["slug"] for s in (await client.get(BASE)).json()["items"]}
    assert "studio-x" in slugs and any(s.startswith("studio-x-") for s in slugs)
    path = BASE + "/madhouse/anime"
    data = (await client.get(path + "?sort=score&limit=1&page=2")).json()
    assert data["total"] == 2 and data["items"][0]["title_ru"] == "Joint"
    data = (await client.get(path + "?exclusive=true")).json()
    assert data["total"] == 1 and data["items"][0]["id"] == seeded["anime1"]
    assert (await client.get(path + "?types=movie")).json()["total"] == 1
    assert (await client.get(path + "?genres=drama&status=finished&types=tv")).json()["total"] == 1
    assert (await client.get(path + "?year_from=2025&year_to=2020")).status_code == 400
    assert (await client.get(BASE + "/missing/anime")).status_code == 404
    assert (await client.get(BASE + "/madhouse/logo")).status_code == 404
    async with app.state.session_factory.begin() as session:
        await session.execute(update(Anime).where(Anime.id == seeded["anime1"]).values(studios=["New"]))
    assert (await client.get(path + "?exclusive=true")).json()["total"] == 0
    assert (await client.get(BASE + "/new")).json()["anime_count"] == 1


async def test_enrichment(app, client):
    factory = app.state.session_factory
    async with factory.begin() as session:
        session.add(Anime(title_ru="Example", studios=["MAPPA"]))
    image = BytesIO()
    Image.new("RGB", (20, 20)).save(image, "PNG")

    def respond(req):
        if req.url.path == "/v4/producers":
            return httpx.Response(200, json={"data": [{"mal_id": 569, "titles": [{"title": "MAPPA"}]}]})
        if req.url.path == "/v4/producers/569/full":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "mal_id": 569,
                        "about": "Studio",
                        "established": "2011-06-14T00:00:00Z",
                        "images": {"jpg": {"image_url": "https://cdn.myanimelist.net/logo.png"}},
                        "external": [{"name": "Official Site", "url": "https://example.org"}],
                    }
                },
            )
        if req.url.path == "/translate":
            return httpx.Response(200, json={"translatedText": "Студия"})
        assert req.url.path == "/logo.png"
        return httpx.Response(200, content=image.getvalue())

    settings = app.state.settings.model_copy(update={"studio_translate_url": "https://example.org/translate"})
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await refresh_one(factory, http, settings)
        assert not await refresh_one(factory, http, settings)
    result = (await client.get(BASE + "/mappa")).json()
    assert result["mal_id"] == 569 and result["description"] == "Студия"
    assert result["established"] == "2011-06-14" and result["website"] == "https://example.org"
    logo = await client.get(result["logo"])
    assert Image.open(BytesIO(logo.content)).format == "WEBP"
    async with factory.begin() as session:
        await session.execute(update(Studio).values(description_ru=None))
    assert (await client.get(BASE + "/mappa")).json()["description"] == "Studio"


async def test_ambiguous_producer_keeps_local_credits(app, client):
    factory = app.state.session_factory
    async with factory.begin() as session:
        session.add(Anime(title_ru="Example", studios=["Example"]))

    def respond(req):
        assert req.url.path == "/v4/producers"
        return httpx.Response(200, json={"data": [{"mal_id": i, "titles": [{"title": "Example"}]} for i in (1, 2)]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await refresh_one(factory, http, app.state.settings)
    result = (await client.get(BASE + "/example")).json()
    assert result["mal_id"] is None and result["anime_count"] == 1


async def test_studio_fallback(app, client):
    factory = app.state.session_factory
    async with factory.begin() as session:
        session.add(Anime(title_ru="Example", studios=["MAPPA"]))

    def respond(req):
        if req.url.host == "api.jikan.moe":
            raise httpx.ConnectTimeout("timeout")
        if req.url.host == "shikimori.io":
            return httpx.Response(200, json=[{"id": 569, "name": "MAPPA"}])
        assert req.url.path == "/anime/producer/569"
        return httpx.Response(
            200,
            text="""<h1 class="title-name">MAPPA</h1>
            <div class="spaceit_pad"><span class="dark_text">Established:</span> Jun 14, 2011</div>
            <div class="spaceit_pad"><span class="dark_text">Member Favorites:</span> 100</div>
            <div class="spaceit_pad"><span>Test studio</span></div>""",
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        assert await refresh_one(factory, http, app.state.settings)
    result = (await client.get(BASE + "/mappa")).json()
    assert result["description"] == "Test studio" and result["established"] == "2011-06-14"
