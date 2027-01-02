"""Best-effort preview requests over one shared private channel."""

import logging
import time
from collections import OrderedDict

import grpc

from app.generated import api_pb2 as pb
from app.generated import api_pb2_grpc as rpc


class PosterClient:
    def __init__(self, target):
        self._titles = OrderedDict()
        self.channel = grpc.aio.insecure_channel(target, options=[("grpc.enable_retries", 0)])
        self.client = rpc.PosterServiceStub(self.channel)

    async def aclose(self):
        await self.channel.close()

    async def load(self, anime_id: int):
        try:
            pair = await self.client.LoadPoster(pb.PosterRequest(anime_id=anime_id), timeout=35)
            return {"full": pair.full, "thumb": pair.thumb}
        except grpc.aio.AioRpcError as exc:
            if exc.code() != grpc.StatusCode.NOT_FOUND:
                logging.warning("Poster worker unavailable for %s", anime_id)
            return {}

    async def preview(self, episode_id: int, playback: bool = False):
        try:
            await self.client.GeneratePreview(pb.PreviewRequest(episode_id=episode_id, playback=playback), timeout=2)
        except grpc.aio.AioRpcError:
            logging.warning("Preview worker unavailable for %s", episode_id)

    async def title_previews(self, anime_id: int):
        now = time.monotonic()
        if self._titles.get(anime_id, 0) > now:
            return
        self._titles[anime_id] = now + 60
        self._titles.move_to_end(anime_id)
        if len(self._titles) > 4096:
            self._titles.popitem(last=False)
        try:
            await self.client.GenerateTitlePreviews(pb.PosterRequest(anime_id=anime_id), timeout=5)
        except grpc.aio.AioRpcError:
            self._titles.pop(anime_id, None)
            logging.warning("Preview worker unavailable for title %s", anime_id)
