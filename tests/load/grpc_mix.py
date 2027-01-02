"""Open-loop synthetic workload for an isolated, seeded copy. No retries."""

import argparse
import asyncio
import os
from collections import Counter, defaultdict
from contextlib import AsyncExitStack
from time import perf_counter

import grpc

from app.generated import api_pb2 as pb
from app.generated import api_pb2_grpc as rpc


async def run(args):
    metadata = (("x-api-key", os.environ["ADDICTION_GRPC_API_KEY"]),)
    async with AsyncExitStack() as stack:

        async def connect():
            return await stack.enter_async_context(
                grpc.aio.insecure_channel(
                    args.target,
                    options=[
                        ("grpc.enable_retries", 0),
                        ("grpc.use_local_subchannel_pool", 1),
                        ("grpc.max_receive_message_length", 33554432),
                    ],
                )
            )

        channel = await connect()
        anime = rpc.AnimeServiceStub(channel)
        catalog = rpc.CatalogServiceStub(await connect() if args.per_service else channel)
        search = rpc.SearchServiceStub(await connect() if args.per_service else channel)
        requests = {
            "catalog": (catalog.ListAnime, pb.ListAnimeRequest(limit=20)),
            "search": (search.SearchAnime, pb.SearchAnimeRequest(q="Frieren", limit=10)),
            "detail": (anime.GetAnime, pb.GetAnimeRequest(anime_ref=str(args.id))),
            "batch": (anime.BatchGetAnime, pb.BatchRequest(ids=[args.id, args.second])),
        }
        if args.batch_ids:
            requests["batch"] = (anime.BatchGetAnime, pb.BatchRequest(ids=args.batch_ids))
        mix = ["catalog", "detail", "search", "catalog", "detail"] * 3 + [
            "batch",
            "search",
            "catalog",
            "detail",
            "batch",
        ]
        if args.extended:
            requests["episodes"] = (anime.ListEpisodes, pb.ListEpisodesRequest(anime_id=args.id))
            requests["schedule"] = (
                rpc.ScheduleServiceStub(await connect() if args.per_service else channel).GetSchedule,
                pb.GetScheduleRequest(),
            )
            mix.extend(["episodes", "schedule"] * 2)
        for name, (fn, msg) in requests.items():
            for _ in range(args.warmup):
                response = await fn(msg, metadata=metadata, timeout=8)
                if not response.HasField("data"):
                    raise RuntimeError("Expected seeded " + name)
            print(name, "bytes", response.ByteSize(), flush=True)
        failed = False
        for rate in args.rates:
            times = defaultdict(list)
            errors = Counter()
            lag = []

            async def send(index, when, times=times, errors=errors, lag=lag):
                lag.append((perf_counter() - when) * 1000)
                name = mix[index % len(mix)]
                fn, msg = requests[name]
                try:
                    result = await fn(msg, metadata=metadata, timeout=2)
                    if not result.HasField("data"):
                        errors["pending"] += 1
                    else:
                        times[name].append((perf_counter() - when) * 1000)
                except grpc.aio.AioRpcError as exc:
                    if not errors[exc.code().name]:
                        print(exc.code().name, exc.details()[:140], flush=True)
                    errors[exc.code().name] += 1

            tasks = []
            start = perf_counter()
            for i in range(rate * args.seconds):
                due = start + i / rate
                await asyncio.sleep(max(0, due - perf_counter()))
                tasks.append(asyncio.create_task(send(i, due)))
            await asyncio.gather(*tasks)
            values = sorted(v for lst in times.values() for v in lst)

            def percentile(lst, q):
                return round(sorted(lst)[int((len(lst) - 1) * q)], 2) if lst else None

            print(
                rate,
                len(values),
                dict(errors),
                [percentile(values, p) for p in (0.5, 0.95, 0.99)],
                {k: percentile(v, 0.95) for k, v in times.items()},
                {"generator_p95_ms": percentile(lag, 0.95)},
                flush=True,
            )
            failed |= bool(errors) or (
                args.max_p95_ms is not None and (not values or percentile(values, 0.95) > args.max_p95_ms)
            )
            await asyncio.sleep(1)
        if failed:
            raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--target", required=True)
    parser.add_argument("--id", type=int, required=True)
    parser.add_argument("--second", type=int, required=True)
    parser.add_argument("--batch-ids", nargs="+", type=int)
    parser.add_argument("--per-service", action="store_true")
    parser.add_argument("--extended", action="store_true")
    parser.add_argument("--warmup", type=int, default=6)
    parser.add_argument("--max-p95-ms", type=float)
    parser.add_argument("--rates", nargs="+", type=int, default=[100, 500, 1000])
    parser.add_argument("--seconds", type=int, default=5)
    args = parser.parse_args()
    if min(args.seconds, args.warmup, *args.rates) < 1:
        parser.error("rates, duration and warmup must be positive")
    asyncio.run(run(args))
