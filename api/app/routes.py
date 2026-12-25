import math
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response, status
from sqlalchemy import asc, desc, func, or_, text
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import CacheClient, get_cache
from app.config import Settings, get_settings
from app.db import get_session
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


def _validate_rate_bounds(min_rate: float | None, max_rate: float | None) -> None:
    if min_rate is not None and max_rate is not None and min_rate > max_rate:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="min_success_rate must be less than or equal to max_success_rate.",
        )


def _apply_filters(
    stmt: Any,
    *,
    q: str | None = None,
    category: str | None = None,
    min_success_rate: float | None = None,
    max_success_rate: float | None = None,
    only_numeric_rate: bool = False,
    has_callouts: bool | None = None,
) -> Any:
    if q:
        pattern = f"%{q.strip()}%"
        stmt = stmt.where(
            or_(
                Play.title.ilike(pattern),
                Play.slug.ilike(pattern),
                Play.category.ilike(pattern),
                Play.attracts.ilike(pattern),
                Play.requirements.ilike(pattern),
            )
        )

    if category:
        stmt = stmt.where(Play.category.ilike(category.strip()))

    if only_numeric_rate:
        stmt = stmt.where(Play.success_rate.is_not(None))

    if min_success_rate is not None:
        stmt = stmt.where(Play.success_rate.is_not(None), Play.success_rate >= min_success_rate)

    if max_success_rate is not None:
        stmt = stmt.where(Play.success_rate.is_not(None), Play.success_rate <= max_success_rate)

    if has_callouts is True:
        stmt = stmt.where(func.jsonb_array_length(Play.callouts) > 0)
    elif has_callouts is False:
        stmt = stmt.where(func.jsonb_array_length(Play.callouts) == 0)

    return stmt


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


@router.get(
    "/plays/random",
    response_model=PlayPublic,
    tags=["Plays"],
    summary="Get a random play",
    description=(
        "Return a random play from The Playbook, optionally filtered by category and numeric "
        "success_rate range."
    ),
    responses={
        404: {"model": ErrorResponse, "description": "No play matches the provided filters."},
        422: {"model": ErrorResponse, "description": "Invalid query filter parameters."},
    },
)
async def get_random_play(
    response: Response,
    category: str | None = Query(
        default=None,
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
    session: AsyncSession = Depends(get_session),
) -> PlayPublic:
    _validate_rate_bounds(min_success_rate, max_success_rate)
    stmt = _apply_filters(
        select(Play),
        category=category,
        min_success_rate=min_success_rate,
        max_success_rate=max_success_rate,
        only_numeric_rate=only_numeric_rate,
    )
    play = (await session.exec(stmt.order_by(func.random()).limit(1))).first()
    if play is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No play matches the requested filters.",
        )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return PlayPublic.model_validate(play)


@router.get(
    "/plays",
    response_model=PaginatedPlays,
    tags=["Plays"],
    summary="List and filter plays",
    description=(
        "Return a paginated list of plays with text search, category filter, numeric success_rate "
        "range filter, sorting, and Redis caching."
    ),
    responses={
        422: {"model": ErrorResponse, "description": "Invalid query filter parameters."},
    },
)
async def list_plays(
    response: Response,
    page: int = Query(default=1, ge=1, description="1-based page number."),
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
        description="Exclude plays whose book success rate is a non-numeric joke.",
    ),
    has_callouts: bool | None = Query(
        default=None,
        description="Filter plays that have (true) or do not have (false) callout boxes.",
    ),
    sort_by: SortField = Query(default=SortField.ID, description="Sort column."),
    sort_order: SortOrder = Query(default=SortOrder.ASC, description="Sort direction."),
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> PaginatedPlays:
    _validate_rate_bounds(min_success_rate, max_success_rate)
    cache_key = cache.make_key(
        "plays:list",
        page,
        per_page,
        (q or "").strip().lower(),
        (category or "").strip().lower(),
        min_success_rate,
        max_success_rate,
        only_numeric_rate,
        has_callouts,
        sort_by.value,
        sort_order.value,
    )
    cached = await cache.get_json(cache_key)
    if cached is not None:
        response.headers["X-Cache"] = "HIT"
        response.headers["Cache-Control"] = "public, max-age=60"
        return PaginatedPlays.model_validate(cached)

    filter_kwargs = {
        "q": q,
        "category": category,
        "min_success_rate": min_success_rate,
        "max_success_rate": max_success_rate,
        "only_numeric_rate": only_numeric_rate,
        "has_callouts": has_callouts,
    }
    total = int(
        (await session.exec(_apply_filters(select(func.count(Play.id)), **filter_kwargs))).one()
        or 0
    )

    column_map = {
        SortField.ID: Play.id,
        SortField.TITLE: Play.title,
        SortField.SUCCESS_RATE: Play.success_rate,
    }
    primary = column_map[sort_by]
    ordered = desc(primary) if sort_order == SortOrder.DESC else asc(primary)
    data_stmt = _apply_filters(select(Play), **filter_kwargs)
    if sort_by == SortField.SUCCESS_RATE:
        data_stmt = data_stmt.order_by(ordered.nulls_last(), Play.id.asc())
    elif sort_by == SortField.ID:
        data_stmt = data_stmt.order_by(ordered)
    else:
        data_stmt = data_stmt.order_by(ordered, Play.id.asc())

    rows = (await session.exec(data_stmt.offset((page - 1) * per_page).limit(per_page))).all()
    total_pages = math.ceil(total / per_page) if total > 0 else 0

    payload = PaginatedPlays(
        data=[PlayPublic.model_validate(row) for row in rows],
        meta=PaginationMeta(
            page=page,
            per_page=per_page,
            total=total,
            total_pages=total_pages,
            has_next=page < total_pages,
            has_prev=page > 1 and total_pages > 0,
        ),
    )
    await cache.set_json(cache_key, payload.model_dump(mode="json"))
    response.headers["X-Cache"] = "MISS"
    response.headers["Cache-Control"] = "public, max-age=60"
    return payload


@router.get(
    "/plays/{identifier}",
    response_model=PlayPublic,
    tags=["Plays"],
    summary="Get a play by ID or slug",
    description=(
        "Retrieve a single play by its numeric ID (e.g. 1) or unique slug (e.g. the-snasa)."
    ),
    responses={
        404: {"model": ErrorResponse, "description": "Play not found."},
    },
)
async def get_play(
    response: Response,
    identifier: str = Path(
        min_length=1,
        max_length=160,
        description="Numeric play ID or slug.",
    ),
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> PlayPublic:
    cleaned = identifier.strip()
    cache_key = cache.make_key("plays:detail", cleaned.lower())
    cached = await cache.get_json(cache_key)
    if cached is not None:
        response.headers["X-Cache"] = "HIT"
        response.headers["Cache-Control"] = "public, max-age=300"
        return PlayPublic.model_validate(cached)

    stmt = (
        select(Play).where(Play.id == int(cleaned))
        if cleaned.isdigit()
        else select(Play).where(Play.slug == cleaned.lower())
    )
    play = (await session.exec(stmt)).first()
    if play is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Play '{identifier}' not found.",
        )

    payload = PlayPublic.model_validate(play)
    await cache.set_json(cache_key, payload.model_dump(mode="json"))
    response.headers["X-Cache"] = "MISS"
    response.headers["Cache-Control"] = "public, max-age=300"
    return payload


@router.get(
    "/categories",
    response_model=list[CategorySummary],
    tags=["Categories"],
    summary="List play categories",
    description=(
        "Return all book sections/categories with their subtitle, play count, and average "
        "numeric success_rate."
    ),
)
async def list_categories(
    response: Response,
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> list[CategorySummary]:
    cache_key = cache.make_key("categories:list")
    cached = await cache.get_json(cache_key)
    if cached is not None:
        response.headers["X-Cache"] = "HIT"
        response.headers["Cache-Control"] = "public, max-age=300"
        return [CategorySummary.model_validate(item) for item in cached]

    categories = await _fetch_categories(session)
    await cache.set_json(cache_key, [item.model_dump(mode="json") for item in categories])
    response.headers["X-Cache"] = "MISS"
    response.headers["Cache-Control"] = "public, max-age=300"
    return categories


@router.get(
    "/stats",
    response_model=PlaybookStats,
    tags=["Analytics"],
    summary="Get Playbook statistics",
    description=(
        "Return aggregate metrics across the catalog including average/min/max success_rate, "
        "top and lowest rated plays, and category breakdowns."
    ),
)
async def get_stats(
    response: Response,
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
) -> PlaybookStats:
    cache_key = cache.make_key("stats:summary")
    cached = await cache.get_json(cache_key)
    if cached is not None:
        response.headers["X-Cache"] = "HIT"
        response.headers["Cache-Control"] = "public, max-age=300"
        return PlaybookStats.model_validate(cached)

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
    await cache.set_json(cache_key, payload.model_dump(mode="json"))
    response.headers["X-Cache"] = "MISS"
    response.headers["Cache-Control"] = "public, max-age=300"
    return payload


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
    db_ok = True
    try:
        await session.exec(text("SELECT 1"))
    except Exception:
        db_ok = False

    cache_ok = await cache.ping()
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
