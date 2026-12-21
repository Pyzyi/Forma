"""Shared integration types and defensive value parsing.

Upstream APIs are treated as untrusted input: every value is type-checked and
range-limited before it is stored. Only the fields the app actually uses are
kept (data minimisation) – raw upstream payloads are never persisted.
"""

from __future__ import annotations

import math
from typing import Any


class IntegrationError(Exception):
    """Generic upstream failure with a user-presentable German message."""

    def __init__(self, message: str, *, auth: bool = False, rate_limited: bool = False) -> None:
        super().__init__(message)
        self.auth = auth
        self.rate_limited = rate_limited


def num(value: Any, lo: float = -1e9, hi: float = 1e9) -> float | None:
    """Return a finite float within [lo, hi] or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        f = float(value)
    elif isinstance(value, str):
        try:
            f = float(value)
        except ValueError:
            return None
    else:
        return None
    if not math.isfinite(f) or f < lo or f > hi:
        return None
    return f


def integer(value: Any, lo: int = -(10**9), hi: int = 10**9) -> int | None:
    f = num(value, lo, hi)
    return round(f) if f is not None else None


def text(value: Any, max_len: int = 200) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = "".join(ch for ch in value if ch.isprintable()).strip()
    return cleaned[:max_len] or None


def dig(obj: Any, *path: str | int) -> Any:
    """Safely walk nested dicts/lists."""
    cur = obj
    for key in path:
        if isinstance(key, int):
            if not isinstance(cur, list) or not 0 <= key < len(cur):
                return None
            cur = cur[key]
        elif isinstance(cur, dict):
            cur = cur.get(key)
        else:
            return None
    return cur


def prune(d: dict[str, Any]) -> dict[str, Any]:
    """Drop None values (and empty nested dicts) to keep payloads small."""
    out: dict[str, Any] = {}
    for k, v in d.items():
        value = prune(v) if isinstance(v, dict) else v
        if isinstance(value, dict) and not value:
            continue
        if value is not None:
            out[k] = value
    return out
