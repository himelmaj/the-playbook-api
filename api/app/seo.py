import json
from functools import lru_cache
from html import escape
from pathlib import Path
from string import Template
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi import Path as FastAPIPath
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import CacheClient, get_cache, make_etag
from app.config import Settings, get_settings
from app.db import get_session
from app.routes import _get_cached_catalog

seo_router = APIRouter(include_in_schema=False)

_TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
_REPO_URL = "https://github.com/himelmaj/playbook-api"
_LICENSE_URL = f"{_REPO_URL}/blob/master/LICENSE"


@lru_cache(maxsize=2)
def _load_template(name: str) -> Template:
    return Template((_TEMPLATES_DIR / name).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _load_favicon_bytes() -> bytes | None:
    for candidate in (
        Path("/app/assets/favicon.svg"),
        Path("assets/favicon.svg"),
        Path("../assets/favicon.svg"),
    ):
        if candidate.is_file():
            return candidate.read_bytes()
    return None


def _base_url(settings: Settings) -> str:
    return settings.public_base_url.rstrip("/")


def _etag_matches(request: Request, etag: str) -> bool:
    inm = request.headers.get("if-none-match")
    if not inm:
        return False
    return any(tag.strip() in {etag, "*"} for tag in inm.split(","))


def _render_extra_blocks(play: dict[str, Any]) -> str:
    blocks: list[str] = []

    bummers = play.get("bummers") or []
    if bummers:
        items = "".join(f"<li>{escape(str(item))}</li>" for item in bummers)
        blocks.append(f'<section><h2>Bummers</h2><ul class="facts">{items}</ul></section>')

    callouts = play.get("callouts") or []
    if callouts:
        parts = []
        for callout in callouts:
            kind = escape(str(callout.get("type") or "NOTE"))
            text_val = escape(str(callout.get("text") or ""))
            parts.append(f"<li><strong>{kind}:</strong> {text_val}</li>")
        joined = "".join(parts)
        blocks.append(
            f'<section><h2>Notes &amp; Cautions</h2><ul class="facts">{joined}</ul></section>'
        )

    extras = play.get("extra_sections") or []
    for section in extras:
        heading = escape(str(section.get("heading") or "Extra"))
        body_parts: list[str] = []
        text_val = section.get("text")
        if text_val:
            body_parts.append(f"<p>{escape(str(text_val))}</p>")
        extra_items = section.get("items") or []
        if extra_items:
            li = "".join(f"<li>{escape(str(item))}</li>" for item in extra_items)
            body_parts.append(f'<ul class="facts">{li}</ul>')
        if body_parts:
            blocks.append(f"<section><h2>{heading}</h2>{''.join(body_parts)}</section>")

    footnotes = play.get("footnotes") or []
    if footnotes:
        notes = "".join(
            f"<li><strong>{escape(str(fn.get('marker') or '*'))}</strong> "
            f"{escape(str(fn.get('text') or ''))}</li>"
            for fn in footnotes
        )
        blocks.append(f'<section><h2>Footnotes</h2><ul class="facts">{notes}</ul></section>')

    return "".join(blocks)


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
    title = "The Playbook REST API — Barney Stinson HIMYM JSON API"
    description = (
        "Free REST API for Barney Stinson's The Playbook (HIMYM). Filter 36 plays by numeric "
        "success rate, search, or fetch a random play with OpenAPI docs."
    )

    catalog, _ = await _get_cached_catalog(session, cache)

    play_rows = "".join(
        f'<tr><td><a href="/plays/{escape(str(item["slug"]))}">'
        f"{escape(str(item['title']))}</a></td>"
        f'<td class="mono muted">{escape(str(item.get("success_rate_raw") or ""))}</td></tr>'
        for item in catalog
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
            "isAccessibleForFree": True,
            "license": _LICENSE_URL,
            "sameAs": _REPO_URL,
            "provider": {
                "@type": "Organization",
                "name": settings.app_name,
                "url": f"{base}/",
            },
        },
        ensure_ascii=False,
    ).replace("<", "\\u003c")

    html = _load_template("index.html").substitute(
        title=escape(title),
        description=escape(description),
        canonical_url=escape(f"{base}/"),
        base_url=escape(base),
        site_name=escape(settings.app_name),
        image_url=escape(image_url),
        structured_data=structured_data,
        api_version=escape(settings.api_version),
        play_count=str(len(catalog)),
        play_rows=play_rows,
    )

    raw_html = html.encode("utf-8")
    await cache.set_bytes(cache_key, raw_html, ttl=300)
    etag = make_etag(raw_html)
    headers = {"Cache-Control": "public, max-age=300", "X-Cache": "MISS", "ETag": etag}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=raw_html, media_type="text/html; charset=utf-8", headers=headers)


@seo_router.get("/plays/{slug}", response_class=HTMLResponse)
async def play_detail_page(
    request: Request,
    slug: str = FastAPIPath(min_length=1, max_length=160),
    session: AsyncSession = Depends(get_session),
    cache: CacheClient = Depends(get_cache),
    settings: Settings = Depends(get_settings),
) -> Response:
    cleaned = slug.strip().lower()
    catalog, cache_status = await _get_cached_catalog(session, cache)
    play = next((item for item in catalog if str(item["slug"]).lower() == cleaned), None)
    if play is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Play '{slug}' not found.",
        )

    base = _base_url(settings)
    canonical_url = f"{base}/plays/{play['slug']}"
    image_url = f"{base}/static/the-playbook.jpg"
    play_title = str(play["title"])
    category = str(play.get("category") or "The Playbook")
    success_rate_raw = str(play.get("success_rate_raw") or "Unknown")

    title = f"{play_title} — The Playbook REST API"
    raw_description = (
        f"{play_title} ({category}): {success_rate_raw} success rate, requirements, prep time, "
        "and steps from The Playbook API."
    )
    description = (
        raw_description[:157].rstrip() + "..." if len(raw_description) > 160 else raw_description
    )

    steps = play.get("steps") or []
    steps_html = "".join(f"<li>{escape(str(step.get('text') or ''))}</li>" for step in steps)

    structured_data = json.dumps(
        {
            "@context": "https://schema.org",
            "@type": "Article",
            "headline": play_title,
            "description": description,
            "url": canonical_url,
            "image": image_url,
            "isPartOf": {
                "@type": "WebSite",
                "name": settings.app_name,
                "url": f"{base}/",
            },
        },
        ensure_ascii=False,
    ).replace("<", "\\u003c")

    html = _load_template("play.html").substitute(
        title=escape(title),
        description=escape(description),
        canonical_url=escape(canonical_url),
        base_url=escape(base),
        site_name=escape(settings.app_name),
        image_url=escape(image_url),
        structured_data=structured_data,
        slug=escape(str(play["slug"])),
        category=escape(category),
        play_title=escape(play_title),
        success_rate_raw=escape(success_rate_raw),
        attracts=escape(str(play.get("attracts") or "")),
        requirements=escape(str(play.get("requirements") or "")),
        prep_time=escape(str(play.get("prep_time") or "")),
        steps_html=steps_html,
        extra_blocks=_render_extra_blocks(play),
        api_version=escape(settings.api_version),
    )

    raw_html = html.encode("utf-8")
    etag = make_etag(raw_html)
    headers = {"Cache-Control": "public, max-age=300", "X-Cache": cache_status, "ETag": etag}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=raw_html, media_type="text/html; charset=utf-8", headers=headers)


@seo_router.get("/favicon.ico")
async def favicon_ico() -> Response:
    payload = _load_favicon_bytes()
    if payload is None:
        return Response(status_code=status.HTTP_404_NOT_FOUND)
    return Response(
        content=payload,
        media_type="image/svg+xml",
        headers={"Cache-Control": "public, max-age=86400"},
    )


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

    catalog, _ = await _get_cached_catalog(session, cache)

    entries = [f"<url><loc>{escape(base)}/</loc></url>"]
    for item in catalog:
        entries.append(f"<url><loc>{escape(base)}/plays/{escape(str(item['slug']))}</loc></url>")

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
