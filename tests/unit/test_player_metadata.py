from io import BytesIO

import httpx
import pytest
from PIL import Image

from app.domain.models import Anime
from app.domain.posters import best_poster
from app.ingestion.adapters.embeds import provider
from app.ingestion.adapters.player_metadata import aksor, anilib, cdnvideohub
from app.workers.poster_sizes import dimensions


async def test_anilib_scope_and_episode():
    def respond(req):
        assert req.url.host == "api.cdnlibs.org"
        assert req.headers["Authorization"] == "Bearer test"
        data = {
            "/api/anime": [dict(name="Naruto", releaseDate="2002-10-03", slug_url="11--naruto")],
            "/api/episodes": [dict(number="1", id=455)],
            "/api/episodes/455": dict(
                players=[
                    dict(
                        player="Animelib",
                        team=dict(name="Dub", id=15),
                        video_domain="secondary_1",
                        video=dict(quality=[dict(href="/uploads/test.mp4", quality=1080)]),
                    )
                ]
            ),
        }
        return httpx.Response(200, json={"data": data[req.url.path]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
        anime = Anime(title_en="Naruto", year=2002)
        assert not await anilib(c, anime, 2, 1, "test")
        [(name, stream)] = await anilib(c, anime, 1, 1, "Bearer test")
        assert (name, stream.quality, stream.url) == ("Dub", 1080, "https://video2.cdnlibs.org/uploads/test.mp4")
        assert "Authorization" not in stream.headers


@pytest.mark.parametrize("path", ["123/AniDUB/1/3", "123/1/3?dubbing=AniDUB"])
async def test_cvh_studio_match(path):
    url = "https://animego.me/cdn-iframe/" + path
    assert provider(url) == "cdnvideohub"

    def respond(req):
        if req.url.host == "animego.me":
            return httpx.Response(
                200,
                text='<video-player data-publisher-id="747" data-aggregator="mali" data-title-id="123"></video-player>',
            )
        if req.url.path.endswith("playlist"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        dict(episode=3, season=1, voiceStudio=s, vkId=i) for i, s in enumerate(["Other", "AniDUB"])
                    ]
                },
            )
        assert req.url.path.endswith("/video/1")
        return httpx.Response(
            200,
            json={"sources": {"mpegFullHdUrl": "https://example.org/x.mp4", "hlsUrl": "https://example.org/x.m3u8"}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
        assert [(s.kind, s.quality) for s in await cdnvideohub(c, url)] == [("mp4", 1080), ("hls", None)]


async def test_aksor():
    def respond(req):
        assert req.url.path == "/api/video/abc"
        return httpx.Response(200, json={"qualities": {"q720": None, "q1080": "https://example.org/video.mp4"}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
        url = "https://player.aksor.tv/video/abc"
        assert provider(url) == "aksor"
        assert (await aksor(c, url))[0].quality == 1080


async def test_dimensions():
    buf = BytesIO()
    Image.new("RGB", (640, 900)).save(buf, format="JPEG")

    def respond(req):
        assert req.url.host == "shikimori.io"
        return httpx.Response(200, content=buf.getvalue())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as c:
        assert await dimensions(c, "https://shikimori.io/test.jpg") == [640, 900]
        assert await dimensions(c, "https://other.example/test.jpg") is None
    info = dict(
        posters_by_source=dict(anilist="small", shikimori_hd="big"),
        poster_sizes=dict(small=[220, 330], big=[640, 900], wide=[1280, 720]),
    )
    assert best_poster(info, "wide") == "big"
