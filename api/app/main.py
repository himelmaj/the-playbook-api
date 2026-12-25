import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response

from app.cache import cache
from app.config import get_settings
from app.db import engine
from app.routes import router as v1_router
from app.seo import seo_router

logger = logging.getLogger(__name__)

API_DESCRIPTION = """
API REST con las jugadas de *The Playbook* (el libro de **Barney Stinson** en
*How I Met Your Mother*).

Cada jugada incluye categoría, ficha técnica, pasos numerados, recuadros (`NOTE` / `CAUTION`) y
notas al pie. `success_rate` está normalizado a número real (`0–100`) para filtrar y ordenar,
conservando el texto literal en `success_rate_raw`.

Rutas bajo `/api/v1` (`X-API-Version: v1`) sobre **FastAPI + SQLModel + PostgreSQL + Redis**
(`X-Cache: HIT | MISS`).
"""

OPENAPI_TAGS = [
    {
        "name": "Plays",
        "description": (
            "Consulta, busca, ordena y filtra jugadas por categoría, recuadros o tasa de éxito "
            "numérica (`success_rate`), o pide una jugada aleatoria."
        ),
    },
    {
        "name": "Categories",
        "description": "Secciones del libro con conteo de jugadas y media de `success_rate`.",
    },
    {
        "name": "Analytics",
        "description": "Estadísticas globales y rankings de mayor y menor tasa de éxito.",
    },
    {
        "name": "System",
        "description": "Estado del servicio, conectividad con PostgreSQL/Redis y versión activa.",
    },
]


def _resolve_assets_dir() -> Path | None:
    for candidate in (Path("/app/assets"), Path("assets"), Path("../assets")):
        if candidate.is_dir():
            return candidate
    return None


class ApiMetadataMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = time.perf_counter()
        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.2f}"
        if request.url.path.startswith("/api/v1"):
            response.headers["X-API-Version"] = "v1"
        return response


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
    logging.basicConfig(level=getattr(logging, settings.log_level.upper(), logging.INFO))

    application = FastAPI(
        title=settings.app_name,
        summary="API REST estructurada de The Playbook (Barney Stinson / How I Met Your Mother).",
        version=settings.api_version,
        description=API_DESCRIPTION.strip(),
        openapi_tags=OPENAPI_TAGS,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    application.add_middleware(GZipMiddleware, minimum_size=500)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "HEAD", "OPTIONS"],
        allow_headers=["*"],
    )
    application.add_middleware(ApiMetadataMiddleware)

    @application.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.detail, "status": exc.status_code, "path": request.url.path},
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
                "errors": exc.errors(),
            },
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled error on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "Internal server error",
                "status": status.HTTP_500_INTERNAL_SERVER_ERROR,
                "path": request.url.path,
            },
        )

    assets_dir = _resolve_assets_dir()
    if assets_dir is not None:
        application.mount("/static", StaticFiles(directory=assets_dir), name="static")

    application.include_router(v1_router, prefix=settings.api_prefix)
    application.include_router(seo_router)

    return application


app = create_app()
