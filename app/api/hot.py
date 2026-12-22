"""Reuse serialized public metadata only while its Redis-backed L1 entry is current."""

import time
from collections import OrderedDict

from starlette.responses import Response

from app.core.metrics import CACHE_READS_TOTAL


class HotMetadata:
    def __init__(self, app):
        self.app = app
        self.entries = OrderedDict()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] != "GET":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if path not in ("/api/v2/schedule", "/api/v2/search") and not (
            path.startswith("/api/v2/anime/") and path.removeprefix("/api/v2/anime/").isdecimal()
        ):
            return await self.app(scope, receive, send)
        state = scope["app"].state
        if state.settings.api_key or any(name == b"if-none-match" for name, _ in scope["headers"]):
            return await self.app(scope, receive, send)
        key = (path, scope["query_string"])
        entry = self.entries.get(key)
        if entry:
            marker, route, body, headers, start = entry
            elapsed = time.monotonic() - start
            if elapsed < 2 and state.cache.current(marker):
                scope["route"] = route
                CACHE_READS_TOTAL.labels(layer="memory", result="hit").inc()
                output = headers.copy()
                output["age"] = str(int(elapsed))
                if "x-data-age" in output:
                    output["x-data-age"] = str(int(output["x-data-age"]) + int(elapsed))
                return await Response(body, headers=output)(scope, receive, send)
            self.entries.pop(key, None)

        def remember(response):
            marker = scope.get("hot_marker")
            if not marker or response.status_code != 200 or len(response.body) > 65536:
                return
            if response.headers.get("x-data-freshness") not in ("fresh", "local"):
                return
            headers = dict(response.headers)
            headers.pop("x-request-id", None)
            self.entries[key] = (marker, scope["route"], response.body, headers, time.monotonic())
            if len(self.entries) > 256:
                self.entries.popitem(last=False)

        scope["remember_metadata"] = remember
        await self.app(scope, receive, send)
