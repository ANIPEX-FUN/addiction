"""Private gRPC listener sharing the API process's pool, quota and caches."""

import asyncio
import logging
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import grpc
import httpx
from google.protobuf.json_format import ParseDict
from grpc_health.v1 import health, health_pb2, health_pb2_grpc
from grpc_reflection.v1alpha import reflection
from prometheus_client import Counter, Histogram
from sqlalchemy.exc import SQLAlchemyError

from app.core.db import check_db
from app.core.errors import AppError
from app.core.lru import PayloadLRU
from app.core.metrics import REGISTRY
from app.core.tracing import span
from app.generated import api_pb2 as pb
from app.grpc_api.dispatch import invoke, operations

logger = logging.getLogger(__name__)
CALLS = Counter("addiction_grpc_calls", "RPC completions", ["method", "code"], registry=REGISTRY)
LATENCY = Histogram("addiction_grpc_seconds", "RPC latency", ["method"], registry=REGISTRY)
CODES = {
    400: grpc.StatusCode.INVALID_ARGUMENT,
    422: grpc.StatusCode.INVALID_ARGUMENT,
    401: grpc.StatusCode.UNAUTHENTICATED,
    403: grpc.StatusCode.PERMISSION_DENIED,
    404: grpc.StatusCode.NOT_FOUND,
    409: grpc.StatusCode.ABORTED,
    429: grpc.StatusCode.RESOURCE_EXHAUSTED,
    503: grpc.StatusCode.UNAVAILABLE,
    504: grpc.StatusCode.DEADLINE_EXCEEDED,
}


class Background:
    def __init__(self):
        self.tasks = set()

    def submit(self, work):
        if len(self.tasks) >= 128:
            logger.warning("Preview backlog full")
            return

        async def run():
            try:
                await work()
            except Exception:
                logger.exception("Preview request failed")

        task = asyncio.create_task(run())
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def close(self):
        if self.tasks:
            _, pending = await asyncio.wait(self.tasks, timeout=3)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)


class Policy(grpc.aio.ServerInterceptor):
    def __init__(self, state):
        self.state = state
        self.active = 0
        self.watchers = 0

    @asynccontextmanager
    async def guard(self, name, ctx):
        config = self.state.settings
        metadata = dict(ctx.invocation_metadata())
        request_id = uuid.uuid4().hex
        start = time.monotonic()
        watch = name == "JobService.WatchJob"
        status = grpc.StatusCode.OK
        try:
            with span(name, metadata.get("traceparent"), request_id=request_id):
                token = config.grpc_api_key or config.api_key
                if token and not secrets.compare_digest(metadata.get("x-api-key", ""), token):
                    raise AppError(401, "unauthorized", "Invalid API key")
                if name.startswith("AdminService.") and (
                    not config.admin_api_key
                    or not secrets.compare_digest(metadata.get("x-admin-key", ""), config.admin_api_key)
                ):
                    raise AppError(403, "forbidden", "Admin access denied")
                headers, retry = await self.state.quota.check("anipex-grpc")
                if retry:
                    raise AppError(429, "rate_limited", "Quota exceeded", headers={"Retry-After": str(retry)})
                capacity = config.max_inflight
                if not name.startswith(("SearchService.", "CatalogService.", "AdminService.")):
                    capacity += config.db_pool_size
                if self.active >= capacity or (watch and self.watchers >= max(1, config.max_inflight // 4)):
                    raise AppError(503, "busy", "Service busy", headers={"Retry-After": "2"})
                self.active += 1
                self.watchers += watch
                try:
                    await ctx.send_initial_metadata(
                        (("x-request-id", request_id), *((k.lower(), v) for k, v in headers.items()))
                    )
                    async with asyncio.timeout(300 if watch else 30):
                        yield
                finally:
                    self.active -= 1
                    self.watchers -= watch
        except AppError as exc:
            status = CODES.get(exc.status_code, grpc.StatusCode.INTERNAL)
            trailers = [("error-code", exc.code), ("x-request-id", request_id)]
            if "Retry-After" in exc.headers:
                trailers.append(("retry-after", exc.headers["Retry-After"]))
            await ctx.abort(
                status, exc.message if exc.status_code < 500 else exc.code, trailing_metadata=tuple(trailers)
            )
        except asyncio.CancelledError:
            status = grpc.StatusCode.CANCELLED
            raise
        except TimeoutError:
            status = grpc.StatusCode.DEADLINE_EXCEEDED
            await ctx.abort(status, "Deadline exceeded")
        except (SQLAlchemyError, httpx.HTTPError):
            status = grpc.StatusCode.UNAVAILABLE
            await ctx.abort(status, "Dependency unavailable")
        except Exception as exc:
            status = grpc.StatusCode.INTERNAL
            logger.error("RPC failed %s %s %s", name, request_id, type(exc).__name__)
            await ctx.abort(status, "Internal error")
        finally:
            CALLS.labels(name, status.name).inc()
            LATENCY.labels(name).observe(time.monotonic() - start)

    async def intercept_service(self, continuation, details):
        handler = await continuation(details)
        if handler is None or not details.method.startswith("/addiction.v1."):
            return handler
        name = details.method.removeprefix("/addiction.v1.").replace("/", ".")

        async def unary(message, ctx):
            async with self.guard(name, ctx):
                return await handler.unary_unary(message, ctx)

        async def stream(message, ctx):
            async with self.guard(name, ctx):
                async for update in handler.unary_stream(message, ctx):
                    yield update

        return (
            handler._replace(unary_stream=stream) if handler.response_streaming else handler._replace(unary_unary=unary)
        )


async def timing(state, request):
    if not (0 < request.mal_id <= 9999999 and 0 < request.episode <= 99999 and request.length <= 999999):
        raise AppError(422, "validation_error", "Invalid episode")
    response = await state.timing.get(f"/api/v2/skip-times/{request.mal_id}/{request.episode}/{request.length}")
    if response.status_code == 404:
        return pb.SkipTimesResponse()
    response.raise_for_status()
    return ParseDict(response.json(), pb.SkipTimesResponse(), ignore_unknown_fields=True)


def handler(state, service, method):
    name = f"{service.name}.{method.name}"
    request_type = getattr(pb, method.input_type.name)
    reply_type = getattr(pb, method.output_type.name)

    async def unary(request, ctx):
        if name == "TimingService.GetSkipTimes":
            return await timing(state, request)
        return await invoke(state, name, request, reply_type())

    async def watch(request, ctx):
        previous = None
        while True:
            current = await invoke(state, "JobService.GetJob", request, reply_type())
            if current.data.item != previous:
                yield current
                previous = current.data.item
            if previous.state in ("done", "failed", "dead"):
                return
            await asyncio.sleep(1)

    factory = grpc.unary_stream_rpc_method_handler if method.server_streaming else grpc.unary_unary_rpc_method_handler
    return factory(
        watch if method.server_streaming else unary,
        request_deserializer=request_type.FromString,
        response_serializer=lambda value: value if isinstance(value, bytes) else value.SerializeToString(),
    )


def bind(server, config):
    if config.grpc_tls_cert or config.grpc_tls_key or config.grpc_client_ca:
        if not config.grpc_tls_cert or not config.grpc_tls_key:
            raise ValueError("Both gRPC certificate and key are required")
        pair = (Path(config.grpc_tls_key).read_bytes(), Path(config.grpc_tls_cert).read_bytes())
        ca = Path(config.grpc_client_ca).read_bytes() if config.grpc_client_ca else None
        return server.add_secure_port(config.grpc_bind, grpc.ssl_server_credentials([pair], ca, bool(ca)))
    return server.add_insecure_port(config.grpc_bind)


@asynccontextmanager
async def listener(state):
    config = state.settings
    if not config.grpc_bind:
        if not config.rest_enabled:
            raise ValueError("Configure ADDICTION_GRPC_BIND before disabling REST")
        yield
        return
    if not (config.grpc_api_key or config.api_key or config.grpc_client_ca) and not config.grpc_bind.startswith(
        ("127.0.0.1:", "[::1]:", "localhost:")
    ):
        raise ValueError("Set ANIPEX_RPC_SECRET in Compose or configure API authentication before binding gRPC")
    operations()
    server = grpc.aio.server(
        interceptors=[Policy(state)],
        options=[
            ("grpc.so_reuseport", 0),
            ("grpc.max_receive_message_length", 1048576),
            ("grpc.max_send_message_length", 33554432),
        ],
    )
    names = []
    for service in pb.DESCRIPTOR.services_by_name.values():
        if service.name == "PosterService" or (service.name == "AdminService" and not config.grpc_admin):
            continue
        methods = {method.name: handler(state, service, method) for method in service.methods}
        server.add_generic_rpc_handlers((grpc.method_handlers_generic_handler(service.full_name, methods),))
        names.append(service.full_name)
    readiness = health.aio.HealthServicer()
    health_pb2_grpc.add_HealthServicer_to_server(readiness, server)
    if config.grpc_reflection:
        reflection.enable_server_reflection((*names, health.SERVICE_NAME, reflection.SERVICE_NAME), server)
    state.grpc_port = bind(server, config)
    state.grpc_background = Background()
    state.grpc_hot = PayloadLRU("protobuf", item_limit=2 << 20)

    async def update():
        async with state.session_factory() as session:
            ready = await check_db(session)
        for name in ["", *names]:
            await readiness.set(
                name, health_pb2.HealthCheckResponse.SERVING if ready else health_pb2.HealthCheckResponse.NOT_SERVING
            )

    async def monitor():
        while True:
            await asyncio.sleep(5)
            await update()

    async with httpx.AsyncClient(base_url=config.timing_gateway, timeout=4, trust_env=False) as state.timing:
        await update()
        await server.start()
        task = asyncio.create_task(monitor())
        try:
            yield
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await readiness.enter_graceful_shutdown()
            await server.stop(8)
            await state.grpc_background.close()
