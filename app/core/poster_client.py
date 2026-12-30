"""Client for the internal poster worker. Only numeric catalog IDs cross this boundary."""

import logging

import httpx


class PosterClient:
    def __init__(self, base_url, *, transport=None):
        self.client = httpx.AsyncClient(base_url=base_url, timeout=35, transport=transport)

    async def aclose(self):
        await self.client.aclose()

    async def load(self, anime_id: int):
        try:
            response = await self.client.post(f"/load/{anime_id}")
            if response.status_code == 404:
                return {}
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError:
            logging.exception("Poster worker unavailable for %s", anime_id)
            return {}

    async def preview(self, episode_id: int, playback: bool = False):
        try:
            response = await self.client.post(f"/preview/{episode_id}", params={"playback": playback}, timeout=2)
            response.raise_for_status()
        except httpx.HTTPError:
            logging.warning("Preview worker unavailable for %s", episode_id)

    async def title_previews(self, anime_id: int):
        try:
            response = await self.client.post(f"/title/{anime_id}", timeout=httpx.Timeout(5, connect=0.25))
            response.raise_for_status()
        except httpx.HTTPError:
            logging.warning("Preview worker unavailable for title %s", anime_id)
