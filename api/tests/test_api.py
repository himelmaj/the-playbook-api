import pytest
from httpx import ASGITransport, AsyncClient
from starlette.datastructures import Headers

from app.cache import cache
from app.config import Settings
from app.main import create_app
from app.routes import reset_health_cache
from app.security import InMemoryRateLimiter, extract_client_ip, parse_trusted_networks
from app.seed import seed_plays


@pytest.mark.asyncio
async def test_seo_landing_robots_sitemap_and_docs(client: AsyncClient) -> None:
    root = await client.get("/")
    assert root.status_code == 200
    assert 'rel="canonical"' in root.text
    assert 'rel="icon"' in root.text
    assert 'property="og:image"' in root.text
    assert 'href="/static/landing.css"' in root.text
    assert "application/ld+json" in root.text
    assert 'href="/about"' in root.text
    footer = root.text.split("<footer>", 1)[1].split("</footer>", 1)[0]
    assert 'href="https://himel.studio"' in footer
    assert 'href="/about"' in footer
    assert footer.count("<a ") == 2
    assert '"@type": "WebAPI"' in root.text
    assert '"isAccessibleForFree": true' in root.text

    about = await client.get("/about")
    assert about.status_code == 200
    assert "no-transform" in about.headers["cache-control"]
    assert "<h1>About</h1>" in about.text
    assert "info@himel.studio" in about.text
    assert "mailto:" not in about.text
    assert 'href="https://himel.studio"' in about.text
    assert 'href="http://localhost:8000/about"' in about.text
    assert "script-src 'none'" in about.headers["content-security-policy"]
    cached_about = await client.get("/about", headers={"If-None-Match": about.headers["etag"]})
    assert cached_about.status_code == 304

    stylesheet = await client.get("/static/landing.css")
    assert stylesheet.status_code == 200
    assert stylesheet.headers["content-type"].startswith("text/css")
    assert stylesheet.headers["cache-control"] == "public, max-age=86400"

    favicon = await client.get("/favicon.ico")
    assert favicon.status_code == 200
    assert "image/svg+xml" in favicon.headers["content-type"]

    robots = await client.get("/robots.txt")
    assert robots.status_code == 200
    assert "Disallow: /api/v1/plays/random" in robots.text
    assert "Sitemap:" in robots.text

    sitemap = await client.get("/sitemap.xml")
    assert sitemap.status_code == 200
    assert "application/xml" in sitemap.headers["content-type"]
    assert "<loc>http://localhost:8000/</loc>" in sitemap.text
    assert "/about</loc>" in sitemap.text
    assert "/api/v1/" not in sitemap.text
    assert "/redoc" not in sitemap.text

    docs = await client.get("/docs")
    assert docs.status_code == 200
    assert "The Playbook API" in docs.text

    redoc = await client.get("/redoc")
    assert redoc.status_code == 200
    assert redoc.headers["x-robots-tag"] == "noindex, follow"

    api_list = await client.get("/api/v1/plays?per_page=1")
    assert api_list.status_code == 200
    assert api_list.headers["x-robots-tag"] == "noindex, nofollow"

    image = await client.get("/static/the-playbook.jpg")
    assert image.status_code == 200
    assert image.headers["content-type"].startswith("image/")

    spec = await client.get("/openapi.json")
    assert spec.status_code == 200
    doc = spec.json()
    assert doc["info"]["title"] == "The Playbook API"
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
    assert "etag" in second.headers

    not_modified = await client.get(
        "/api/v1/plays?page=1&per_page=10",
        headers={"If-None-Match": second.headers["etag"]},
    )
    assert not_modified.status_code == 304
    assert not_modified.content == b""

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
async def test_no_illustration_or_visual_descriptions_in_schema_or_plays(
    client: AsyncClient,
) -> None:
    spec = await client.get("/openapi.json")
    assert spec.status_code == 200
    extra_schema = spec.json()["components"]["schemas"]["PlayExtraSection"]["properties"]
    assert "visual_description" not in extra_schema

    response = await client.get("/api/v1/plays?per_page=100")
    assert response.status_code == 200
    plays = response.json()["data"]
    assert len(plays) == 36

    by_slug = {play["slug"]: play for play in plays}
    for slug in ("the-grandpa-wonka", "the-mannequin", "the-portrait"):
        assert by_slug[slug]["extra_sections"] == []

    assert len(by_slug["the-rumspringa"]["extra_sections"]) == 1
    for play in plays:
        for section in play["extra_sections"]:
            assert "visual_description" not in section
            assert section["heading"].upper() != "ILLUSTRATION"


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

    only_hundred = await client.get("/api/v1/plays/random?min_success_rate=100")
    assert only_hundred.status_code == 200
    assert only_hundred.json()["slug"] == "the-hot-dude"

    excluded = await client.get("/api/v1/plays/random?min_success_rate=100&exclude=the-hot-dude")
    assert excluded.status_code == 404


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


@pytest.mark.asyncio
async def test_security_headers_and_rate_limit(client: AsyncClient) -> None:
    await cache.invalidate_all(include_rate_limits=True)

    landing = await client.get("/")
    assert landing.status_code == 200
    assert landing.headers["x-content-type-options"] == "nosniff"
    assert landing.headers["x-frame-options"] == "DENY"
    assert landing.headers["referrer-policy"] == "strict-origin-when-cross-origin"
    assert "style-src 'self'" in landing.headers["content-security-policy"]
    assert "unsafe-inline" not in landing.headers["content-security-policy"]

    health = await client.get("/api/v1/health")
    assert health.status_code == 200
    assert "x-ratelimit-limit" not in health.headers

    first = await client.get("/api/v1/plays?per_page=1")
    assert first.status_code == 200
    assert first.headers["x-ratelimit-limit"] == "60"
    assert int(first.headers["x-ratelimit-remaining"]) == 59
    assert int(first.headers["x-ratelimit-reset"]) > 0

    spoofed = await client.get(
        "/api/v1/plays?per_page=1",
        headers={"X-Forwarded-For": "203.0.113.99"},
    )
    assert spoofed.status_code == 200
    assert int(spoofed.headers["x-ratelimit-remaining"]) == 58

    res_1 = await cache.check_rate_limit("test-burst-ip", limit=2, window_seconds=30)
    res_2 = await cache.check_rate_limit("test-burst-ip", limit=2, window_seconds=30)
    res_3 = await cache.check_rate_limit("test-burst-ip", limit=2, window_seconds=30)
    assert res_1 is not None and res_1[0] is True and res_1[1] == 1
    assert res_2 is not None and res_2[0] is True and res_2[1] == 0
    assert res_3 is not None and res_3[0] is False and res_3[1] == 0


@pytest.mark.asyncio
async def test_rate_limit_returns_429_with_retry_after(monkeypatch: pytest.MonkeyPatch) -> None:
    await cache.invalidate_all(include_rate_limits=True)
    tight_settings = Settings(rate_limit_requests=2, rate_limit_window_seconds=30)
    monkeypatch.setattr("app.main.get_settings", lambda: tight_settings)
    limited_app = create_app()

    async with AsyncClient(
        transport=ASGITransport(app=limited_app), base_url="http://testserver"
    ) as limited_client:
        r1 = await limited_client.get("/api/v1/categories")
        r2 = await limited_client.get("/api/v1/categories")
        r3 = await limited_client.get(
            "/api/v1/categories",
            headers={"Origin": "https://frontend.example"},
        )

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r3.status_code == 429
    assert int(r3.headers["retry-after"]) >= 1
    assert r3.headers["x-ratelimit-remaining"] == "0"
    assert r3.headers["x-content-type-options"] == "nosniff"
    assert r3.headers["access-control-allow-origin"] == "*"
    assert r3.headers["x-request-id"]
    assert r3.json()["status"] == 429
    assert r3.json()["request_id"] == r3.headers["x-request-id"]


@pytest.mark.asyncio
async def test_request_id_and_production_settings(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    reset_health_cache()
    custom = await client.get("/api/v1/health", headers={"X-Request-ID": "req-abc-123"})
    assert custom.status_code == 200
    assert custom.headers["x-request-id"] == "req-abc-123"

    s1 = Settings(database_url="postgres://user:pass@host:5432/db")
    s2 = Settings(database_url="postgresql://user:pass@host:5432/db")
    assert s1.database_url == "postgresql+asyncpg://user:pass@host:5432/db"
    assert s2.database_url == "postgresql+asyncpg://user:pass@host:5432/db"

    strict_settings = Settings(allowed_hosts=["api.example.com"])
    monkeypatch.setattr("app.main.get_settings", lambda: strict_settings)
    strict_app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=strict_app), base_url="http://evil.example.net"
    ) as evil_client:
        blocked = await evil_client.get("/api/v1/health")
    assert blocked.status_code == 400

    async with AsyncClient(
        transport=ASGITransport(app=strict_app), base_url="http://127.0.0.1:8000"
    ) as health_client:
        allowed = await health_client.get("/api/v1/health", headers={"Host": "api.example.com"})
    assert allowed.status_code == 200


@pytest.mark.asyncio
async def test_proxy_header_spoofing_and_input_hardening(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    trusted = parse_trusted_networks(["127.0.0.1/32", "172.16.0.0/12"])

    spoofed_behind_proxy = extract_client_ip(
        {"type": "http", "client": ("172.18.0.2", 50000)},
        Headers({"x-forwarded-for": "spoof-random, 198.51.100.9, 203.0.113.50"}),
        trust_proxy_headers=True,
        trusted_networks=trusted,
    )
    assert spoofed_behind_proxy == "203.0.113.50"

    duplicate_xff = extract_client_ip(
        {"type": "http", "client": ("172.18.0.2", 50000)},
        Headers(
            raw=[
                (b"x-forwarded-for", b"198.51.100.1"),
                (b"x-forwarded-for", b"203.0.113.50"),
            ]
        ),
        trust_proxy_headers=True,
        trusted_networks=trusted,
    )
    assert duplicate_xff == "203.0.113.50"

    limiter = InMemoryRateLimiter(max_entries=2)
    assert limiter.check("ip-1", limit=1, window_seconds=60)[0] is True
    assert limiter.check("ip-2", limit=1, window_seconds=60)[0] is True
    assert limiter.check("ip-3", limit=1, window_seconds=60)[0] is True
    assert limiter.check("ip-2", limit=1, window_seconds=60)[0] is False

    direct_untrusted_peer = extract_client_ip(
        {"type": "http", "client": ("203.0.113.77", 50000)},
        Headers({"x-forwarded-for": "198.51.100.1", "x-real-ip": "198.51.100.2"}),
        trust_proxy_headers=True,
        trusted_networks=trusted,
    )
    assert direct_untrusted_peer == "203.0.113.77"

    unicode_digit = await client.get("/api/v1/plays/%C2%B2")
    assert unicode_digit.status_code == 404

    huge_id = await client.get("/api/v1/plays/99999999999999999999")
    assert huge_id.status_code == 404

    huge_page = await client.get("/api/v1/plays?page=999999")
    assert huge_page.status_code == 422

    wildcard_category = await client.get("/api/v1/plays?category=%25")
    assert wildcard_category.status_code == 200
    assert wildcard_category.json()["meta"]["total"] == 0

    await cache.invalidate_all(include_rate_limits=True)
    fallback_settings = Settings(
        api_prefix="/api/v2",
        rate_limit_requests=1,
        rate_limit_window_seconds=30,
    )
    monkeypatch.setattr("app.main.get_settings", lambda: fallback_settings)
    monkeypatch.setattr(cache, "_client", None)
    fallback_app = create_app()
    async with AsyncClient(
        transport=ASGITransport(app=fallback_app), base_url="http://testserver"
    ) as fallback_client:
        first = await fallback_client.get("/api/v2/categories")
        second = await fallback_client.get("/api/v2/categories")
    assert first.status_code == 200
    assert second.status_code == 429
