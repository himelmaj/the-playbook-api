import time

from fastapi import status
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.cache import CacheClient
from app.config import Settings

_LANDING_CSP = (
    "default-src 'self'; "
    "style-src 'unsafe-inline'; "
    "img-src 'self'; "
    "script-src 'none'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


def extract_client_ip(request: Request, trust_proxy_headers: bool) -> str:
    if trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
        real_ip = request.headers.get("x-real-ip")
        if real_ip and real_ip.strip():
            return real_ip.strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def apply_security_headers(response: Response, path: str, enable_hsts: bool) -> None:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    if path == "/":
        response.headers["Content-Security-Policy"] = _LANDING_CSP
    if enable_hsts:
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


class SecurityAndRateLimitMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, cache: CacheClient, settings: Settings) -> None:
        super().__init__(app)
        self._cache = cache
        self._settings = settings
        self._enable_hsts = settings.public_base_url.lower().startswith("https://")

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        started = time.perf_counter()
        path = request.url.path
        is_v1 = path.startswith("/api/v1")
        is_rate_limited = (
            self._settings.rate_limit_enabled
            and is_v1
            and path != "/api/v1/health"
            and request.method not in {"OPTIONS", "HEAD"}
        )

        rate_info: tuple[bool, int, int, int] | None = None
        if is_rate_limited:
            client_ip = extract_client_ip(request, self._settings.trust_proxy_headers)
            rate_info = await self._cache.check_rate_limit(
                client_ip,
                self._settings.rate_limit_requests,
                self._settings.rate_limit_window_seconds,
            )
            if rate_info is not None and not rate_info[0]:
                _, remaining, reset_at, retry_after = rate_info
                response: Response = JSONResponse(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    content={
                        "detail": "Rate limit exceeded. Try again later.",
                        "status": status.HTTP_429_TOO_MANY_REQUESTS,
                        "path": path,
                    },
                )
                response.headers["Retry-After"] = str(retry_after)
                response.headers["X-RateLimit-Limit"] = str(self._settings.rate_limit_requests)
                response.headers["X-RateLimit-Remaining"] = str(remaining)
                response.headers["X-RateLimit-Reset"] = str(reset_at)
                response.headers["X-API-Version"] = "v1"
                response.headers["X-Process-Time-Ms"] = (
                    f"{(time.perf_counter() - started) * 1000:.2f}"
                )
                apply_security_headers(response, path, self._enable_hsts)
                return response

        response = await call_next(request)
        elapsed_ms = (time.perf_counter() - started) * 1000
        response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.2f}"
        if is_v1:
            response.headers["X-API-Version"] = "v1"
        if rate_info is not None:
            _, remaining, reset_at, _ = rate_info
            response.headers["X-RateLimit-Limit"] = str(self._settings.rate_limit_requests)
            response.headers["X-RateLimit-Remaining"] = str(remaining)
            response.headers["X-RateLimit-Reset"] = str(reset_at)
        apply_security_headers(response, path, self._enable_hsts)
        return response
