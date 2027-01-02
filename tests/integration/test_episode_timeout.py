import grpc
from sqlalchemy import text

from app.application import anime
from app.domain.models import Anime, Episode
from app.generated import api_pb2 as pb
from app.generated import api_pb2_grpc as rpc


async def test_stream_timeout_preserves_episode_restrictions(make_client, seeded, monkeypatch):
    app, _ = await make_client(grpc_bind="127.0.0.1:0")
    async with app.state.session_factory.begin() as session:
        title = await session.get(Anime, seeded["anime1"])
        title.info = {"is_blocked_by_geo": True}
        episode = await session.get(Episode, seeded["ep1"])
        episode.info = {"is_blocked_by_copyrights": True}

    async def slow_streams(session, *args):
        await session.execute(text("SET LOCAL statement_timeout = '10ms'"))
        await session.execute(text("SELECT pg_sleep(0.2)"))

    async with grpc.aio.insecure_channel(f"127.0.0.1:{app.state.grpc_port}") as channel:
        read = rpc.AnimeServiceStub(channel).ListEpisodes
        request = pb.ListEpisodesRequest(anime_id=seeded["anime1"], season=1)
        with monkeypatch.context() as patch:
            patch.setattr(anime, "episode_items", slow_streams)
            items = (await read(request)).data.items
            assert [e.number for e in items] == [1, 2, 3]
            assert items[0].is_blocked_by_copyrights and items[1].is_blocked_by_geo
            assert not items[0].available_translations
        assert (await read(request)).data.items[0].available_translations
