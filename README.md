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
</p>

API REST pública y versionada (`v1`) con las jugadas de ***The Playbook***, el libro humorístico de **Barney Stinson** en *How I Met Your Mother* (*HIMYM*).

Cada jugada está estructurada en JSON con categoría, ficha técnica, pasos numerados, recuadros (`NOTE` / `CAUTION`), tablas, secciones *Why Does This Work?* y notas al pie. El campo `success_rate` está normalizado como número real (`0.0`–`100.0`) para filtrar y ordenar, manteniendo el texto original en `success_rate_raw`.

> [!NOTE]
> Proyecto personal y de aprendizaje. Antes de publicar el texto completo del libro en abierto, revisa los derechos de autor de la obra original.

## Arranque rápido

Levanta PostgreSQL 17, Redis 7 y la API (`playbook-api:1.0.0`):

```bash
docker compose up -d --build
```

Al iniciar, SQLModel crea las tablas e índices e importa de forma idempotente las **36 jugadas** de [data/plays.json](data/plays.json).

- **Landing SEO:** `http://localhost:8000/`
- **Swagger UI:** `http://localhost:8000/docs`
- **ReDoc:** `http://localhost:8000/redoc`
- **OpenAPI 3.1:** `http://localhost:8000/openapi.json`
- **SEO técnico:** `/robots.txt` y `/sitemap.xml` (configura `PUBLIC_BASE_URL` en producción para URLs canónicas HTTPS)

## Endpoints (`v1`)

Las respuestas de `/api/v1/*` incluyen `X-API-Version: v1`, `X-Process-Time-Ms`, cabeceras de seguridad HTTP, `X-RateLimit-*` (60 req/min por IP en Redis), `ETag` (`304 Not Modified`) y `X-Cache: HIT | MISS`.

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET` | `/api/v1/plays` | Listado paginado con búsqueda (`q`), `category`, rango numérico (`min_success_rate`, `max_success_rate`), `only_numeric_rate`, `has_callouts` y ordenación (`sort_by`, `sort_order`). |
| `GET` | `/api/v1/plays/random` | Jugada aleatoria filtrable por `category`, `success_rate` y `exclude` (`no-store`, `noindex`). |
| `GET` | `/api/v1/plays/{identifier}` | Detalle completo por `id` o `slug` (ej. `/api/v1/plays/the-naked-man`). |
| `GET` | `/api/v1/categories` | Categorías con conteo y media de `success_rate`. |
| `GET` | `/api/v1/stats` | Estadísticas globales y top 5 mayor y menor `success_rate`. |
| `GET` | `/api/v1/health` | Estado de la API, PostgreSQL y Redis. |

## Tests y calidad

```bash
docker compose exec api pytest -v
docker compose exec api ruff check app tests
docker compose exec api ruff format --check app tests
```
