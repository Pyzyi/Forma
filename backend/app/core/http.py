"""HTTP hardening: security headers, host validation and client identification."""

from __future__ import annotations

import ipaddress
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from starlette.requests import Request

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

CSP = "; ".join(
    [
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self'",
        "img-src 'self' data:",
        "font-src 'self'",
        "connect-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'none'",
        "manifest-src 'self'",
    ]
)

BASE_HEADERS: list[tuple[bytes, bytes]] = [
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
    (
        b"permissions-policy",
        b"camera=(), microphone=(), geolocation=(), payment=(), usb=(), browsing-topics=()",
    ),
]


class SecurityHeadersMiddleware:
    """Adds hardening headers to every response (pure ASGI, streaming-safe)."""

    def __init__(self, app: ASGIApp, hsts: bool) -> None:
        self.app = app
        self.hsts = hsts

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        is_api = scope.get("path", "").startswith("/api/")

        async def wrapped(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [(k, v) for k, v in message.get("headers", []) if k.lower() not in {b"server", b"x-powered-by"}]
                headers.extend(BASE_HEADERS)
                if is_api:
                    headers.append((b"cache-control", b"no-store"))
                if self.hsts:
                    headers.append((b"strict-transport-security", b"max-age=31536000"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, wrapped)


_LOCAL_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal", ".localhost")


def is_local_hostname(hostname: str) -> bool:
    """IP literals, localhost and private DNS suffixes – the safe default for a LAN app."""
    name = hostname.strip("[]")
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        pass
    return name == "localhost" or name.endswith(_LOCAL_SUFFIXES)


class HostValidationMiddleware:
    """Rejects requests with an unexpected Host header (DNS-rebinding defence).

    With ``FORMA_ALLOWED_HOSTS`` set, only those names are accepted. Without it,
    IP addresses, ``localhost`` and private suffixes (``.local``, ``.lan``,
    ``.home.arpa`` …) are allowed, so a public DNS name that suddenly resolves to
    the home server (DNS rebinding) is still refused. ``/healthz`` is exempt: it
    returns a constant and lets the container health check use 127.0.0.1.
    """

    def __init__(self, app: ASGIApp, allowed_hosts: tuple[str, ...]) -> None:
        self.app = app
        self.allowed = allowed_hosts

    def _ok(self, hostname: str) -> bool:
        return hostname in self.allowed if self.allowed else is_local_hostname(hostname)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path") != "/healthz":
            host = ""
            for k, v in scope.get("headers", []):
                if k == b"host":
                    host = v.decode("latin-1").lower()
                    break
            hostname = host.rsplit(":", 1)[0] if not host.startswith("[") else host.split("]")[0] + "]"
            if not self._ok(hostname):
                await send({"type": "http.response.start", "status": 400, "headers": [(b"content-type", b"text/plain"), *BASE_HEADERS]})
                await send({"type": "http.response.body", "body": b"Invalid host. Set FORMA_ALLOWED_HOSTS to your hostname."})
                return
        await self.app(scope, receive, send)


def client_ip(request: Request, trusted: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]) -> str:
    """Peer address, honouring X-Forwarded-For only from configured proxies."""
    peer = request.client.host if request.client else "unknown"
    if not trusted:
        return peer
    try:
        peer_ip = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if not any(peer_ip in net for net in trusted):
        return peer
    # A proxy may add its own header line below one the client sent: read all of them.
    forwarded = ",".join(request.headers.getlist("x-forwarded-for"))
    # Walk from the right, skipping our own proxies; the first untrusted hop is the client.
    for hop in reversed([h.strip() for h in forwarded.split(",") if h.strip()]):
        try:
            hop_ip = ipaddress.ip_address(hop)
        except ValueError:
            return peer
        if not any(hop_ip in net for net in trusted):
            return str(hop_ip)
    return peer


def is_https(request: Request, trusted: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]) -> bool:
    if request.url.scheme == "https":
        return True
    if not trusted or not request.client:
        return False
    try:
        peer_ip = ipaddress.ip_address(request.client.host)
    except ValueError:
        return False
    if any(peer_ip in net for net in trusted):
        # The last value is the one our own proxy added.
        return ",".join(request.headers.getlist("x-forwarded-proto")).split(",")[-1].strip().lower() == "https"
    return False
