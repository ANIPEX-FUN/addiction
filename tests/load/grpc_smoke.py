"""Read-only native RPC smoke/load check for a seeded isolated deployment."""

import argparse
import asyncio
import os
import statistics
import time

import grpc

from app.generated import api_pb2 as pb
from app.generated import api_pb2_grpc as rpc


async def run(target, queries, clients):
    token = os.getenv("ADDICTION_GRPC_API_KEY") or os.environ["ANIPEX_RPC_SECRET"]
    samples = []
    async with grpc.aio.insecure_channel(target) as channel:
        catalog = rpc.CatalogServiceStub(channel)

        async def read():
            start = time.perf_counter()
            response = await catalog.ListAnime(
                pb.ListAnimeRequest(limit=20), metadata=(("x-api-key", token),), timeout=5
            )
            if not response.HasField("data"):
                raise RuntimeError("Catalog not ready")
            samples.append((time.perf_counter() - start) * 1000)

        await read()
        samples.clear()
        queue = iter(range(queries))

        async def worker():
            for _ in queue:
                await read()

        start = time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(clients)))
        elapsed = time.perf_counter() - start
    percentiles = statistics.quantiles(samples, n=100, method="inclusive")
    print(
        f"{queries} calls, {queries / elapsed:.1f} RPC/s, p50={percentiles[49]:.1f}ms p95={percentiles[94]:.1f}ms p99={percentiles[98]:.1f}ms"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", default="gateway:50051")
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--clients", type=int, default=4)
    args = parser.parse_args()
    if args.queries < 2 or args.clients < 1:
        parser.error("Need at least two requests and one client")
    asyncio.run(run(args.target, args.queries, args.clients))
