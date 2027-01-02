import asyncio

import grpc
import pytest
from sqlalchemy import delete, update

from app.core.lru import PayloadLRU
from app.core.redis import Cache
from app.domain.models import Anime, AnimeExternalId
from app.generated import api_pb2 as pb
from app.generated import api_pb2_grpc as rpc


def test_weighted_eviction():
    cache = PayloadLRU("test", budget=9, capacity=3, item_limit=7)
    cache.put("a", b"123", 3)
    cache.put("b", b"123", 3)
    assert cache["a"]
    cache.put("c", b"1234", 4)
    assert "b" not in cache and cache.size == 7
    cache.put("c", b"12345678", 8)
    assert "c" not in cache and cache.size == 3
    cache.clear()
    assert cache.size == 0


async def test_revision_order_updates_and_deletes(make_client, seeded):
    app, _ = await make_client(grpc_bind="127.0.0.1:0", api_key="secret")
    first, second = seeded["anime1"], seeded["anime2"]
    async with grpc.aio.insecure_channel(f"127.0.0.1:{app.state.grpc_port}") as channel:
        stub = rpc.AnimeServiceStub(channel)

        async def read(*ids):
            response = await stub.BatchGetAnime(pb.BatchRequest(ids=ids), metadata=(("x-api-key", "secret"),))
            return response.data.items

        expected = await read(first, second)
        for _ in range(3):
            assert await read(first, second, first) == expected
        assert [row.id for row in await read(second, first)] == [second, first]
        async with app.state.session_factory.begin() as session:
            await session.execute(update(Anime).where(Anime.id == first).values(title_ru="New"))
        assert (await read(first, second))[0].title_ru == "New"
        async with app.state.session_factory.begin() as session:
            await session.execute(delete(AnimeExternalId).where(AnimeExternalId.anime_id == first))
        assert not (await read(first, second))[0].external_ids


async def test_replica_invalidation(app):
    primary = app.state.cache
    if not primary.enabled:
        pytest.skip("Redis disabled")
    replica = Cache(app.state.settings)
    key = "anime:rich:v2:123"
    replica.start_listener()
    try:
        async with asyncio.timeout(5):
            while not await primary._client.publish(primary._key("changed"), "[]"):
                await asyncio.sleep(0.01)
            await primary.set_json(key, {"id": 123}, 60)
            for _ in range(3):
                assert await replica.get_json(key) == {"id": 123}
            assert key in replica._hot
            await primary._client.delete(primary._key(key))
            await primary._client.publish(primary._key("changed"), "[123]")
            while key in replica._hot:
                await asyncio.sleep(0.01)
            assert await replica.get_json(key) is None
    finally:
        await replica.close()


async def test_next_preview_remains_background(tmp_path):
    from app.workers.previews import PreviewLoader

    loader = PreviewLoader(None, tmp_path, concurrency=0)
    loader.following[8] = 9
    for episode in (2, 8, 9):
        loader.request(episode, title=1)
    loader.request(8, playback=True)
    assert list(loader.urgent) == [8]
    assert list(loader.queues[1]) == [9, 2]


async def test_wire_hit_checks_auth_and_invalidation(make_client, seeded):
    app, _ = await make_client(grpc_bind="127.0.0.1:0", api_key="secret")
    cache = app.state.cache
    if not cache.enabled:
        pytest.skip("Redis disabled")
    anime_id = seeded["anime1"]
    auth = (("x-api-key", "secret"),)
    async with grpc.aio.insecure_channel(f"127.0.0.1:{app.state.grpc_port}") as channel:
        read = rpc.AnimeServiceStub(channel).GetAnime
        req = pb.GetAnimeRequest(anime_ref=str(anime_id))
        original = await read(req, metadata=auth)
        for _ in range(5):
            assert await read(req, metadata=auth) == original
        assert app.state.grpc_hot.size > 0
        with pytest.raises(grpc.aio.AioRpcError) as denied:
            await read(req)
        assert denied.value.code() == grpc.StatusCode.UNAUTHENTICATED
        key = f"anime:rich:v2:{anime_id}"
        payload = await cache.get_json(key)
        payload["item"]["title_ru"] = "Changed"
        await cache.set_json(key, payload, 60)
        assert (await read(req, metadata=auth)).data.item.title_ru == "Changed"


async def test_video_page_ignores_expired_envelope(app, client, seeded, monkeypatch):
    from app.application import catalog

    calls = 0
    original = catalog.catalog_anime

    async def count(*args, **kwargs):
        nonlocal calls
        calls += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(catalog, "catalog_anime", count)
    endpoint = "/api/v2/catalog?has_video=true"
    assert (await client.get(endpoint)).status_code == 200
    if not app.state.cache.enabled:
        return
    from types import SimpleNamespace

    monkeypatch.setattr(catalog, "time", SimpleNamespace(time=lambda: 1e12))
    assert (await client.get(endpoint)).status_code == 200
    assert calls == 2
