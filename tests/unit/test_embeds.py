import httpx
import pytest

from app.ingestion.adapters.embeds import KodikClient, expand, provider


async def test_kodik_episode_metadata_only():
    url = "https://kodikplayer.com/seria/123/abc/720p"
    calls = []

    def page(req):
        calls.append((req.method, req.url.path))
        if req.url.path == "/seria/123/abc/720p":
            return httpx.Response(200, text="""
                urlParams = '{"d":"a","d_sign":"b","pd":"c","pd_sign":"d","ref_sign":"e"}';
                v.type="seria"; v.hash="abc"; v.id="123";
                <script src="/assets/js/app.player_single.test.js"></script>
            """)
        if req.url.path == "/assets/js/app.player_single.test.js":
            return httpx.Response(200, text='url: atob("L2Z0b3I=")')
        return httpx.Response(200, json={"links": {"720": [{"src": "//cdn.example/video.mp4:hls:manifest.m3u8"}]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(page)) as client:
        stream, = await expand(client, url)
        assert (stream.kind.value, stream.quality) == ("hls", 720)
        assert stream.headers["Referer"] == "https://kodikplayer.com/"
        adapter = KodikClient(client, url)
        with pytest.raises(ValueError):
            await adapter.get("https://other.example/assets/js/app.player.js")
        with pytest.raises(ValueError):
            await adapter.post("https://other.example/ftor", data={}, headers={})
    assert calls == [
        ("GET", "/seria/123/abc/720p"), ("GET", "/assets/js/app.player_single.test.js"), ("POST", "/ftor")
    ]
    assert provider("https://kodikplayer.com/serial/123/abc/720p") is None


@pytest.mark.parametrize(
    ("url", "html", "kind", "referer"),
    [
        (
            "https://video.sibnet.ru/shell.php?videoid=1",
            'player.src([{src: "/v/test/1.mp4", type: "video/mp4"}]);',
            "mp4",
            "https://video.sibnet.ru/",
        ),
        (
            "https://aser.pro/vod/1",
            r'var init = ("https:\/\/a1.aser.pro\/content\/stream\/test\/index.m3u8"); vodReady(function(vodUrl){new Playerjs({file: vodUrl, id: "id"})});',
            "hls",
            "https://aser.pro/",
        ),
        (
            "https://vk.com/video_ext.php?oid=-1&id=2",
            'window.cur={"apiPrefetchCache":[{"method":"video.get","response":{"items":[{"files":{"mp4_720":"https://vk.example.org/movie.mp4"}}]}}]};',
            "mp4",
            "https://vk.com/",
        ),
        (
            "https://sovetromantica.com/embed/episode_1073_1-dubbed",
            'var player = new Playerjs({"id":"player","file":"https://cdn.example.org/episode_1.m3u8"});',
            "hls",
            "https://sovetromantica.com/",
        ),
    ],
)
async def test_player_pages(url, html, kind, referer):
    requests = []

    def page(req):
        requests.append(str(req.url))
        return httpx.Response(200, text=html)

    async with httpx.AsyncClient(transport=httpx.MockTransport(page)) as client:
        streams = await expand(client, url)
    assert requests == [url]
    assert streams[0].kind.value == kind
    assert streams[0].headers["Referer"] == referer


def test_accepted_embeds():
    assert provider("https://aser.pro/vod/11") == "animedia"
    assert provider("https://example.org/vod/11") is None
    assert provider("https://aser.pro/content/stream/a.m3u8") is None


@pytest.mark.parametrize(
    ("info", "expected"),
    [
        ({"kinopoisk_id": "749374", "imdb_id": "tt2560140"}, {"kp": "749374"}),
        ({"imdb_id": "tt2560140"}, {"imdb": "tt2560140"}),
        ({"shikimori_id": "16498"}, {"name": "Example"}),
    ],
)
async def test_alloha_lookup(info, expected):
    from app.domain.models import Anime
    from app.ingestion.adapters.players import alloha

    def respond(request):
        assert dict(request.url.params) == {"token": "example", **expected}
        return httpx.Response(
            200,
            json={
                "data": {
                    "name": "Example",
                    "year": 2013,
                    "id_kp": 749374,
                    "id_imdb": "tt2560140",
                    "seasons": {
                        "1": {
                            "episodes": {
                                "1": {"translation": {"10": {"iframe": "//example.org/10", "translation": "Dub"}}}
                            }
                        }
                    },
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        rows = await alloha(client, Anime(info=info, title_ru="Example", year=2013), 1, 1, "example")
        assert rows[0][1].translation == "10"


def test_kodik_episode_direct_media():
    from app.ingestion.adapters.kodik import normalize

    episode = {
        "link": "//player.invalid/embed/1",
        "streams": [
            {
                "kind": "mp4",
                "quality": 720,
                "url": "https://cdn.invalid/file.mp4",
                "expires_at": "2030-01-01T12:00:00Z",
            },
            {"kind": "hls", "url": "https://cdn.invalid/master.m3u8"},
            {"kind": "dash", "url": "https://cdn.invalid/master.mpd"},
            {"kind": "mp4", "url": "https://cdn.invalid/hidden.mp4", "headers": {"Authorization": "secret"}},
            {"kind": "mp4", "url": "https://cdn.invalid/bad.mp4", "expires_at": "invalid"},
        ],
    }
    item = {
        "id": "test",
        "title": "Example",
        "translation": {"id": 59},
        "seasons": {"2": {"episodes": {"1": episode, "2": "//player.invalid/embed/2"}}},
    }
    (bundle,) = normalize({"results": [item]}, detail=True)
    assert [(s.number, s.kind) for s in bundle.streams] == [
        (1, "embed"),
        (1, "mp4"),
        (1, "hls"),
        (1, "dash"),
        (2, "embed"),
    ]
    assert all(s.translation == "59" and s.season == 2 for s in bundle.streams)
    assert bundle.streams[1].quality == 720 and bundle.streams[1].expires_at.year == 2030


async def test_aniboom_metadata():
    url = "https://aniboom.one/embed/abc?episode=2&translation=59"
    html = '<video data-parameters="{&quot;hls&quot;:{&quot;src&quot;:&quot;https://cdn.invalid/master.m3u8&quot;}}">'
    async with httpx.AsyncClient(transport=httpx.MockTransport(lambda req: httpx.Response(200, text=html))) as client:
        assert provider(url) == "aniboom"
        assert await expand(client, url) == []
        assert (await expand(client, url, origin="https://anipex.fun"))[0].kind.value == "hls"
