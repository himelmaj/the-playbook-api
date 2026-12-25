from collections.abc import AsyncIterator

import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from app.cache import cache
from app.main import app
from app.seed import seed_plays


@pytest_asyncio.fixture(scope="session", autouse=True)
async def seeded_database() -> AsyncIterator[None]:
    await seed_plays()
    await cache.connect()
    await cache.invalidate_all(include_rate_limits=True)
    yield
    await cache.invalidate_all(include_rate_limits=True)
    await cache.close()


@pytest_asyncio.fixture
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://testserver") as async_client:
        yield async_client
