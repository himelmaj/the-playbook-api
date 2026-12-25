import json
from functools import lru_cache
from html import escape
from pathlib import Path
from string import Template

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import CacheClient, get_cache, make_etag
from app.config import Settings, get_settings
from app.db import get_session
from app.models import Play

seo_router = APIRouter(include_in_schema=False)

_LANDING_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "index.html"


@lru_cache(maxsize=1)
def _landing_template() -> Template:
    return Template(_LANDING_TEMPLATE_PATH.read_text(encoding="utf-8"))


def _base_url(settings: Settings) -> str:
    return settings.public_base_url.rstrip("/")


def _etag_matches(request: Request, etag: str) -> bool:
    inm = request.headers.get("if-none-match")
    if not inm:
        return False
    return any(tag.strip() in {etag, "*"} for tag in inm.split(","))


@seo_router.get("/", response_class=HTMLResponse)
async def landing_page(
    request: Request,
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
    settings: Settings = Depends(get_settings),
) -> Response:
    base = _base_url(settings)
    cache_key = cache.make_key("seo:landing", base, settings.api_version)
    cached_html = await cache.get_bytes(cache_key)
    if cached_html is not None:
        etag = make_etag(cached_html)
        headers = {"Cache-Control": "public, max-age=300", "X-Cache": "HIT", "ETag": etag}
        if _etag_matches(request, etag):
            return Response(status_code=304, headers=headers)
        return Response(content=cached_html, media_type="text/html; charset=utf-8", headers=headers)

    image_url = f"{base}/static/the-playbook.jpg"
    title = "Playbook API — The Playbook REST API (Barney Stinson / HIMYM)"
    description = (
        "Public FastAPI REST API for Barney Stinson's The Playbook (How I Met Your Mother): "
        "numeric success_rate filtering, search, analytics, and OpenAPI 3.1 docs."
    )

    plays = (
        await session.exec(
            select(Play.slug, Play.title, Play.success_rate_raw).order_by(Play.id.asc()).limit(6)
        )
    ).all()

    play_rows = "".join(
        f'<tr><td><a href="/api/v1/plays/{escape(row.slug)}">{escape(row.title)}</a></td>'
        f'<td class="mono muted">{escape(row.success_rate_raw)}</td></tr>'
        for row in plays
    )

    structured_data = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "WebAPI",
            "name": settings.app_name,
            "description": description,
            "url": f"{base}/",
            "documentation": f"{base}/docs",
            "image": image_url,
            "provider": {
                "@type": "Organization",
                "name": settings.app_name,
                "url": f"{base}/",
            },
            "termsOfService": f"{base}/docs",
        },
        ensure_ascii=False,
    ).replace("<", "\\u003c")

    html = _landing_template().substitute(
        title=escape(title),
        description=escape(description),
        canonical_url=escape(f"{base}/"),
        site_name=escape(settings.app_name),
        image_url=escape(image_url),
        structured_data=structured_data,
        api_version=escape(settings.api_version),
        play_rows=play_rows,
    )

    raw_html = html.encode("utf-8")
    await cache.set_bytes(cache_key, raw_html, ttl=300)
    etag = make_etag(raw_html)
    headers = {"Cache-Control": "public, max-age=300", "X-Cache": "MISS", "ETag": etag}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=raw_html, media_type="text/html; charset=utf-8", headers=headers)


@seo_router.get("/robots.txt", response_class=PlainTextResponse)
async def robots_txt(settings: Settings = Depends(get_settings)) -> PlainTextResponse:
    base = _base_url(settings)
    content = "\n".join(
        [
            "User-agent: *",
            "Allow: /",
            "Disallow: /api/v1/plays/random",
            f"Sitemap: {base}/sitemap.xml",
            "",
        ]
    )
    return PlainTextResponse(content=content, headers={"Cache-Control": "public, max-age=3600"})


@seo_router.get("/sitemap.xml")
async def sitemap_xml(
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
    settings: Settings = Depends(get_settings),
) -> Response:
    base = _base_url(settings)
    cache_key = cache.make_key("seo:sitemap", base)
    cached = await cache.get_bytes(cache_key)
    if cached is not None:
        return Response(
            content=cached,
            media_type="application/xml",
            headers={"Cache-Control": "public, max-age=3600", "X-Cache": "HIT"},
        )

    rows = (await session.exec(select(Play.slug, Play.updated_at).order_by(Play.id.asc()))).all()

    static_urls = [
        (f"{base}/", "1.0", "weekly"),
        (f"{base}/docs", "0.9", "weekly"),
        (f"{base}/redoc", "0.8", "weekly"),
        (f"{base}/api/v1/plays", "0.8", "weekly"),
        (f"{base}/api/v1/categories", "0.7", "weekly"),
        (f"{base}/api/v1/stats", "0.7", "weekly"),
    ]

    entries = [
        (
            f"<url><loc>{escape(loc)}</loc><changefreq>{freq}</changefreq>"
            f"<priority>{prio}</priority></url>"
        )
        for loc, prio, freq in static_urls
    ]

    for row in rows:
        lastmod = (
            f"<lastmod>{row.updated_at.date().isoformat()}</lastmod>" if row.updated_at else ""
        )
        entries.append(
            f"<url><loc>{escape(base)}/api/v1/plays/{escape(row.slug)}</loc>"
            f"{lastmod}<changefreq>monthly</changefreq><priority>0.6</priority></url>"
        )

    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(entries)
        + "\n</urlset>\n"
    )
    raw_xml = xml.encode("utf-8")
    await cache.set_bytes(cache_key, raw_xml, ttl=3600)
    return Response(
        content=raw_xml,
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=3600", "X-Cache": "MISS"},
    )
