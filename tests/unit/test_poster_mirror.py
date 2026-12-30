import os
from io import BytesIO

import httpx
from PIL import Image

from app.core.config import get_settings
from app.domain.models import Anime
from app.domain.posters import public_poster
from app.domain.serializers import anime_detail, anime_list_item
from app.main import create_app
from app.workers.poster_mirror import cleanup, mirror_poster

URL = "https://s4.anilist.co/cover.jpg"


def picture(color="green", size=(1200, 1800)):
    image = BytesIO()
    Image.new("RGB", size, color).save(image, "PNG")
    return image.getvalue()


async def test_mirror_fallback_and_outage(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "poster_base_url", "https://api.example.org/")
    monkeypatch.setattr(settings, "poster_dir", str(tmp_path))
    assert public_poster(7, {}, URL) == "https://api.example.org/api/v2/posters/7/full.webp"
    calls = []

    def upstream(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx.Response(200, content=b"not a poster")
        if len(calls) == 2:
            return httpx.Response(200, content=picture())
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        measured = {"https://unknown.invalid/a": [800, 900], URL: [400, 600], URL + "2": [120, 180]}
        pair = await mirror_poster(client, tmp_path, measured, {})
        assert pair and calls == [URL, URL + "2"]
        assert await mirror_poster(client, tmp_path, measured, pair) is None
    info = {"poster_webp": pair}
    anime = Anime(id=7, info=info, poster_url=URL)
    item = anime_list_item(anime)
    url = public_poster(7, info, URL)
    assert url == item["poster_original_url"] == anime_detail(anime, [], [])["poster_url"]
    assert item["poster_url"] != url
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=create_app(settings))) as api:
        # Existing content-addressed links must remain usable during rollout.
        url = settings.poster_base_url + "api/v2/posters/" + pair["full"] + ".webp"
        for link, size in [(url, (1200, 1800)), (url.replace(pair["full"], pair["thumb"]), (300, 450))]:
            response = await api.get(link)
            assert response.status_code == 200
            assert response.headers["content-type"] == "image/webp"
            assert "immutable" in response.headers["cache-control"]
            assert Image.open(BytesIO(response.content)).size == size
        assert (await api.get(url.replace(pair["full"], "a" * 64))).status_code == 404
        assert (await api.get(url.replace(pair["full"], "invalid"))).status_code == 404
    monkeypatch.setattr(settings, "poster_base_url", "")
    assert public_poster(7, info, URL) == URL


async def test_conditional_and_repair(tmp_path):
    calls = []
    modified = "Mon, 01 Jan 2024 00:00:00 GMT"

    def upstream(request):
        calls.append(request)
        if len(calls) == 2:
            assert request.headers["If-None-Match"] == '"abc"'
            assert request.headers["If-Modified-Since"] == modified
            return httpx.Response(304)
        assert "If-None-Match" not in request.headers
        assert "If-Modified-Since" not in request.headers
        return httpx.Response(
            200, content=picture(size=(400, 600)), headers={"ETag": '"abc"', "Last-Modified": modified}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        measured = {URL: [400, 600]}
        pair = await mirror_poster(client, tmp_path, measured, {})
        assert await mirror_poster(client, tmp_path, measured, pair) == pair
        thumb = tmp_path / (pair["thumb"] + ".webp")
        thumb.unlink()
        assert await mirror_poster(client, tmp_path, measured, pair) == pair
        assert thumb.is_file()
        await mirror_poster(client, tmp_path, {URL + "2": [400, 600]}, pair)
        assert len(list(tmp_path.glob("*.webp"))) == 2


async def test_shared_files_and_delayed_cleanup(tmp_path):
    def upstream(request):
        return httpx.Response(200, content=picture("red" if str(request.url) == URL else "blue", (120, 180)))

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        first = await mirror_poster(client, tmp_path, {URL: [120, 180]}, {})
        second = await mirror_poster(client, tmp_path, {URL + "2": [120, 180]}, first)
    assert first["full"] == first["thumb"] != second["full"]
    old = tmp_path / (first["full"] + ".webp")
    live = tmp_path / (second["full"] + ".webp")
    cleanup(tmp_path, [(1, first, None), (2, second, None)])
    assert not list(tmp_path.glob("*.orphan"))
    cleanup(tmp_path, [(2, second, None)])
    assert old.exists() and live.exists()
    marker = next(tmp_path.glob("*.orphan"))
    os.utime(marker, (1, 1))
    cleanup(tmp_path, [(2, second, None)])
    assert not old.exists() and live.exists()


async def test_large_poster_keeps_original_resolution(tmp_path):
    source = BytesIO()
    size = (4000, 3100)
    Image.new("RGB", size, "green").save(source, "PNG", compress_level=0)
    assert source.tell() > 8 * 1024 * 1024

    def upstream(request):
        return httpx.Response(200, content=source.getvalue())

    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
        pair = await mirror_poster(client, tmp_path, {URL: size}, {})
    with Image.open(tmp_path / (pair["full"] + ".webp")) as full:
        assert full.size == size
