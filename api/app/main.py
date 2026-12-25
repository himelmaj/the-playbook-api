import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from app.cache import cache
from app.config import Settings, get_settings
from app.db import engine
from app.routes import router as v1_router
from app.security import SecurityAndRateLimitMiddleware
from app.seo import seo_router

logger = logging.getLogger(__name__)

API_DESCRIPTION = """
Structured REST API for *The Playbook* (**Barney Stinson** / *How I Met Your Mother*).

Each play includes category metadata, requirements, preparation time, drawbacks, numbered steps,
callouts (`NOTE` / `CAUTION`), and footnotes. `success_rate` is normalized to a real number
(`0–100`) for filtering and sorting while preserving the original text in `success_rate_raw`.

Versioned under `/api/v1` (`X-API-Version: v1`) and powered by **FastAPI + SQLModel + PostgreSQL
+ Redis** (`X-Cache: HIT | MISS`, `X-RateLimit-*`).
"""

OPENAPI_TAGS = [
    {
        "name": "Plays",
        "description": (
            "Query, search, sort, and filter plays by category, callouts, or numeric "
            "`success_rate`, or fetch a random play."
        ),
    },
    {
        "name": "Categories",
        "description": "Play categories with play counts and average `success_rate`.",
    },
    {
        "name": "Analytics",
        "description": "Catalog-wide statistics and highest/lowest `success_rate` rankings.",
    },
    {
        "name": "System",
        "description": "Service health, PostgreSQL/Redis connectivity, and active API version.",
    },
]


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


def _configure_logging(settings: Settings) -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    if settings.log_format.lower() == "json":
        handler = logging.StreamHandler()
        handler.setFormatter(JsonLogFormatter())
        root.handlers = [handler]
    else:
        logging.basicConfig(level=level)


def _resolve_assets_dir() -> Path | None:
    for candidate in (Path("/app/assets"), Path("assets"), Path("../assets")):
        if candidate.is_dir():
            return candidate
    return None


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    await cache.connect()
    try:
        yield
    finally:
        await cache.close()
        await engine.dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    _configure_logging(settings)

    application = FastAPI(
        title=settings.app_name,
        summary="Structured REST API for The Playbook (Barney Stinson / How I Met Your Mother).",
        version=settings.api_version,
        description=API_DESCRIPTION.strip(),
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    application.add_middleware(GZipMiddleware, minimum_size=500)
    application.add_middleware(SecurityAndRateLimitMiddleware, cache=cache, settings=settings)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "HEAD", "OPTIONS"],
        allow_headers=["*"],
    )
    if settings.allowed_hosts and settings.allowed_hosts != ["*"]:
        application.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)

    def _req_id(request: Request) -> str | None:
        return getattr(request.state, "request_id", None)

    @application.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "detail": exc.detail,
                "status": exc.status_code,
                "path": request.url.path,
                "request_id": _req_id(request),
            },
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={
                "detail": "Validation failed",
                "status": status.HTTP_422_UNPROCESSABLE_CONTENT,
                "path": request.url.path,
                "request_id": _req_id(request),
                "errors": exc.errors(),
            },
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception(
            "Unhandled error request_id=%s path=%s: %s", _req_id(request), request.url.path, exc
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "Internal server error",
                "status": status.HTTP_500_INTERNAL_SERVER_ERROR,
                "path": request.url.path,
                "request_id": _req_id(request),
            },
        )

    assets_dir = _resolve_assets_dir()
    if assets_dir is not None:
        application.mount("/static", StaticFiles(directory=assets_dir), name="static")

    application.include_router(v1_router, prefix=settings.api_prefix)
    application.include_router(seo_router)

    return application


app = create_app()
