"""Tiny sliding-window rate limiter and request-body size guard."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from collections import deque
from collections.abc import MutableMapping
from typing import Any

from .http import ASGIApp, Receive, Scope, Send


class RateLimiter:
    def __init__(self, limit: int, window_s: float) -> None:
        self.limit = limit
        self.window = window_s
        self._hits: deque[float] = deque()
        self._lock = threading.Lock()

    def allow(self) -> bool:
        with self._lock:
            t = time.monotonic()
            while self._hits and t - self._hits[0] > self.window:
                self._hits.popleft()
            if len(self._hits) >= self.limit:
                return False
            self._hits.append(t)
            return True


class BodySizeLimitMiddleware:
    """DoS guard for request bodies.

    Rejects bodies above ``max_bytes`` and gives up on uploads that stall for
    ``read_timeout_s`` between two chunks, so half-sent requests cannot pin
    buffers forever. The timeout only applies while the body is still being
    received – afterwards ``receive()`` is passed through untouched (streaming
    responses use it to wait for the client to disconnect).
    """

    def __init__(
        self,
        app: ASGIApp,
        max_bytes: int = 16 * 1024,
        read_timeout_s: float = 15.0,
        larger: tuple[tuple[re.Pattern[str], int], ...] = (),
    ) -> None:
        """``larger``: paths (full match) that may receive more than ``max_bytes``."""
        self.app = app
        self.max_bytes = max_bytes
        self.larger = larger
        self.read_timeout_s = read_timeout_s

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = str(scope.get("path", ""))
        max_bytes = next((limit for pattern, limit in self.larger if pattern.fullmatch(path)), self.max_bytes)
        for k, v in scope.get("headers", []):
            if k == b"content-length":
                try:
                    too_big = int(v) > max_bytes
                except ValueError:
                    too_big = True
                if too_big:
                    await _reject(send)
                    return
        received = 0
        body_done = False

        async def limited() -> MutableMapping[str, Any]:
            nonlocal received, body_done
            if body_done:
                return await receive()
            try:
                message = await asyncio.wait_for(receive(), timeout=self.read_timeout_s)
            except TimeoutError:
                raise _StalledError from None
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > max_bytes:
                    raise _TooLargeError
                body_done = not message.get("more_body", False)
            else:
                body_done = True
            return message

        try:
            await self.app(scope, limited, send)
        except _TooLargeError:
            await _reject(send)
        except _StalledError:
            await _reject(send, 408, b'{"detail":"Zeit\\u00fcberschreitung beim Senden der Anfrage."}')


class _TooLargeError(Exception):
    pass


class _StalledError(Exception):
    pass


async def _reject(send: Send, status: int = 413, body: bytes = b'{"detail":"Anfrage zu gro\\u00df."}') -> None:
    headers = [(b"content-type", b"application/json"), (b"connection", b"close")]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})
