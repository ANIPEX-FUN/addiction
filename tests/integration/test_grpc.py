import grpc
import pytest
from grpc_health.v1 import health_pb2, health_pb2_grpc

from app.generated import api_pb2 as pb
from app.generated import api_pb2_grpc as rpc
from app.grpc_api.dispatch import operations


async def test_private_api(make_client, seeded):
    app, http = await make_client(grpc_bind="127.0.0.1:0", api_key="secret", rest_enabled=False)
    assert (await http.get("/api/v2/catalog")).status_code == 404
    async with grpc.aio.insecure_channel(f"127.0.0.1:{app.state.grpc_port}") as channel:
        status = await health_pb2_grpc.HealthStub(channel).Check(health_pb2.HealthCheckRequest())
        assert status.status == health_pb2.HealthCheckResponse.SERVING
        get = rpc.AnimeServiceStub(channel).GetAnime
        request = pb.GetAnimeRequest(anime_ref=str(seeded["anime1"]))
        with pytest.raises(grpc.aio.AioRpcError) as error:
            await get(request)
        assert error.value.code() == grpc.StatusCode.UNAUTHENTICATED
        auth = (("x-api-key", "secret"),)
        assert (await get(request, metadata=auth)).data.item.id == seeded["anime1"]
        with pytest.raises(grpc.aio.AioRpcError) as error:
            await get(pb.GetAnimeRequest(), metadata=auth)
        assert error.value.code() == grpc.StatusCode.INVALID_ARGUMENT
        with pytest.raises(grpc.aio.AioRpcError) as error:
            await rpc.AdminServiceStub(channel).Refresh(pb.AdminRefreshRequest(), metadata=auth)
        assert error.value.code() == grpc.StatusCode.UNIMPLEMENTED


async def test_contracts(make_client, seeded):
    app, http = await make_client(grpc_bind="127.0.0.1:0", grpc_admin=True, admin_api_key="secret")
    assert len(operations()) == 36
    async with grpc.aio.insecure_channel(f"127.0.0.1:{app.state.grpc_port}") as channel:
        values = dict(
            anime_ref=str(seeded["anime1"]),
            anime_id=seeded["anime1"],
            number=1,
            episode_number=1,
            q="Frieren",
            ids=[seeded["anime1"]],
            slug="unknown",
            external_id="52991",
            source="shikimori",
            kind="sync_anime",
            job_id=9999999,
            season_event=pb.SeasonEvent(season=1),
        )
        failures = []
        for name in operations():
            service, method = name.split(".")
            desc = pb.DESCRIPTOR.services_by_name[service].methods_by_name[method]
            request = getattr(pb, desc.input_type.name)(
                **{
                    k: v
                    for k, v in values.items()
                    if k in desc.input_type.fields_by_name
                    and (k != "kind" or service == "AdminService")
                    and (k != "source" or method in ("Refresh", "GetAnimeByExternalId"))
                }
            )
            call = getattr(getattr(rpc, service + "Stub")(channel), method)
            try:
                response = await call(request, timeout=5, metadata=(("x-admin-key", "secret"),))
                assert response.WhichOneof("result") in ("pending", "data")
            except grpc.aio.AioRpcError as exc:
                if exc.code() != grpc.StatusCode.NOT_FOUND or method not in (
                    "GetStudio",
                    "ListStudioAnime",
                    "GetJob",
                    "GetPlayer",
                    "SendEvent",
                ):
                    failures.append((name, exc.code(), exc.details()))
        assert not failures, failures
        jobs = rpc.JobServiceStub(channel)
        missing = await rpc.AnimeServiceStub(channel).GetAnimeByExternalId(
            pb.GetAnimeByExternalIdRequest(source="shikimori", external_id="99999")
        )
        assert missing.pending.job_id and missing.pending.retry_after_seconds == 2
        stream = jobs.WatchJob(pb.GetJobRequest(job_id=missing.pending.job_id), timeout=5)
        assert (await stream.read()).data.item.id == missing.pending.job_id
        stream.cancel()


async def test_transport_parity_and_limits(make_client, seeded):
    app, http = await make_client(grpc_bind="127.0.0.1:0", grpc_api_key="rpc", api_key="legacy")
    async with grpc.aio.insecure_channel(f"127.0.0.1:{app.state.grpc_port}") as channel:
        client = rpc.CatalogServiceStub(channel)
        auth = (("x-api-key", "rpc"),)
        req = pb.ListAnimeRequest(limit=2)
        old = (await http.get("/api/v2/catalog?limit=2", headers={"X-API-Key": "legacy"})).json()
        response = await client.ListAnime(req, metadata=auth, timeout=3)
        assert [row.id for row in response.data.items] == [row["id"] for row in old["items"]]
        assert response.data.total == old["total"]
        assert response.data.meta.freshness == old["meta"]["freshness"]
        with pytest.raises(grpc.aio.AioRpcError) as invalid:
            await client.ListAnime(pb.ListAnimeRequest(limit=0), metadata=auth)
        assert invalid.value.code() == grpc.StatusCode.INVALID_ARGUMENT
        with pytest.raises(grpc.aio.AioRpcError) as denied:
            await client.ListAnime(req, metadata=(("x-api-key", "legacy"),))
        assert denied.value.code() == grpc.StatusCode.UNAUTHENTICATED

        async def limited(address):
            return {}, 3

        app.state.quota.check = limited
        with pytest.raises(grpc.aio.AioRpcError) as limited_call:
            await client.ListAnime(req, metadata=auth)
        assert limited_call.value.code() == grpc.StatusCode.RESOURCE_EXHAUSTED
        assert limited_call.value.trailing_metadata()["retry-after"] == "3"


async def test_endpoint_without_credentials_rejected(make_client):
    with pytest.raises(ValueError, match="authentication"):
        await make_client(grpc_bind="0.0.0.0:0", grpc_api_key="", api_key="", grpc_client_ca="")
