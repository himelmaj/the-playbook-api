import json
from functools import lru_cache
from html import escape
from pathlib import Path
from string import Template

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import HTMLResponse, PlainTextResponse

from app.cache import make_etag
from app.config import Settings, get_settings

seo_router = APIRouter(include_in_schema=False)

_LANDING_TEMPLATE_PATH = Path(__file__).resolve().parent / "templates" / "index.html"
_ABOUT_TEMPLATE_PATH = _LANDING_TEMPLATE_PATH.with_name("about.html")
_REPO_URL = "https://github.com/himel-studio/the-playbook-api"
_LICENSE_URL = f"{_REPO_URL}/blob/master/LICENSE"


@lru_cache(maxsize=1)
def _landing_template() -> Template:
    return Template(_LANDING_TEMPLATE_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _about_template() -> Template:
    return Template(_ABOUT_TEMPLATE_PATH.read_text(encoding="utf-8"))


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


@seo_router.get("/", response_class=HTMLResponse)
async def landing_page(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    base = _base_url(settings)
    image_url = f"{base}/static/the-playbook.jpg"
    title = "The Playbook REST API — Barney Stinson HIMYM JSON API"
    description = (
        "Free REST API for Barney Stinson's The Playbook (HIMYM). Filter 36 plays by numeric "
        "success rate, search, or fetch a random play with OpenAPI docs."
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

    html = _landing_template().substitute(
        title=escape(title),
        description=escape(description),
        canonical_url=escape(f"{base}/"),
        base_url=escape(base),
        site_name=escape(settings.app_name),
        image_url=escape(image_url),
        structured_data=structured_data,
        api_version=escape(settings.api_version),
    )

    raw_html = html.encode("utf-8")
    etag = make_etag(raw_html)
    headers = {"Cache-Control": "public, max-age=300", "ETag": etag}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=raw_html, media_type="text/html; charset=utf-8", headers=headers)


@seo_router.get("/about", response_class=HTMLResponse)
async def about_page(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> Response:
    html = _about_template().substitute(canonical_url=escape(f"{_base_url(settings)}/about"))
    encoded = html.encode("utf-8")
    etag = make_etag(encoded)
    headers = {"Cache-Control": "public, max-age=300, no-transform", "ETag": etag}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=headers)
    return Response(content=encoded, media_type="text/html; charset=utf-8", headers=headers)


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
async def sitemap_xml(settings: Settings = Depends(get_settings)) -> Response:
    base = _base_url(settings)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"<url><loc>{escape(base)}/</loc></url>\n"
        f"<url><loc>{escape(base)}/about</loc></url>\n"
        "</urlset>\n"
    )
    return Response(
        content=xml.encode("utf-8"),
        media_type="application/xml",
        headers={"Cache-Control": "public, max-age=3600"},
    )
