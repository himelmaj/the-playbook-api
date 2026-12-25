# Playbook API — The Playbook REST API (Barney Stinson / HIMYM)

<p align="center">
  <img src="assets/the-playbook.jpg" alt="Barney Stinson sosteniendo The Playbook de How I Met Your Mother" width="420" />
</p>

<p align="center">
  <a href="https://github.com/himelmaj/playbook-api/actions/workflows/ci.yml">
    <img src="https://github.com/himelmaj/playbook-api/actions/workflows/ci.yml/badge.svg?branch=master" alt="CI" />
  </a>
  <img src="https://img.shields.io/badge/version-1.0.0-0ea5e9?style=flat-square" alt="Version 1.0.0" />
  <img src="https://img.shields.io/badge/Python-3.13-3776ab?style=flat-square&logo=python&logoColor=white" alt="Python 3.13" />
  <img src="https://img.shields.io/badge/FastAPI-OpenAPI%203.1-009688?style=flat-square&logo=fastapi&logoColor=white" alt="FastAPI" />
  <img src="https://img.shields.io/badge/SQLModel-Async-7c3aed?style=flat-square" alt="SQLModel" />
  <img src="https://img.shields.io/badge/PostgreSQL-17-336791?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL 17" />
  <img src="https://img.shields.io/badge/Redis-7-dc382d?style=flat-square&logo=redis&logoColor=white" alt="Redis 7" />
  <img src="https://img.shields.io/badge/Docker-Compose-2496ed?style=flat-square&logo=docker&logoColor=white" alt="Docker Compose" />
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/License-MIT-22c55e?style=flat-square" alt="MIT License" />
  </a>
</p>

API REST pública y versionada (`v1`) con las jugadas de ***The Playbook***, el libro humorístico de **Barney Stinson** en *How I Met Your Mother* (*HIMYM*).

Cada jugada está estructurada en JSON con categoría, ficha técnica, pasos numerados, recuadros (`NOTE` / `CAUTION`), tablas, secciones *Why Does This Work?* y notas al pie. El campo `success_rate` está normalizado como número real (`0.0`–`100.0`) para filtrar y ordenar, manteniendo el texto original en `success_rate_raw`.

> [!NOTE]
> Proyecto personal y de aprendizaje. Antes de publicar el texto completo en abierto, revisa los derechos de autor de la obra original.

## Cómo usarlo

Requisitos: **Docker** y **Docker Compose**.

```bash
git clone https://github.com/himelmaj/playbook-api.git
cd playbook-api
docker compose up -d --build
```

Al arrancar, la API crea las tablas e índices con SQLModel e importa automáticamente las **36 jugadas** de [data/plays.json](data/plays.json).

- **Landing:** `http://localhost:8000/`
- **Swagger UI:** `http://localhost:8000/docs`
- **ReDoc:** `http://localhost:8000/redoc`
- **OpenAPI 3.1:** `http://localhost:8000/openapi.json`

Para detener los contenedores:

```bash
docker compose down
```

## Ejemplos de uso

```bash
curl "http://localhost:8000/api/v1/plays/random"
curl "http://localhost:8000/api/v1/plays/random?min_success_rate=60&exclude=the-snasa"
curl "http://localhost:8000/api/v1/plays?min_success_rate=50&sort_by=success_rate&sort_order=desc"
curl "http://localhost:8000/api/v1/plays/the-naked-man"
curl "http://localhost:8000/api/v1/stats"
```

Ejemplo de respuesta de `GET /api/v1/plays/the-naked-man`:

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

Las respuestas de `/api/v1/*` incluyen `X-API-Version: v1`, `X-Process-Time-Ms`, cabeceras de seguridad HTTP, `X-RateLimit-*` (60 req/min por IP en Redis), `ETag` (`304 Not Modified`) y `X-Cache: HIT | MISS`.

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET` | `/api/v1/plays` | Listado paginado con `q`, `category`, `min_success_rate`, `max_success_rate`, `only_numeric_rate`, `has_callouts`, `sort_by` y `sort_order`. |
| `GET` | `/api/v1/plays/random` | Jugada aleatoria filtrable por `category`, `success_rate` y `exclude` (`no-store`, `noindex`). |
| `GET` | `/api/v1/plays/{identifier}` | Detalle completo por `id` o `slug`. |
| `GET` | `/api/v1/categories` | Categorías con conteo y media de `success_rate`. |
| `GET` | `/api/v1/stats` | Estadísticas globales y top 5 mayor y menor `success_rate`. |
| `GET` | `/api/v1/health` | Estado de la API, PostgreSQL y Redis. |

## Configuración

Puedes copiar [.env.example](.env.example) a `.env` para personalizar los valores principales:

| Variable | Por defecto | Uso |
| --- | --- | --- |
| `API_PORT` | `8000` | Puerto público del contenedor de la API. |
| `PUBLIC_BASE_URL` | `http://localhost:8000` | URL base HTTPS para canonicals, `robots.txt`, `sitemap.xml` y HSTS. |
| `RATE_LIMIT_REQUESTS` | `60` | Máximo de peticiones por IP en cada ventana (`RATE_LIMIT_WINDOW_SECONDS`). |
| `TRUST_PROXY_HEADERS` | `false` | Activar (`true`) solo detrás de un proxy inverso de confianza. |
| `TRUSTED_PROXIES` | `["127.0.0.1/32","::1/128"]` | CIDRs/IPs de tu proxy inverso desde los que se aceptan `X-Forwarded-For` / `X-Real-IP`. |
| `CACHE_TTL_SECONDS` | `300` | TTL de la caché Redis en segundos. |
| `ALLOWED_HOSTS` | `["*"]` | Lista de hosts permitidos (`TrustedHostMiddleware`). |
| `UVICORN_WORKERS` | `2` | Número de workers de Uvicorn. |

## Despliegue en producción

Usa [docker-compose.prod.yml](docker-compose.prod.yml) con una imagen de producción sin dependencias de desarrollo (`target: production`), sistema de archivos de solo lectura, rotación de logs, PostgreSQL/Redis aislados internamente y Redis con contraseña:

```bash
cp .env.prod.example .env
docker compose -f docker-compose.prod.yml up -d --build
```

Detrás de Nginx, Caddy, Traefik o Coolify con HTTPS, configura `PUBLIC_BASE_URL=https://tu-dominio.com` y `ALLOWED_HOSTS=["tu-dominio.com"]` para activar HSTS, URLs canónicas y `sitemap.xml` HTTPS.

## Tests y calidad

```bash
docker compose exec api pytest -v
docker compose exec api ruff check app tests
docker compose exec api ruff format --check app tests
```

## Licencia y seguridad

- El código fuente se publica bajo licencia MIT en [LICENSE](LICENSE) (ver aviso sobre derechos de autor de terceros antes de publicar el contenido del libro en abierto).
- Las dependencias Python están fijadas con hashes SHA-256 en [api/requirements.txt](api/requirements.txt) y [api/requirements-dev.txt](api/requirements-dev.txt).
- Al publicar un tag semántico (`v1.0.0`), [.github/workflows/release.yml](.github/workflows/release.yml) construye y publica la imagen multi-arquitectura en `ghcr.io/himelmaj/playbook-api`.
- El modelo de amenazas del proyecto vive en [THREAT-MODEL.md](THREAT-MODEL.md).
