import asyncio
from io import BytesIO
from types import SimpleNamespace

import httpx
from PIL import Image

from app.core.config import get_settings
from app.core.poster_client import PosterClient
from app.domain.models import Anime
from app.domain.serializers import anime_list_item
from app.main import create_app
from app.workers.poster_mirror import cleanup_mirror
from app.workers.poster_service import PosterLoader, poster_listener


async def test_lazy_posters(make_settings, tmp_path, monkeypatch):
    base = "http://testserver"
    monkeypatch.setattr(get_settings(), "poster_base_url", base)
    app = create_app(make_settings(poster_base_url=base, poster_dir=str(tmp_path)))
    image = BytesIO()
    Image.new("RGB", (600, 900), "red").save(image, "JPEG")
    calls = []

    async def fetch(request):
        calls.append(request)
        await asyncio.sleep(0.03)
        if len(calls) > 1:
            assert request.headers["If-None-Match"] == '"first"'
            return httpx.Response(304 if len(calls) == 2 else 404)
        return httpx.Response(200, content=image.getvalue(), headers={"ETag": '"first"'})

    async with app.router.lifespan_context(app), httpx.AsyncClient(transport=httpx.MockTransport(fetch)) as client:
        factory = app.state.session_factory
        loader = PosterLoader(factory, client, tmp_path)

        await app.state.poster_client.aclose()
        state = SimpleNamespace(loader=loader, previews=None)
        async with poster_listener(state, "127.0.0.1:0") as port:
            app.state.poster_client = PosterClient(f"127.0.0.1:{port}")
            async with factory.begin() as session:
                anime = Anime(id=77, title_ru="Poster", poster_url="https://s4.anilist.co/poster.jpg")
                session.add(anime)
            item = anime_list_item(anime)
            assert not calls and not list(tmp_path.iterdir())
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base) as api:
                thumb, full = await asyncio.gather(api.get(item["poster_url"]), api.get(item["poster_original_url"]))
                assert len(calls) == 1
                assert Image.open(BytesIO(thumb.content)).size == (300, 450)
                assert Image.open(BytesIO(full.content)).size == (600, 900)
                assert (await api.get(item["poster_url"])).content == thumb.content
                assert len(calls) == 1
                for n in (2, 3):
                    async with factory.begin() as session:
                        anime = await session.get(Anime, 77)
                        anime.info = dict(anime.info, poster_webp_checked="2000")
                    assert (await api.get(item["poster_url"])).content == thumb.content
                    assert len(calls) == n
                assert (await api.get(item["poster_url"])).content == thumb.content
                assert len(calls) == 3
            await cleanup_mirror(factory, tmp_path)
            assert len(list(tmp_path.iterdir())) == 2
            async with factory.begin() as session:
                await session.delete(await session.get(Anime, 77))
            await cleanup_mirror(factory, tmp_path)
            assert len(list(tmp_path.glob("*.orphan"))) == 2
