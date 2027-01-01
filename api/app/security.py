import ipaddress
import re
import time
import uuid

from fastapi import status
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.cache import CacheClient
from app.config import Settings
from app.json_codec import dump_json

_LANDING_CSP = (
    "default-src 'self'; "
    "style-src 'self'; "
    "img-src 'self'; "
    "script-src 'none'; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

type IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


def parse_trusted_networks(entries: list[str]) -> tuple[IPNetwork, ...]:
    networks: list[IPNetwork] = []
    for raw in entries:
        trimmed = raw.strip()
        if not trimmed:
            continue
        try:
            networks.append(ipaddress.ip_network(trimmed, strict=False))
        except ValueError:
            continue
    return tuple(networks)


def _normalize_ip(raw: str) -> str | None:
    try:
        return ipaddress.ip_address(raw.strip()).compressed
    except ValueError:
        return None


def _is_in_networks(ip_str: str, networks: tuple[IPNetwork, ...]) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in networks)


def resolve_request_id(headers: Headers) -> str:
    incoming = headers.get("x-request-id")
    if incoming and _REQUEST_ID_PATTERN.match(incoming.strip()):
        return incoming.strip()
    return uuid.uuid4().hex


def extract_client_ip(
    scope: Scope,
    headers: Headers,
    trust_proxy_headers: bool,
    trusted_networks: tuple[IPNetwork, ...] = (),
) -> str:
    client = scope.get("client")
    peer_raw = str(client[0]) if client and client[0] else ""
    peer_ip = _normalize_ip(peer_raw)

    if trust_proxy_headers and peer_ip is not None and _is_in_networks(peer_ip, trusted_networks):
        forwarded = ",".join(headers.getlist("x-forwarded-for"))
        if forwarded:
            last_valid: str | None = None
            for part in reversed(forwarded.split(",")):
                parsed = _normalize_ip(part)
                if parsed is None:
                    break
                last_valid = parsed
                if not _is_in_networks(parsed, trusted_networks):
                    return parsed
            if last_valid is not None:
                return last_valid

        real_ip = headers.get("x-real-ip")
        if real_ip:
            parsed_real = _normalize_ip(real_ip)
            if parsed_real is not None:
                return parsed_real

    if peer_ip is not None:
        return peer_ip
    return peer_raw or "unknown"


class InMemoryRateLimiter:
    def __init__(self, max_entries: int = 10_000) -> None:
        self._max_entries = max_entries
        self._buckets: dict[str, tuple[int, float]] = {}

    def check(self, client_key: str, limit: int, window_seconds: int) -> tuple[bool, int, int, int]:
        now = time.monotonic()
        if len(self._buckets) >= self._max_entries and client_key not in self._buckets:
            expired = [key for key, (_, expires) in self._buckets.items() if expires <= now]
            for key in expired:
                del self._buckets[key]
            if len(self._buckets) >= self._max_entries:
                del self._buckets[next(iter(self._buckets))]

        entry = self._buckets.get(client_key)
        if entry is None or entry[1] <= now:
            count = 1
            expires = now + window_seconds
        else:
            count = entry[0] + 1
            expires = entry[1]
        self._buckets[client_key] = (count, expires)

        ttl = max(int(expires - now + 0.999), 1)
        allowed = count <= limit
        remaining = max(limit - count, 0)
        reset_at = int(time.time()) + ttl
        return allowed, remaining, reset_at, ttl


def apply_security_headers(headers: MutableHeaders, path: str, enable_hsts: bool) -> None:
    headers["X-Content-Type-Options"] = "nosniff"
    headers["X-Frame-Options"] = "DENY"
    headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=()"
    if path in {"/", "/about"}:
        headers["Content-Security-Policy"] = _LANDING_CSP
    if enable_hsts:
        headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"


class SecurityAndRateLimitMiddleware:
    def __init__(self, app: ASGIApp, cache: CacheClient, settings: Settings) -> None:
        self._app = app
        self._cache = cache
        self._settings = settings
        self._enable_hsts = settings.public_base_url.lower().startswith("https://")
        self._api_prefix = settings.api_prefix.rstrip("/")
        self._health_path = f"{self._api_prefix}/health"
        self._trusted_networks = parse_trusted_networks(settings.trusted_proxies)
        self._fallback_limiter = InMemoryRateLimiter()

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

        is_api = path == self._api_prefix or path.startswith(f"{self._api_prefix}/")
        is_rate_limited = (
            self._settings.rate_limit_enabled
            and is_api
            and path != self._health_path
            and method not in {"OPTIONS", "HEAD"}
        )

        rate_info: tuple[bool, int, int, int] | None = None
        if is_rate_limited:
            client_ip = extract_client_ip(
                scope,
                req_headers,
                self._settings.trust_proxy_headers,
                self._trusted_networks,
            )
            rate_info = await self._cache.check_rate_limit(
                client_ip,
                self._settings.rate_limit_requests,
                self._settings.rate_limit_window_seconds,
            )
            if rate_info is None:
                rate_info = self._fallback_limiter.check(
                    client_ip,
                    self._settings.rate_limit_requests,
                    self._settings.rate_limit_window_seconds,
                )
            if not rate_info[0]:
                _, remaining, reset_at, retry_after = rate_info
                body = dump_json(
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
                if is_api:
                    resp_headers["X-API-Version"] = "v1"
                    if "x-robots-tag" not in resp_headers:
                        resp_headers["X-Robots-Tag"] = "noindex, nofollow"
                elif path == "/redoc":
                    resp_headers["X-Robots-Tag"] = "noindex, follow"
                elif (
                    path.startswith("/static/")
                    and message.get("status") == 200
                    and "cache-control" not in resp_headers
                ):
                    resp_headers["Cache-Control"] = "public, max-age=86400"
                if rate_info is not None:
                    _, remaining, reset_at, _ = rate_info
                    resp_headers["X-RateLimit-Limit"] = str(self._settings.rate_limit_requests)
                    resp_headers["X-RateLimit-Remaining"] = str(remaining)
                    resp_headers["X-RateLimit-Reset"] = str(reset_at)
                apply_security_headers(resp_headers, path, self._enable_hsts)
            await send(message)

        await self._app(scope, receive, send_with_headers)
