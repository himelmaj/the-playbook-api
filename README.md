# The Playbook API — REST API for Barney Stinson's The Playbook (HIMYM)

<p align="center">
  <img src="assets/the-playbook.jpg" alt="Barney Stinson holding The Playbook from How I Met Your Mother" width="420" />
</p>

<p align="center">
  <a href="https://github.com/himel-studio/the-playbook-api/actions/workflows/ci.yml">
    <img src="https://github.com/himel-studio/the-playbook-api/actions/workflows/ci.yml/badge.svg?branch=master" alt="CI" />
  </a>
  <img src="https://img.shields.io/badge/version-1.0.0-0ea5e9?style=flat-square" alt="Version 1.0.0" />
  <img src="https://img.shields.io/badge/Python-3.13-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3.13" />
  <img src="https://img.shields.io/badge/FastAPI-OpenAPI%203.1-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/SQLModel-Async-7c3aed?style=flat-square&logo=postgresql&logoColor=white" alt="SQLModel" />
  <img src="https://img.shields.io/badge/PostgreSQL-17-336791?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL 17" />
  <img src="https://img.shields.io/badge/Redis-7-dc382d?style=flat-square&logo=redis&logoColor=white" alt="Redis 7" />
  <img src="https://img.shields.io/badge/Docker-Compose-2496ed?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-22c55e?style=flat-square" alt="MIT License" />
  </a>
</p>

A fast, versioned (`v1`) public REST API serving the plays from ***The Playbook*** — Barney Stinson's book from *How I Met Your Mother* (*HIMYM*).

Each play is structured in JSON with category metadata, requirements, preparation time, drawbacks, numbered steps, callout boxes (`NOTE` / `CAUTION`), tables, *Why Does This Work?* sections, and footnotes. The `success_rate` field is normalized to a real number (`0.0`–`100.0`) for filtering and sorting while preserving the original wording in `success_rate_raw`.

> [!NOTE]
> Personal learning project. Before publishing the full book text publicly, review third-party copyright terms in [NOTICE](NOTICE).

## Quick Start

Requirements: **Docker** and **Docker Compose**.

```bash
git clone https://github.com/himel-studio/the-playbook-api.git
cd the-playbook-api
docker compose up -d --build
```

On startup, the API creates the schema and indexes with SQLModel and automatically seeds all **36 plays** from [data/plays.json](data/plays.json).

- **Landing page:** `http://localhost:8000/`
- **Swagger UI:** `http://localhost:8000/docs`
- **ReDoc:** `http://localhost:8000/redoc`
- **OpenAPI 3.1:** `http://localhost:8000/openapi.json`

Stop the containers:

```bash
docker compose down
```

## Usage Examples

```bash
curl "http://localhost:8000/api/v1/plays/random"
curl "http://localhost:8000/api/v1/plays/random?min_success_rate=60&exclude=the-snasa"
curl "http://localhost:8000/api/v1/plays?min_success_rate=50&sort_by=success_rate&sort_order=desc"
curl "http://localhost:8000/api/v1/plays/the-naked-man"
curl "http://localhost:8000/api/v1/stats"
```

Example response for `GET /api/v1/plays/the-naked-man`:

```json
{
  "id": 17,
  "slug": "the-naked-man",
  "title": "The Naked Man",
  "category": "Plays for the Beginner",
  "category_subtitle": "Don Knotts",
  "success_rate": 66.67,
  "success_rate_raw": "66.66-repeating %",
  "attracts": "all types",
  "requirements": "balls—metaphorically and anatomically speaking",
  "prep_time": "a couple hours",
  "bummers": ["33.33-repeating % of attempts will be awkward-awkward-repeating"],
  "steps": [{ "number": 1, "text": "..." }],
  "callouts": [],
  "extra_sections": [],
  "footnotes": []
}
```

## Endpoints (`v1`)

All `/api/v1/*` responses include `X-API-Version: v1`, `X-Process-Time-Ms`, HTTP security headers, `X-RateLimit-*` (60 req/min per IP backed by Redis with an in-memory fallback), `ETag` (`304 Not Modified`), and `X-Cache: HIT | MISS`.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/v1/plays` | Paginated list with search (`q`), `category`, `min_success_rate`, `max_success_rate`, `only_numeric_rate`, `has_callouts`, `sort_by`, and `sort_order`. |
| `GET` | `/api/v1/plays/random` | Random play filterable by `category`, `success_rate`, and `exclude` (`no-store`, `noindex`). |
| `GET` | `/api/v1/plays/{identifier}` | Full play details by numeric `id` or `slug`. |
| `GET` | `/api/v1/categories` | Categories with play count and average `success_rate`. |
| `GET` | `/api/v1/stats` | Global statistics and top/bottom 5 plays by `success_rate`. |
| `GET` | `/api/v1/health` | API, PostgreSQL, and Redis connectivity status. |

## Configuration

Copy [.env.example](.env.example) to `.env` to customize local settings:

| Variable | Default | Purpose |
| --- | --- | --- |
| `API_PORT` | `8000` | Public port mapped to the API container. |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | Public HTTPS base URL for canonicals, `robots.txt`, `sitemap.xml`, and HSTS. |
| `RATE_LIMIT_REQUESTS` | `60` | Maximum requests per IP in each window (`RATE_LIMIT_WINDOW_SECONDS`). |
| `TRUST_PROXY_HEADERS` | `false` | Set to `true` only behind a trusted reverse proxy. |
| `TRUSTED_PROXIES` | `["127.0.0.1/32","::1/128"]` | Reverse-proxy IPs/CIDRs allowed to supply `X-Forwarded-For` / `X-Real-IP`. |
| `CACHE_TTL_SECONDS` | `300` | Redis cache TTL in seconds. |
| `ALLOWED_HOSTS` | `["*"]` | Allowed `Host` headers (`TrustedHostMiddleware`). |
| `UVICORN_WORKERS` | `2` | Number of Uvicorn worker processes. |

## Production Deployment

Use [docker-compose.prod.yml](docker-compose.prod.yml) for a hardened production stack (`target: production` without dev dependencies, read-only root filesystem, `cap_drop: ALL`, log rotation, internal-only PostgreSQL/Redis, and password-protected Redis):

```bash
cp .env.prod.example .env
docker network inspect the-playbook-link >/dev/null 2>&1 || docker network create --internal the-playbook-link
docker compose -f docker-compose.prod.yml up -d --build
```

Behind Nginx, Caddy, Traefik, or Coolify with HTTPS, configure `PUBLIC_BASE_URL=https://your-domain.com`, `ALLOWED_HOSTS=["your-domain.com","the-playbook-api-internal"]`, and `TRUSTED_PROXIES` with your proxy IP/CIDR to enable HSTS, HTTPS canonicals, and safe proxy rate limiting.

The production API joins the external internal-only `the-playbook-link` network under the alias `the-playbook-api-internal`. The web container can use `http://the-playbook-api-internal:8000` instead of the public URL; create the network once on the same Docker host. PostgreSQL and Redis stay on the API's default network only. Do not add the shared link network to trusted proxy ranges.

## Testing & Quality

```bash
docker compose exec api python -m pytest -v
docker compose exec api ruff check app tests
docker compose exec api ruff format --check app tests
```

## License & Security

- Original source code is licensed under the MIT License in [LICENSE](LICENSE); third-party content is documented in [NOTICE](NOTICE).
- Python dependencies are pinned with SHA-256 hashes in [api/requirements.txt](api/requirements.txt) and [api/requirements-dev.txt](api/requirements-dev.txt).
- Pushing a semantic version tag (`v1.0.0`) runs [.github/workflows/release.yml](.github/workflows/release.yml) to build and publish a multi-arch image (`linux/amd64`, `linux/arm64`) to `ghcr.io/himel-studio/the-playbook-api`.
- The project threat model is documented in [THREAT-MODEL.md](THREAT-MODEL.md).
