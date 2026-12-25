import json
from html import escape

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import HTMLResponse, PlainTextResponse
from sqlmodel import select
from sqlmodel.ext.asyncio.session import AsyncSession

from app.cache import CacheClient, get_cache, make_etag
from app.config import Settings, get_settings
from app.db import get_session
from app.models import Play

seo_router = APIRouter(include_in_schema=False)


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
    title = "Playbook API — API REST de The Playbook (Barney Stinson / HIMYM)"
    description = (
        "API REST pública en FastAPI con las jugadas de The Playbook de Barney Stinson "
        "(How I Met Your Mother): filtros por tasa de éxito, búsqueda, estadísticas y OpenAPI 3.1."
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

    html = f"""<!DOCTYPE html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{escape(title)}</title>
  <meta name="description" content="{escape(description)}" />
  <meta name="robots" content="index, follow" />
  <link rel="canonical" href="{escape(base)}/" />
  <meta property="og:type" content="website" />
  <meta property="og:site_name" content="{escape(settings.app_name)}" />
  <meta property="og:title" content="{escape(title)}" />
  <meta property="og:description" content="{escape(description)}" />
  <meta property="og:url" content="{escape(base)}/" />
  <meta property="og:image" content="{escape(image_url)}" />
  <meta name="twitter:card" content="summary_large_image" />
  <meta name="twitter:title" content="{escape(title)}" />
  <meta name="twitter:description" content="{escape(description)}" />
  <meta name="twitter:image" content="{escape(image_url)}" />
  <script type="application/ld+json">{structured_data}</script>
  <style>
    :root {{
      --bg: #ffffff;
      --fg: #09090b;
      --muted: #71717a;
      --border: #e4e4e7;
      --surface: #fafafa;
      --btn-bg: #09090b;
      --btn-fg: #ffffff;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #09090b;
        --fg: #fafafa;
        --muted: #a1a1aa;
        --border: #27272a;
        --surface: #111113;
        --btn-bg: #fafafa;
        --btn-fg: #09090b;
      }}
    }}
    * {{ box-sizing: border-box; border-radius: 0; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--fg);
      font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, sans-serif;
      font-size: 15px;
      line-height: 1.6;
      -webkit-font-smoothing: antialiased;
    }}
    .shell {{
      max-width: 780px;
      margin: 0 auto;
      border-left: 1px solid var(--border);
      border-right: 1px solid var(--border);
      min-height: 100vh;
    }}
    nav {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 0.9rem 1.5rem;
      border-bottom: 1px solid var(--border);
      font-size: 13px;
    }}
    .brand {{ font-weight: 600; letter-spacing: -0.01em; }}
    .nav-links {{ display: flex; gap: 1.25rem; }}
    nav a {{ color: var(--muted); text-decoration: none; }}
    nav a:hover {{ color: var(--fg); }}
    header {{
      display: grid;
      grid-template-columns: 1fr 180px;
      gap: 2rem;
      align-items: center;
      padding: 3rem 1.5rem;
      border-bottom: 1px solid var(--border);
    }}
    @media (max-width: 640px) {{ header {{ grid-template-columns: 1fr; }} }}
    .eyebrow {{
      display: inline-block;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 12px;
      color: var(--muted);
      border: 1px solid var(--border);
      padding: 0.15rem 0.5rem;
      margin-bottom: 1rem;
    }}
    h1 {{
      margin: 0 0 0.75rem;
      font-size: 2rem;
      font-weight: 600;
      letter-spacing: -0.03em;
      line-height: 1.15;
    }}
    .lead {{ margin: 0 0 1.5rem; color: var(--muted); max-width: 48ch; }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 0.5rem; }}
    .btn {{
      display: inline-block;
      padding: 0.55rem 1rem;
      font-size: 13px;
      font-weight: 500;
      text-decoration: none;
      border: 1px solid var(--btn-bg);
      background: var(--btn-bg);
      color: var(--btn-fg);
    }}
    .btn-outline {{
      background: transparent;
      color: var(--fg);
      border-color: var(--border);
    }}
    .btn-outline:hover {{ background: var(--surface); }}
    .cover {{
      width: 100%;
      height: auto;
      display: block;
      border: 1px solid var(--border);
    }}
    section {{ padding: 2rem 1.5rem; border-bottom: 1px solid var(--border); }}
    h2 {{
      margin: 0 0 1rem;
      font-size: 13px;
      font-weight: 600;
      text-transform: uppercase;
      letter-spacing: 0.06em;
      color: var(--muted);
    }}
    table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
    td {{
      padding: 0.65rem 0;
      border-top: 1px solid var(--border);
      vertical-align: top;
    }}
    tr:first-child td {{ border-top: none; }}
    a {{ color: var(--fg); text-underline-offset: 3px; }}
    .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 13px; }}
    .muted {{ color: var(--muted); }}
    .method {{
      display: inline-block;
      font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
      font-size: 11px;
      border: 1px solid var(--border);
      padding: 0.05rem 0.35rem;
      margin-right: 0.5rem;
    }}
    footer {{
      padding: 1.25rem 1.5rem;
      font-size: 12px;
      color: var(--muted);
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 0.5rem;
    }}
  </style>
</head>
<body>
  <div class="shell">
    <nav>
      <span class="brand">Playbook API</span>
      <div class="nav-links">
        <a href="/docs">Swagger</a>
        <a href="/redoc">ReDoc</a>
        <a href="/openapi.json">OpenAPI</a>
      </div>
    </nav>
    <main>
      <header>
        <div>
          <span class="eyebrow">v{escape(settings.api_version)} · REST / JSON</span>
          <h1>The Playbook API</h1>
          <p class="lead">
            Las jugadas de Barney Stinson (<em>How I Met Your Mother</em>) en JSON estructurado.
            Filtra por tasa de éxito numérica, busca o pide una jugada aleatoria.
          </p>
          <div class="actions">
            <a class="btn" href="/docs">Explorar API</a>
            <a class="btn btn-outline" href="/api/v1/plays/random">Jugada aleatoria</a>
          </div>
        </div>
        <img
          class="cover"
          src="/static/the-playbook.jpg"
          alt="Barney Stinson sosteniendo The Playbook"
          width="180"
          height="180"
          loading="eager"
        />
      </header>
      <section>
        <h2>Endpoints v1</h2>
        <table>
          <tr>
            <td class="mono">
              <span class="method">GET</span>
              <a href="/api/v1/plays">/api/v1/plays</a>
            </td>
            <td class="muted">Listado paginado, búsqueda y filtro por <code>success_rate</code></td>
          </tr>
          <tr>
            <td class="mono">
              <span class="method">GET</span>
              <a href="/api/v1/plays/random">/api/v1/plays/random</a>
            </td>
            <td class="muted">Jugada aleatoria filtrable por categoría o tasa de éxito</td>
          </tr>
          <tr>
            <td class="mono">
              <span class="method">GET</span>
              <a href="/api/v1/categories">/api/v1/categories</a>
            </td>
            <td class="muted">Categorías con conteo y media</td>
          </tr>
          <tr>
            <td class="mono">
              <span class="method">GET</span>
              <a href="/api/v1/stats">/api/v1/stats</a>
            </td>
            <td class="muted">Estadísticas globales y rankings</td>
          </tr>
          <tr>
            <td class="mono">
              <span class="method">GET</span>
              <a href="/api/v1/health">/api/v1/health</a>
            </td>
            <td class="muted">Estado de PostgreSQL y Redis</td>
          </tr>
        </table>
      </section>
      <section>
        <h2>Jugadas</h2>
        <table>{play_rows}</table>
      </section>
    </main>
    <footer>
      <span>FastAPI · SQLModel · PostgreSQL · Redis</span>
      <span><a href="/robots.txt">robots.txt</a> · <a href="/sitemap.xml">sitemap.xml</a></span>
    </footer>
  </div>
</body>
</html>"""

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
