# Threat model: Playbook API
<!-- threat-model-format: 1 -->

## System
Playbook API is an unauthenticated, read-only public REST API serving a structured catalog of 36 plays from PostgreSQL 17 and Redis 7 via FastAPI, SQLModel, and Uvicorn. In production (`docker-compose.prod.yml`), the API container runs as non-root with a read-only root filesystem behind a reverse proxy terminating TLS (assumed). PostgreSQL and Redis stay on an internal Docker network without published host ports. Tests (`api/tests/**`), local dev Compose (`docker-compose.yml`), `.env*.example`, and `README.md` do not ship in the production image.

## Principals
- P1 Public HTTP client: unauthenticated remote caller on the internet. Controls: HTTP method, path, query parameters, request headers (`Host`, `Origin`, `If-None-Match`, `X-Request-ID`, `X-Forwarded-For`, `X-Real-IP`). Trusted for: nothing (read-only access within rate limits).
- P2 Reverse proxy: operator-managed HTTP proxy (Nginx, Caddy, Traefik, or Coolify) terminating TLS in front of the API (assumed). Controls: forwarded client headers when its peer IP matches `TRUSTED_PROXIES`. Trusted for: appending the real client IP to `X-Forwarded-For` and passing allowed `Host` headers.
- P3 Operator / repository maintainer: deploys containers, manages `.env` secrets, and merges changes. Controls: environment variables, `data/plays.json`, `assets/**`, and CI/release workflows. Trusted for: container configuration, database/Redis credentials, and release tags.

## Assets
- A1 Service availability and backend capacity (PostgreSQL pool, Redis 128 MB memory, Uvicorn worker concurrency): an attacker can degrade or exhaust availability for other callers.
- A2 Browser security of landing/docs visitors: script injection or clickjacking on `/` would execute in visitors' browsers under the API origin.
- A3 Database and Redis credentials (`POSTGRES_PASSWORD`, `REDIS_PASSWORD`) and GHCR publish credentials (`GITHUB_TOKEN`): exposure allows backend tampering or malicious image publication.

## Wanted
- W1 Rate-limit bypass or quota reset via spoofed proxy headers, path/method discrepancies, or Redis/fallback state exhaustion (assumed). Where: S1, S2. Why: rate limiting is the primary public abuse control.
- W2 Unauthenticated resource exhaustion (unbounded Redis key growth, unbounded query/pagination work, or unhandled 500 crashes) (assumed). Where: S1, S2, S3. Why: shared DB and 128 MB Redis serve all callers.
- W3 Injection or markup breakout (SQL injection, HTML/JSON-LD XSS, header/log injection, path traversal) (assumed). Where: S1, S2, S3. Why: protects backend integrity and visitors on `/`.
- W4 Container, host-header, or supply-chain regressions (privileged container, leaked secrets, weakened `ALLOWED_HOSTS`, or elevated CI permissions) (assumed). Where: S4. Why: protects deployment and published images.

## Not wanted
- N1 Public read access to play data, categories, stats, OpenAPI schema, or `CORS_ORIGINS=["*"]` with `allow_credentials=False`.
  Reason: accepted risk (intentionally public read-only API). Source: `README.md`.
- N2 Non-cryptographic PRNG (`random.choice`) in `/api/v1/plays/random`.
  Reason: accepted risk (non-security catalog selection). Source: `api/app/routes.py`.
- N3 Weak default local credentials (`playbook:playbook`) in `docker-compose.yml`, `.env.example`, or `api/app/config.py` when `docker-compose.prod.yml` requires explicit passwords.
  Reason: does not ship as production deployment config (assumed). Source: `docker-compose.prod.yml`.

## Validation
- V1 Every finding names the principal (`P1`–`P3`), the attacker-controlled input, the file:line path from entry point to sink or missing control, and the concrete effect on `A1`–`A3` (assumed).
- V2 Security and regression checks run via `docker compose exec -T api python -m pytest -v` and `docker compose exec -T api ruff check app tests`.

## Surfaces
### S1 Public REST API endpoints
- paths: `api/app/routes.py`, `api/app/models.py`, `api/app/db.py`, `api/app/cache.py`
- reached by: P1, P2
- input: path parameter `identifier`; query parameters `page`, `per_page`, `q`, `category`, `min_success_rate`, `max_success_rate`, `only_numeric_rate`, `has_callouts`, `sort_by`, `sort_order`, `exclude`; header `If-None-Match`.
- invariants:
  - I1 All database queries use parameterized SQLModel/SQLAlchemy expressions with closed enum sorting (`SortField`, `SortOrder`). Enforced: `api/app/routes.py` `_fetch_categories`, `get_stats`, `_get_cached_catalog`.
  - I2 Catalog listing, search, and detail lookups read from the single cached `plays:catalog` key rather than creating per-query Redis keys. Enforced: `api/app/routes.py` `_get_cached_catalog`, `list_plays`, `get_play`.
  - I3 User inputs are bounded (`page <= 1000`, `per_page <= 100`, `q <= 120`, `category <= 120`, `exclude <= 500`, ASCII int32 check on `identifier`). Enforced: `api/app/routes.py` `list_plays`, `get_random_play`, `get_play`.
  - I4 Cache invalidation preserves active `ratelimit:*` keys by default. Enforced: `api/app/cache.py` `CacheClient.invalidate_all`.
  - I5 `/api/v1/health` caches DB and Redis probes for 2 seconds per worker. Enforced: `api/app/routes.py` `health_check`.
- sinks: PostgreSQL queries via `AsyncSession`, Redis commands/Lua eval, JSON serialization.

### S2 Edge middleware, host filtering, and rate limiting
- paths: `api/app/security.py`, `api/app/main.py`, `api/app/config.py`
- reached by: P1, P2
- input: `Host`, `Origin`, `X-Request-ID`, `X-Forwarded-For`, `X-Real-IP`, HTTP method, and request path.
- invariants:
  - I6 `TrustedHostMiddleware` wraps `CORSMiddleware`, which wraps `SecurityAndRateLimitMiddleware`, rejecting disallowed `Host` headers first while preserving CORS headers on `429` responses. Enforced: `api/app/main.py` `create_app`.
  - I7 Proxy headers are trusted only when `trust_proxy_headers` is enabled and the direct peer IP belongs to `trusted_proxies`; all `X-Forwarded-For` header lines are combined and walked right-to-left with strict IP validation. Enforced: `api/app/security.py` `extract_client_ip`.
  - I8 Rate limiting uses `settings.api_prefix`, atomic Redis Lua counters, and a bounded `InMemoryRateLimiter` (single-entry eviction) fallback when Redis is unavailable. Enforced: `api/app/security.py` `SecurityAndRateLimitMiddleware`, `InMemoryRateLimiter`, `api/app/cache.py` `CacheClient.check_rate_limit`.
  - I9 `X-Request-ID` is accepted only when matching `^[A-Za-z0-9._-]{1,64}$`; unhandled exceptions return generic JSON without stack traces. Enforced: `api/app/security.py` `resolve_request_id`, `api/app/main.py` `unhandled_exception_handler`.
- sinks: rate-limit key generation, response headers, JSON structured logs.

### S3 Landing page, SEO endpoints, static assets, and startup seed
- paths: `api/app/seo.py`, `api/app/templates/**`, `assets/**`, `api/app/seed.py`
- reached by: P1 (for `/`, `/plays/{slug}`, `/favicon.ico`, `/robots.txt`, `/sitemap.xml`, `/static/**`), P3 (for `seed.py` and `PUBLIC_BASE_URL`)
- input: `slug` path parameter, `If-None-Match` header, static file path under `/static`, operator `PUBLIC_BASE_URL` and `data/plays.json`.
- invariants:
  - I10 All dynamic values rendered into HTML/XML are escaped with `html.escape`, JSON-LD escapes `<` as `\u003c`, and `/` plus `/plays/{slug}` send a strict `script-src 'none'; style-src 'self'` CSP without `'unsafe-inline'`. Enforced: `api/app/seo.py` `landing_page`, `play_detail_page`, `sitemap_xml`, `api/app/security.py` `apply_security_headers`.
  - I11 Static files are served only from the dedicated `assets` directory via Starlette `StaticFiles`. Enforced: `api/app/main.py` `create_app`.
- sinks: HTML/XML response generation, filesystem read in `seed.py`, PostgreSQL upsert.

### S4 Container packaging, deployment config, and CI/CD pipelines
- paths: `api/Dockerfile`, `api/pyproject.toml`, `api/requirements.txt`, `api/requirements-dev.txt`, `docker-compose.prod.yml`, `docker-compose.yml`, `.github/workflows/**`
- reached by: P3 (and pull requests in `.github/workflows/ci.yml`)
- input: dependency manifests/lockfiles, build args, container environment variables, git tags.
- invariants:
  - I12 Production container runs as non-root `appuser` with `read_only: true`, `cap_drop: [ALL]`, `no-new-privileges:true`, `noexec,nosuid` `/tmp`, required `POSTGRES_PASSWORD`/`REDIS_PASSWORD`/`ALLOWED_HOSTS`, and `Host`-aware `HEALTHCHECK`. Enforced: `api/Dockerfile`, `docker-compose.prod.yml`.
  - I13 Python dependencies install with `--require-hashes` from pinned lockfiles. Enforced: `api/Dockerfile`, `.github/workflows/ci.yml`.
  - I14 CI workflow declares `permissions: contents: read`; release workflow grants `packages: write` only to the GHCR publish job on version tags. Enforced: `.github/workflows/ci.yml`, `.github/workflows/release.yml`.
- sinks: `pip wheel`/`pip install`, Docker image build/push, GitHub Actions runner execution.

## Global invariants
- G1 Every HTTP response passing `SecurityAndRateLimitMiddleware` carries `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, and HSTS when `PUBLIC_BASE_URL` uses `https://`. Enforced: `api/app/security.py` `apply_security_headers`.
- G2 The API exposes only read-only HTTP methods (`GET`, `HEAD`, `OPTIONS`) with no state-mutating endpoints. Enforced: `api/app/routes.py`, `api/app/seo.py`, `api/app/main.py`.
