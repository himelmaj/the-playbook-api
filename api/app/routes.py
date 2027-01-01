import math
import random
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response, status
from sqlalchemy import func, text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import CacheClient, get_cache, make_etag
from app.config import Settings, get_settings
from app.db import get_session
from app.json_codec import dump_json
from app.models import (
    CategorySummary,
    ErrorResponse,
    HealthResponse,
    PaginatedPlays,
    PaginationMeta,
    Play,
    PlaybookStats,
    PlayPublic,
    PlayRankItem,
    SortField,
    SortOrder,
)

router = APIRouter()

_MAX_PG_INT32 = 2_147_483_647
_HEALTH_CACHE_TTL_SECONDS = 2.0
_health_cache: tuple[float, bool, bool] | None = None


def reset_health_cache() -> None:
    global _health_cache
    _health_cache = None


def _validate_rate_bounds(min_rate: float | None, max_rate: float | None) -> None:
    if min_rate is not None and max_rate is not None and min_rate > max_rate:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="min_success_rate must be less than or equal to max_success_rate.",
        )


def _etag_matches(request: Request, etag: str) -> bool:
    inm = request.headers.get("if-none-match")
    if not inm:
        return False
    return any(tag.strip() in {etag, "*"} for tag in inm.split(","))


def _cached_json_response(
    request: Request,
    payload: bytes,
    *,
    cache_status: str,
    max_age: int,
) -> Response:
    etag = make_etag(payload)
    headers = {
        "X-Cache": cache_status,
        "Cache-Control": f"public, max-age={max_age}",
        "ETag": etag,
    }
    if _etag_matches(request, etag):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return Response(content=payload, media_type="application/json", headers=headers)


def _parse_exclude_slugs(exclude: str | None) -> set[str]:
    if not exclude:
        return set()
    return {item.strip().lower() for item in exclude.split(",") if item.strip()}


def _filter_catalog(
    catalog: list[dict[str, Any]],
    *,
    q: str | None = None,
    category: str | None = None,
    min_success_rate: float | None = None,
    max_success_rate: float | None = None,
    only_numeric_rate: bool = False,
    has_callouts: bool | None = None,
    exclude_slugs: set[str] | None = None,
) -> list[dict[str, Any]]:
    needle = q.strip().lower() if q else None
    category_lower = category.strip().lower() if category else None
    excluded = exclude_slugs or set()

    matched: list[dict[str, Any]] = []
    for item in catalog:
        if category_lower is not None and (item.get("category") or "").lower() != category_lower:
            continue

        rate = item.get("success_rate")
        if only_numeric_rate and rate is None:
            continue
        if min_success_rate is not None and (rate is None or float(rate) < min_success_rate):
            continue
        if max_success_rate is not None and (rate is None or float(rate) > max_success_rate):
            continue

        if has_callouts is True and not item.get("callouts"):
            continue
        if has_callouts is False and item.get("callouts"):
            continue

        if excluded and str(item.get("slug", "")).lower() in excluded:
            continue

        if needle is not None:
            haystack = (
                item.get("title") or "",
                item.get("slug") or "",
                item.get("category") or "",
                item.get("attracts") or "",
                item.get("requirements") or "",
            )
            if not any(needle in field.lower() for field in haystack):
                continue

        matched.append(item)

    return matched


def _sort_catalog(
    items: list[dict[str, Any]],
    sort_by: SortField,
    sort_order: SortOrder,
) -> list[dict[str, Any]]:
    descending = sort_order == SortOrder.DESC
    if sort_by == SortField.ID:
        return sorted(items, key=lambda item: int(item["id"]), reverse=descending)

    by_id = sorted(items, key=lambda item: int(item["id"]))
    if sort_by == SortField.TITLE:
        return sorted(by_id, key=lambda item: str(item["title"]).lower(), reverse=descending)

    with_rate = [item for item in by_id if item.get("success_rate") is not None]
    without_rate = [item for item in by_id if item.get("success_rate") is None]
    with_rate.sort(key=lambda item: float(item["success_rate"]), reverse=descending)
    return with_rate + without_rate


async def _fetch_categories(session: AsyncSession) -> list[CategorySummary]:
    stmt = (
        select(
            Play.category,
            Play.category_subtitle,
            func.count(Play.id).label("play_count"),
            func.avg(Play.success_rate).label("avg_success_rate"),
        )
        .where(Play.category.is_not(None))
        .group_by(Play.category, Play.category_subtitle)
        .order_by(Play.category.asc())
    )
    rows = (await session.exec(stmt)).all()
    return [
        CategorySummary(
            category=row.category,
            category_subtitle=row.category_subtitle,
            play_count=int(row.play_count),
            avg_success_rate=(
                round(float(row.avg_success_rate), 2) if row.avg_success_rate is not None else None
            ),
        )
        for row in rows
    ]


async def _get_cached_catalog(
    session: AsyncSession, cache: CacheClient
) -> tuple[list[dict[str, Any]], str]:
    cache_key = cache.make_key("plays:catalog")
    cached = await cache.get_json(cache_key)
    if isinstance(cached, list):
        return cached, "HIT"

    rows = (await session.exec(select(Play).order_by(Play.id.asc()))).all()
    catalog = [PlayPublic.model_validate(row).model_dump(mode="json") for row in rows]
    await cache.set_json(cache_key, catalog)
    return catalog, "MISS"


@router.get(
    "/plays/random",
    response_model=PlayPublic,
    tags=["Plays"],
    summary="Get a random play",
    description=(
        "Return a random play from The Playbook, optionally filtered by category, numeric "
        "success_rate range, and excluded slugs."
    ),
    responses={
        404: {"model": ErrorResponse, "description": "No play matches the provided filters."},
        422: {"model": ErrorResponse, "description": "Invalid query filter parameters."},
    },
)
async def get_random_play(
    category: str | None = Query(
        default=None,
        min_length=1,
        max_length=120,
        description="Filter by exact category name (case-insensitive).",
    ),
    min_success_rate: float | None = Query(
        default=None,
        ge=0.0,
        le=100.0,
        description="Minimum numeric success_rate percentage (inclusive).",
    ),
    max_success_rate: float | None = Query(
        default=None,
        ge=0.0,
        le=100.0,
        description="Maximum numeric success_rate percentage (inclusive).",
    ),
    only_numeric_rate: bool = Query(
        default=False,
        description="Restrict selection to plays with a numeric success_rate.",
    ),
    exclude: str | None = Query(
        default=None,
        max_length=500,
        description="Comma-separated slugs to exclude from random selection.",
    ),
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> Response:
    _validate_rate_bounds(min_success_rate, max_success_rate)
    excluded = _parse_exclude_slugs(exclude)

    catalog, cache_status = await _get_cached_catalog(session, cache)
    candidates = _filter_catalog(
        catalog,
        category=category,
        min_success_rate=min_success_rate,
        max_success_rate=max_success_rate,
        only_numeric_rate=only_numeric_rate,
        exclude_slugs=excluded,
    )

    if not candidates:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No play matches the requested filters.",
        )

    chosen = random.choice(candidates)
    return Response(
        content=dump_json(chosen),
        media_type="application/json",
        headers={
            "Cache-Control": "no-store",
            "X-Robots-Tag": "noindex, nofollow",
            "X-Cache": cache_status,
        },
    )


@router.get(
    "/plays",
    response_model=PaginatedPlays,
    tags=["Plays"],
    summary="List and filter plays",
    description=(
        "Return a paginated list of plays with text search, category filter, numeric success_rate "
        "range filter, sorting, ETag support, and Redis caching."
    ),
    responses={
        304: {"description": "Not Modified (ETag matched)."},
        422: {"model": ErrorResponse, "description": "Invalid query filter parameters."},
    },
)
async def list_plays(
    request: Request,
    page: int = Query(default=1, ge=1, le=1000, description="1-based page number."),
    per_page: int = Query(default=15, ge=1, le=100, description="Items per page (1-100)."),
    q: str | None = Query(
        default=None,
        min_length=1,
        max_length=120,
        description=(
            "Case-insensitive search across title, slug, category, attracts, and requirements."
        ),
    ),
    category: str | None = Query(
        default=None,
        min_length=1,
        max_length=120,
        description="Filter by exact category name (case-insensitive).",
    ),
    min_success_rate: float | None = Query(
        default=None,
        ge=0.0,
        le=100.0,
        description="Minimum numeric success_rate percentage (inclusive).",
    ),
    max_success_rate: float | None = Query(
        default=None,
        ge=0.0,
        le=100.0,
        description="Maximum numeric success_rate percentage (inclusive).",
    ),
    only_numeric_rate: bool = Query(
        default=False,
        description="Exclude plays with a non-numeric success_rate.",
    ),
    has_callouts: bool | None = Query(
        default=None,
        description="Filter plays that have (true) or do not have (false) callout boxes.",
    ),
    sort_by: SortField = Query(default=SortField.ID, description="Sort column."),
    sort_order: SortOrder = Query(default=SortOrder.ASC, description="Sort direction."),
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> Response:
    _validate_rate_bounds(min_success_rate, max_success_rate)
    catalog, cache_status = await _get_cached_catalog(session, cache)

    filtered = _filter_catalog(
        catalog,
        q=q,
        category=category,
        min_success_rate=min_success_rate,
        max_success_rate=max_success_rate,
        only_numeric_rate=only_numeric_rate,
        has_callouts=has_callouts,
    )
    ordered = _sort_catalog(filtered, sort_by, sort_order)

    total = len(ordered)
    total_pages = math.ceil(total / per_page) if total > 0 else 0
    start = (page - 1) * per_page
    page_items = ordered[start : start + per_page]

    payload = {
        "data": page_items,
        "meta": PaginationMeta(
            page=page,
            per_page=per_page,
            total=total,
            total_pages=total_pages,
            has_next=page < total_pages,
            has_prev=page > 1 and total_pages > 0,
        ).model_dump(mode="json"),
    }
    raw = dump_json(payload)
    return _cached_json_response(request, raw, cache_status=cache_status, max_age=60)


@router.get(
    "/plays/{identifier}",
    response_model=PlayPublic,
    tags=["Plays"],
    summary="Get a play by ID or slug",
    description=(
        "Retrieve a single play by its numeric ID (e.g. 1) or unique slug (e.g. the-snasa)."
    ),
    responses={
        304: {"description": "Not Modified (ETag matched)."},
        404: {"model": ErrorResponse, "description": "Play not found."},
    },
)
async def get_play(
    request: Request,
    identifier: str = Path(
        min_length=1,
        max_length=160,
        description="Numeric play ID or slug.",
    ),
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> Response:
    cleaned = identifier.strip()
    catalog, cache_status = await _get_cached_catalog(session, cache)

    matched: dict[str, Any] | None = None
    if cleaned.isascii() and cleaned.isdigit():
        play_id = int(cleaned)
        if 1 <= play_id <= _MAX_PG_INT32:
            matched = next((item for item in catalog if int(item["id"]) == play_id), None)
    else:
        slug_lower = cleaned.lower()
        matched = next(
            (item for item in catalog if str(item["slug"]).lower() == slug_lower),
            None,
        )

    if matched is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Play '{identifier}' not found.",
        )

    raw = dump_json(matched)
    return _cached_json_response(request, raw, cache_status=cache_status, max_age=300)


@router.get(
    "/categories",
    response_model=list[CategorySummary],
    tags=["Categories"],
    summary="List play categories",
    description=(
        "Return all play categories with their subtitle, play count, and average numeric "
        "success_rate."
    ),
    responses={304: {"description": "Not Modified (ETag matched)."}},
)
async def list_categories(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> Response:
    cache_key = cache.make_key("categories:list")
    cached_bytes = await cache.get_bytes(cache_key)
    if cached_bytes is not None:
        return _cached_json_response(request, cached_bytes, cache_status="HIT", max_age=300)

    categories = await _fetch_categories(session)
    raw = dump_json([item.model_dump(mode="json") for item in categories])
    await cache.set_bytes(cache_key, raw)
    return _cached_json_response(request, raw, cache_status="MISS", max_age=300)


@router.get(
    "/stats",
    response_model=PlaybookStats,
    tags=["Analytics"],
    summary="Get The Playbook statistics",
    description=(
        "Return aggregate metrics across the catalog including average/min/max success_rate, "
        "top and lowest rated plays, and category breakdowns."
    ),
    responses={304: {"description": "Not Modified (ETag matched)."}},
)
async def get_stats(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> Response:
    cache_key = cache.make_key("stats:summary")
    cached_bytes = await cache.get_bytes(cache_key)
    if cached_bytes is not None:
        return _cached_json_response(request, cached_bytes, cache_status="HIT", max_age=300)

    agg = (
        await session.exec(
            select(
                func.count(Play.id).label("total_plays"),
                func.count(Play.success_rate).label("numeric_rate_count"),
                func.avg(Play.success_rate).label("avg_success_rate"),
                func.min(Play.success_rate).label("min_success_rate"),
                func.max(Play.success_rate).label("max_success_rate"),
            )
        )
    ).one()

    top_rows = (
        await session.exec(
            select(Play)
            .where(Play.success_rate.is_not(None))
            .order_by(Play.success_rate.desc(), Play.id.asc())
            .limit(5)
        )
    ).all()
    lowest_rows = (
        await session.exec(
            select(Play)
            .where(Play.success_rate.is_not(None))
            .order_by(Play.success_rate.asc(), Play.id.asc())
            .limit(5)
        )
    ).all()
    categories = await _fetch_categories(session)

    total_plays = int(agg.total_plays or 0)
    numeric_count = int(agg.numeric_rate_count or 0)

    def to_rank(play: Play) -> PlayRankItem:
        return PlayRankItem(
            id=int(play.id or 0),
            slug=play.slug,
            title=play.title,
            category=play.category,
            success_rate=float(play.success_rate or 0.0),
            success_rate_raw=play.success_rate_raw,
        )

    payload = PlaybookStats(
        total_plays=total_plays,
        numeric_rate_count=numeric_count,
        non_numeric_rate_count=total_plays - numeric_count,
        avg_success_rate=(
            round(float(agg.avg_success_rate), 2) if agg.avg_success_rate is not None else None
        ),
        min_success_rate=(
            round(float(agg.min_success_rate), 2) if agg.min_success_rate is not None else None
        ),
        max_success_rate=(
            round(float(agg.max_success_rate), 2) if agg.max_success_rate is not None else None
        ),
        top_plays=[to_rank(play) for play in top_rows],
        lowest_plays=[to_rank(play) for play in lowest_rows],
        categories=categories,
    )
    raw = dump_json(payload.model_dump(mode="json"))
    await cache.set_bytes(cache_key, raw)
    return _cached_json_response(request, raw, cache_status="MISS", max_age=300)


@router.get(
    "/health",
    response_model=HealthResponse,
    tags=["System"],
    summary="Service health check",
    description="Check PostgreSQL and Redis connectivity and report API version metadata.",
)
async def health_check(
    response: Response,
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
    settings: Settings = Depends(get_settings),
) -> HealthResponse:
    global _health_cache
    now = time.monotonic()
    if _health_cache is not None and now - _health_cache[0] < _HEALTH_CACHE_TTL_SECONDS:
        _, db_ok, cache_ok = _health_cache
    else:
        db_ok = True
        try:
            await session.exec(text("SELECT 1"))
        except Exception:
            db_ok = False

        cache_ok = await cache.ping()
        _health_cache = (now, db_ok, cache_ok)

    if not db_ok:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE

    overall = "ok" if db_ok and cache_ok else ("degraded" if db_ok else "error")
    return HealthResponse(
        status=overall,
        version=settings.api_version,
        api_version="v1",
        database="ok" if db_ok else "error",
        cache="ok" if cache_ok else "degraded",
    )
