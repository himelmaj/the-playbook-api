import pytest
from httpx import AsyncClient

from app.cache import cache
from app.seed import seed_plays


@pytest.mark.asyncio
async def test_seo_landing_robots_sitemap_and_docs(client: AsyncClient) -> None:
    root = await client.get("/")
    assert root.status_code == 200
    assert 'rel="canonical"' in root.text
    assert 'property="og:image"' in root.text
    assert "application/ld+json" in root.text
    assert '"@type": "WebAPI"' in root.text

    robots = await client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Disallow: /api/v1/plays/random" in robots.text
    assert "Sitemap:" in robots.text

    sitemap = await client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "application/xml" in sitemap.headers["content-type"]
    assert "/api/v1/plays/the-naked-man" in sitemap.text
    assert "/docs" in sitemap.text

    docs = await client.get("/docs")
    assert docs.status_code == 200
    assert "Playbook API" in docs.text

    redoc = await client.get("/redoc")
    assert redoc.status_code == 200

    image = await client.get("/static/the-playbook.jpg")
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/")

    spec = await client.get("/openapi.json")
    assert spec.status_code == 200
    doc = spec.json()
    assert doc["info"]["title"] == "Playbook API"
    assert doc["info"]["version"] == "1.0.0"
    assert "Barney Stinson" in doc["info"]["description"]
    assert "/api/v1/plays" in doc["paths"]
    assert "/api/v1/plays/random" in doc["paths"]
    assert "/api/v1/plays/{identifier}" in doc["paths"]
    assert "/api/v1/categories" in doc["paths"]
    assert "/api/v1/stats" in doc["paths"]
    assert "/api/v1/health" in doc["paths"]


@pytest.mark.asyncio
async def test_health_endpoint_reports_db_and_redis(client: AsyncClient) -> None:
    response = await client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.headers["x-api-version"] == "v1"
    assert "x-process-time-ms" in response.headers
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["api_version"] == "v1"
    assert payload["database"] == "ok"
    assert payload["cache"] == "ok"


@pytest.mark.asyncio
async def test_list_plays_pagination_search_and_redis_cache(client: AsyncClient) -> None:
    await cache.invalidate_all()

    first = await client.get("/api/v1/plays?page=1&per_page=10")
    assert first.status_code == 200
    assert first.headers["x-api-version"] == "v1"
    assert first.headers["x-cache"] == "MISS"
    body = first.json()
    assert body["meta"]["total"] == 36
    assert body["meta"]["total_pages"] == 4
    assert body["meta"]["has_next"] is True
    assert body["meta"]["has_prev"] is False
    assert len(body["data"]) == 10

    second = await client.get("/api/v1/plays?page=1&per_page=10")
    assert second.status_code == 200
    assert second.headers["x-cache"] == "HIT"
    assert second.json() == body

    search = await client.get("/api/v1/plays?q=snasa")
    assert search.status_code == 200
    assert search.json()["meta"]["total"] == 1
    assert search.json()["data"][0]["slug"] == "the-snasa"


@pytest.mark.asyncio
async def test_filter_and_sort_by_numeric_success_rate(client: AsyncClient) -> None:
    high = await client.get("/api/v1/plays?min_success_rate=80&per_page=50")
    assert high.status_code == 200
    high_items = high.json()["data"]
    assert len(high_items) > 0
    assert all(
        item["success_rate"] is not None and item["success_rate"] >= 80.0 for item in high_items
    )

    bounded = await client.get(
        "/api/v1/plays?min_success_rate=10&max_success_rate=50&sort_by=success_rate&sort_order=desc&per_page=50"
    )
    assert bounded.status_code == 200
    rates = [item["success_rate"] for item in bounded.json()["data"]]
    assert all(rate is not None and 10.0 <= rate <= 50.0 for rate in rates)
    assert rates == sorted(rates, reverse=True)

    sorted_all = await client.get("/api/v1/plays?sort_by=success_rate&sort_order=desc&per_page=50")
    assert sorted_all.status_code == 200
    all_items = sorted_all.json()["data"]
    assert len(all_items) == 36
    assert all_items[0]["slug"] == "the-hot-dude"
    assert all_items[0]["success_rate"] == 100.0
    assert all(item["success_rate"] is None for item in all_items[-3:])

    numeric_only = await client.get("/api/v1/plays?only_numeric_rate=true&per_page=50")
    assert numeric_only.status_code == 200
    assert numeric_only.json()["meta"]["total"] == 33

    invalid = await client.get("/api/v1/plays?min_success_rate=90&max_success_rate=20")
    assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_get_play_by_id_and_slug(client: AsyncClient) -> None:
    by_slug = await client.get("/api/v1/plays/the-naked-man")
    assert by_slug.status_code == 200
    play = by_slug.json()
    assert "pages" not in play
    assert play["title"] == "The Naked Man"
    assert play["success_rate"] == 66.67
    assert play["success_rate_raw"] == "66.66-repeating %"

    by_id = await client.get(f"/api/v1/plays/{play['id']}")
    assert by_id.status_code == 200
    assert by_id.json()["slug"] == "the-naked-man"

    missing = await client.get("/api/v1/plays/non-existent-play")
    assert missing.status_code == 404


@pytest.mark.asyncio
async def test_random_play_supports_filters_and_no_store(client: AsyncClient) -> None:
    response = await client.get(
        "/api/v1/plays/random?category=Plays%20for%20the%20Beginner&min_success_rate=60"
    )
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-robots-tag"] == "noindex, nofollow"
    play = response.json()
    assert play["category"] == "Plays for the Beginner"
    assert play["success_rate"] is not None
    assert play["success_rate"] >= 60.0

    not_found = await client.get("/api/v1/plays/random?category=Unknown%20Section")
    assert not_found.status_code == 404


@pytest.mark.asyncio
async def test_categories_and_stats_endpoints(client: AsyncClient) -> None:
    cats = await client.get("/api/v1/categories")
    assert cats.status_code == 200
    cat_list = cats.json()
    assert len(cat_list) == 2
    assert sum(item["play_count"] for item in cat_list) == 36
    assert all(item["avg_success_rate"] is not None for item in cat_list)

    stats = await client.get("/api/v1/stats")
    assert stats.status_code == 200
    payload = stats.json()
    assert payload["total_plays"] == 36
    assert payload["numeric_rate_count"] == 33
    assert payload["non_numeric_rate_count"] == 3
    assert payload["min_success_rate"] == 0.25
    assert payload["max_success_rate"] == 100.0
    assert payload["top_plays"][0]["slug"] == "the-hot-dude"
    assert payload["lowest_plays"][0]["slug"] == "the-shotgun"


@pytest.mark.asyncio
async def test_seed_is_idempotent() -> None:
    count_first = await seed_plays()
    count_second = await seed_plays()
    assert count_first == 36
    assert count_second == 36
