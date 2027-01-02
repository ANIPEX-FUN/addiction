import grpc
import httpx

from app.domain.freshness import utcnow
from app.domain.models import AnimeExternalId, AnimeSection, Job
from app.generated import api_pb2 as pb
from app.generated import api_pb2_grpc as rpc
from app.workers.handlers import register_default_handlers
from app.workers.registry import WorkerContext, handlers_for


async def test_subtitles(make_client, seeded):
    app, http = await make_client(grpc_bind="127.0.0.1:0", rest_enabled=True)
    state = app.state
    anime_id = seeded["anime1"]
    path = f"/api/v2/anime/{anime_id}/episodes/1/subtitles"
    assert (await http.get(path)).json()["items"] == []
    async with state.session_factory.begin() as session:
        session.add(AnimeExternalId(anime_id=anime_id, source="mal", id_type="id", external_id="52991"))
        session.add(
            AnimeSection(
                anime_id=anime_id, section="anime365:1", data={"mal_id": 52991, "items": []}, fetched_at=utcnow()
            )
        )
    first = await http.get(path)
    assert first.status_code == 202
    async with state.session_factory() as session:
        job = await session.get(Job, first.json()["meta"]["job_id"])
        assert job.kind == "sync_subtitles" and job.source == "links"

    def respond(request):
        episode = dict(id=32, seriesId=15, episodeInt=1, episodeType="tv", isActive=1)
        if request.url.path == "/api/series":
            assert request.url.params["myAnimeListId"] == "52991"
            rows = [dict(episode, id=99, episodeType="preview"), episode]
            return httpx.Response(200, json={"data": [dict(id=15, myAnimeListId=52991, episodes=rows)]})
        if request.url.path.startswith("/translations/vtt/"):
            uid = int(request.url.path.split("/")[-1])
            if uid == 42:
                return httpx.Response(200, text="WEBVTT\n\n00:00.000 --> 00:01.000\nПривет")
            if uid == 46:
                return httpx.Response(404)
            if uid == 47:
                return httpx.Response(200, text="<html>Error</html>")
            raise AssertionError(uid)
        assert request.url.path == "/api/episodes/32"
        ru = dict(id=42, episodeId=32, seriesId=15, type="subRu", isActive=1, authorsSummary="Studio", duration=1440)
        rows = [ru, ru, dict(ru, id=43, type="subEn"), dict(ru, id=44, isActive=0), dict(ru, id=45, episodeId=99)]
        rows.extend([dict(ru, id=46), dict(ru, id=47)])
        return httpx.Response(200, json={"data": dict(episode, translations=rows)})

    register_default_handlers()
    context = WorkerContext(
        state.settings,
        "links",
        "test",
        state.session_factory.kw["bind"],
        state.session_factory,
        httpx.MockTransport(respond),
    )
    async with grpc.aio.insecure_channel(f"127.0.0.1:{state.grpc_port}") as channel:
        read = rpc.PlaybackServiceStub(channel).ListSubtitles
        request = pb.ListSubtitlesRequest(anime_id=anime_id, number=1)
        assert (await read(request)).pending.job_id == job.id
        await handlers_for("links")[job.kind](context, job)
        tracks = (await read(request)).data.items
        assert len(tracks) == 1 and tracks[0].language == "ru" and tracks[0].duration_seconds == 1440
        assert tracks[0].url == "https://smotret-anime.co/translations/vtt/42"
        assert (await http.get(path)).json()["items"][0]["url"] == tracks[0].url
