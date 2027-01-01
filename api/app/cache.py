import hashlib
import json
import logging
import time
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import get_settings
from app.json_codec import dump_json

logger = logging.getLogger(__name__)

_RATE_LIMIT_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
end
local ttl = redis.call("TTL", KEYS[1])
if ttl < 0 then
    ttl = tonumber(ARGV[1])
    redis.call("EXPIRE", KEYS[1], ttl)
end
return {current, ttl}
"""


def make_etag(payload: bytes) -> str:
    digest = hashlib.sha256(payload).hexdigest()[:16]
    return f'W/"{digest}"'


class CacheClient:
    def __init__(self, url: str, prefix: str, default_ttl: int) -> None:
        self._url = url
        self._prefix = prefix
        self._default_ttl = default_ttl
        self._client: Redis | None = None

    @property
    def is_connected(self) -> bool:
        return self._client is not None

    async def connect(self) -> None:
        if self._client is None:
            self._client = Redis.from_url(
                self._url,
                encoding="utf-8",
                decode_responses=False,
                socket_connect_timeout=2,
                socket_timeout=2,
                max_connections=32,
            )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def make_key(self, namespace: str, *parts: Any) -> str:
        raw = dump_json(parts, sort_keys=True)
        digest = hashlib.sha256(raw).hexdigest()[:24]
        return f"{self._prefix}:{namespace}:{digest}"

    async def get_bytes(self, key: str) -> bytes | None:
        if self._client is None or self._default_ttl == 0:
            return None
        try:
            payload = await self._client.get(key)
            return payload if isinstance(payload, bytes) else None
        except RedisError as exc:
            logger.warning("Redis GET failed for key=%s: %s", key, exc)
            return None

    async def set_bytes(self, key: str, payload: bytes, ttl: int | None = None) -> None:
        effective_ttl = self._default_ttl if ttl is None else ttl
        if self._client is None or effective_ttl <= 0:
            return
        try:
            await self._client.set(key, payload, ex=effective_ttl)
        except RedisError as exc:
            logger.warning("Redis SET failed for key=%s: %s", key, exc)

    async def get_json(self, key: str) -> Any | None:
        payload = await self.get_bytes(key)
        return None if payload is None else json.loads(payload)

    async def set_json(self, key: str, value: Any, ttl: int | None = None) -> None:
        await self.set_bytes(key, dump_json(value), ttl=ttl)

    async def check_rate_limit(
        self, client_key: str, limit: int, window_seconds: int
    ) -> tuple[bool, int, int, int] | None:
        if self._client is None:
            return None
        redis_key = self.make_key("ratelimit", client_key)
        try:
            result = await self._client.eval(_RATE_LIMIT_LUA, 1, redis_key, window_seconds)
            count = int(result[0])
            ttl = max(int(result[1]), 1)
            allowed = count <= limit
            remaining = max(limit - count, 0)
            reset_at = int(time.time()) + ttl
            return allowed, remaining, reset_at, ttl
        except RedisError as exc:
            logger.warning("Redis rate limit failed for client=%s: %s", client_key, exc)
            return None

    async def invalidate_all(self, *, include_rate_limits: bool = False) -> int:
        if self._client is None:
            return 0
        deleted = 0
        rate_limit_prefix = f"{self._prefix}:ratelimit:".encode()
        try:
            cursor = 0
            pattern = f"{self._prefix}:*"
            while True:
                cursor, keys = await self._client.scan(cursor=cursor, match=pattern, count=200)
                if not include_rate_limits:
                    keys = [key for key in keys if not key.startswith(rate_limit_prefix)]
                if keys:
                    deleted += await self._client.delete(*keys)
                if cursor == 0:
                    break
        except RedisError as exc:
            logger.warning("Redis invalidate failed: %s", exc)
        return deleted

    async def ping(self) -> bool:
        if self._client is None:
            return False
        try:
            return bool(await self._client.ping())
        except RedisError:
            return False


_settings = get_settings()
cache = CacheClient(
    url=_settings.redis_url,
    prefix=_settings.cache_prefix,
    default_ttl=_settings.cache_ttl_seconds,
)


def get_cache() -> CacheClient:
    return cache
