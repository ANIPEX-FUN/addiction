"""Distributed client quotas. Redis failure must not block mirror reads."""

import asyncio
import hashlib
import time

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from starlette.datastructures import MutableHeaders

from app.core.errors import error_response
from app.core.metrics import ADMISSION_TOTAL

# All processes use the Redis clock. Return remaining tokens, time to refill,
# and the delay before the next request can succeed.
BUCKET = """
local t=redis.call('TIME')
local now=tonumber(t[1])+tonumber(t[2])/1000000
local rate,burst=tonumber(ARGV[1]),tonumber(ARGV[2])
local prev=redis.call('HMGET',KEYS[1],'tokens','ts')
local tokens=math.min(burst,(tonumber(prev[1]) or burst)+math.max(0,now-(tonumber(prev[2]) or now))*rate)
local retry=0
if tokens>=1 then tokens=tokens-1 else retry=math.ceil((1-tokens)/rate) end
redis.call('HSET',KEYS[1],'tokens',tokens,'ts',now)
redis.call('EXPIRE',KEYS[1],math.ceil(burst/rate)+1)
return {math.floor(tokens), math.ceil(now+(burst-tokens)/rate), retry}
"""


class Quota:
    def __init__(self, settings):
        self.rate = settings.rate_limit_rps
        self.burst = settings.rate_limit_burst
        self.until = 0.0
        self.redis = None
        if settings.redis_ratelimit_url and self.rate:
            self.redis = Redis.from_url(
                settings.redis_ratelimit_url,
                socket_timeout=0.05,
                socket_connect_timeout=0.05,
                retry=Retry(NoBackoff(), 0),
            )
            self.script = self.redis.register_script(BUCKET)

    async def check(self, address):
        if not self.redis or self.until > time.monotonic():
            return {}, 0
        key = "addiction:v2:quota:" + hashlib.sha256(address.encode()).hexdigest()
        try:
            async with asyncio.timeout(0.075):
                left, reset, retry = await self.script(keys=[key], args=[self.rate, self.burst])
        except (RedisError, OSError, TimeoutError):
            self.until = time.monotonic() + 5
            ADMISSION_TOTAL.labels("fail_open").inc()
            return {}, 0
        return {
            "X-RateLimit-Limit": str(self.burst),
            "X-RateLimit-Remaining": str(left),
            "X-RateLimit-Reset": str(reset),
        }, retry

    async def close(self):
        if self.redis:
            await self.redis.aclose()


class Admission:
    def __init__(self, app, settings):
        self.app = app
        self.settings = settings
        self.active = 0

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not scope["path"].startswith("/api/v2/") or scope["method"] == "OPTIONS":
            return await self.app(scope, receive, send)
        low = scope["path"].startswith(("/api/v2/search", "/api/v2/catalog", "/api/v2/admin/"))
        # Reserve the final slots for title and playback requests.
        limit = self.settings.max_inflight
        if self.active >= (limit if low else limit + self.settings.db_pool_size):
            ADMISSION_TOTAL.labels("shed").inc()
            return await error_response(503, "busy", "Service busy", headers={"Retry-After": "2"})(scope, receive, send)
        self.active += 1
        try:
            quota = getattr(scope["app"].state, "quota", None)
            headers, retry = await quota.check((scope.get("client") or ("unknown",))[0]) if quota else ({}, 0)
            if retry:
                ADMISSION_TOTAL.labels("limited").inc()
                headers["Retry-After"] = str(retry)
                return await error_response(429, "rate_limited", "Too many requests", headers=headers)(
                    scope, receive, send
                )

            async def respond(message):
                if message["type"] == "http.response.start":
                    MutableHeaders(scope=message).update(headers)
                await send(message)

            await self.app(scope, receive, respond)
        finally:
            self.active -= 1
