import hashlib
import logging
from typing import Any

import orjson
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.config import get_settings

logger = logging.getLogger(__name__)


class CacheClient:
    def __init__(self, url: str, prefix: str, default_ttl: int) -> None:
        self._url = url
        self._prefix = prefix
        self._default_ttl = default_ttl
        self._client: Redis | None = None

    async def connect(self) -> None:
        if self._client is None:
            self._client = Redis.from_url(
                self._url,
                encoding="utf-8",
                decode_responses=False,
                socket_connect_timeout=2,
                socket_timeout=2,
            )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def make_key(self, namespace: str, *parts: Any) -> str:
        raw = orjson.dumps(parts, option=orjson.OPT_SORT_KEYS)
        digest = hashlib.sha256(raw).hexdigest()[:24]
        return f"{self._prefix}:{namespace}:{digest}"

    async def get_json(self, key: str) -> Any | None:
        if self._client is None or self._default_ttl == 0:
            return None
        try:
            payload = await self._client.get(key)
            return None if payload is None else orjson.loads(payload)
        except RedisError as exc:
            logger.warning("Redis GET failed for key=%s: %s", key, exc)
            return None

    async def set_json(self, key: str, value: Any, ttl: int | None = None) -> None:
        effective_ttl = self._default_ttl if ttl is None else ttl
        if self._client is None or effective_ttl <= 0:
            return
        try:
            await self._client.set(key, orjson.dumps(value), ex=effective_ttl)
        except RedisError as exc:
            logger.warning("Redis SET failed for key=%s: %s", key, exc)

    async def invalidate_all(self) -> int:
        if self._client is None:
            return 0
        deleted = 0
        try:
            cursor = 0
            pattern = f"{self._prefix}:*"
            while True:
                cursor, keys = await self._client.scan(cursor=cursor, match=pattern, count=200)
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
