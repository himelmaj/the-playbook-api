import re
import time
import uuid

import orjson
from fastapi import status
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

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
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def resolve_request_id(headers: Headers) -> str:
    incoming = headers.get("x-request-id")
    if incoming and _REQUEST_ID_PATTERN.match(incoming.strip()):
        return incoming.strip()
    return uuid.uuid4().hex


def extract_client_ip(scope: Scope, headers: Headers, trust_proxy_headers: bool) -> str:
    if trust_proxy_headers:
        forwarded = headers.get("x-forwarded-for")
        if forwarded:
            first = forwarded.split(",")[0].strip()
            if first:
                return first
        real_ip = headers.get("x-real-ip")
        if real_ip and real_ip.strip():
            return real_ip.strip()
    client = scope.get("client")
    if client and client[0]:
        return str(client[0])
    return "unknown"


def apply_security_headers(headers: MutableHeaders, path: str, enable_hsts: bool) -> None:
    headers["X-Content-Type-Options"] = "nosniff"
    headers["X-Frame-Options"] = "DENY"
    headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    if path == "/":
        headers["Content-Security-Policy"] = _LANDING_CSP
    if enable_hsts:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


class SecurityAndRateLimitMiddleware:
    def __init__(self, app: ASGIApp, cache: CacheClient, settings: Settings) -> None:
        self._app = app
        self._cache = cache
        self._settings = settings
        self._enable_hsts = settings.public_base_url.lower().startswith("https://")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        started = time.perf_counter()
        path: str = scope["path"]
        method: str = scope["method"]
        req_headers = Headers(scope=scope)
        request_id = resolve_request_id(req_headers)
        scope.setdefault("state", {})["request_id"] = request_id

        is_v1 = path.startswith("/api/v1")
        is_rate_limited = (
            self._settings.rate_limit_enabled
            and is_v1
            and path != "/api/v1/health"
            and method not in {"OPTIONS", "HEAD"}
        )

        rate_info: tuple[bool, int, int, int] | None = None
        if is_rate_limited:
            client_ip = extract_client_ip(scope, req_headers, self._settings.trust_proxy_headers)
            rate_info = await self._cache.check_rate_limit(
                client_ip,
                self._settings.rate_limit_requests,
                self._settings.rate_limit_window_seconds,
            )
            if rate_info is not None and not rate_info[0]:
                _, remaining, reset_at, retry_after = rate_info
                body = orjson.dumps(
                    {
                        "detail": "Rate limit exceeded. Try again later.",
                        "status": status.HTTP_429_TOO_MANY_REQUESTS,
                        "path": path,
                        "request_id": request_id,
                    }
                )
                resp_headers = MutableHeaders(
                    headers={
                        "content-type": "application/json",
                        "content-length": str(len(body)),
                        "retry-after": str(retry_after),
                        "x-request-id": request_id,
                        "x-ratelimit-limit": str(self._settings.rate_limit_requests),
                        "x-ratelimit-remaining": str(remaining),
                        "x-ratelimit-reset": str(reset_at),
                        "x-api-version": "v1",
                        "x-process-time-ms": f"{(time.perf_counter() - started) * 1000:.2f}",
                    }
                )
                apply_security_headers(resp_headers, path, self._enable_hsts)
                await send(
                    {
                        "type": "http.response.start",
                        "status": status.HTTP_429_TOO_MANY_REQUESTS,
                        "headers": resp_headers.raw,
                    }
                )
                await send({"type": "http.response.body", "body": body})
                return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                resp_headers = MutableHeaders(scope=message)
                resp_headers["X-Request-ID"] = request_id
                resp_headers["X-Process-Time-Ms"] = f"{(time.perf_counter() - started) * 1000:.2f}"
                if is_v1:
                    resp_headers["X-API-Version"] = "v1"
                if rate_info is not None:
                    _, remaining, reset_at, _ = rate_info
                    resp_headers["X-RateLimit-Limit"] = str(self._settings.rate_limit_requests)
                    resp_headers["X-RateLimit-Remaining"] = str(remaining)
                    resp_headers["X-RateLimit-Reset"] = str(reset_at)
                apply_security_headers(resp_headers, path, self._enable_hsts)
            await send(message)

        await self._app(scope, receive, send_with_headers)
