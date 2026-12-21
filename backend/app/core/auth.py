"""Authentication: password hashing, sessions, setup code and brute-force protection.

* Passwords: Argon2id (recommended by BSI TR-02102-1 for password hashing).
* Sessions: 256-bit random tokens; only their SHA-256 hash is stored, so a
  database leak does not reveal usable session cookies.
* CSRF: per-session synchroniser token, required as header on every API call.
* First-run setup is gated by a one-time setup code printed to the container
  log, so nobody else on the LAN can claim a fresh instance.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import logging
import secrets
import threading
import time
from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from ..db.store import Store, now

log = logging.getLogger(__name__)

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256

_hasher = PasswordHasher()  # Argon2id, RFC 9106 "low memory" profile (t=3, m=64 MiB, p=4)
_dummy_hash = _hasher.hash(secrets.token_urlsafe(16))

# Each Argon2 evaluation needs 64 MiB. Bounding concurrency keeps a burst of
# parallel login attempts from exhausting RAM/CPU on a small home server.
_HASH_SLOTS = threading.BoundedSemaphore(2)
_HASH_WAIT_S = 10.0


class AuthBusyError(RuntimeError):
    """Too many password hashes in flight; the caller should answer 503."""


class PasswordPolicyError(ValueError):
    pass


def validate_password_policy(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError("Das Passwort ist zu lang.")
    if len(set(password)) < 5:
        raise PasswordPolicyError("Das Passwort ist zu einfach.")


def hash_password(password: str) -> str:
    if not _HASH_SLOTS.acquire(timeout=_HASH_WAIT_S):
        raise AuthBusyError
    try:
        return _hasher.hash(password)
    finally:
        _HASH_SLOTS.release()


def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant-effort verification (a dummy hash is checked if no user exists)."""
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    if not _HASH_SLOTS.acquire(timeout=_HASH_WAIT_S):
        raise AuthBusyError
    try:
        return _hasher.verify(password_hash or _dummy_hash, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    finally:
        _HASH_SLOTS.release()


def _token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


@dataclass(frozen=True)
class Session:
    token_hash: bytes
    csrf_token: str
    created_at: int
    last_seen: int


class SessionManager:
    def __init__(self, store: Store, idle_minutes: int, absolute_hours: int) -> None:
        self.store = store
        self.idle_seconds = idle_minutes * 60
        self.absolute_seconds = absolute_hours * 3600

    def create(self, client_hint: str) -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        ts = now()
        with self.store.db.tx() as c:
            c.execute(
                "INSERT INTO sessions(token_hash, csrf_token, created_at, last_seen, client_hint) VALUES(?, ?, ?, ?, ?)",
                (_token_hash(token), csrf, ts, ts, client_hint[:80]),
            )
        return token, csrf

    def validate(self, token: str | None) -> Session | None:
        if not token or len(token) > 128:
            return None
        th = _token_hash(token)
        row = (
            self.store.db.conn()
            .execute(
                "SELECT token_hash, csrf_token, created_at, last_seen FROM sessions WHERE token_hash = ?",
                (th,),
            )
            .fetchone()
        )
        if row is None:
            return None
        ts = now()
        if ts - row["last_seen"] > self.idle_seconds or ts - row["created_at"] > self.absolute_seconds:
            self.revoke_hash(th)
            return None
        return Session(th, row["csrf_token"], row["created_at"], row["last_seen"])

    def touch(self, session: Session) -> None:
        """Extend the idle timeout – call only once the request is fully authenticated (CSRF ok)."""
        ts = now()
        if ts - session.last_seen > 60:  # limit write amplification
            with self.store.db.tx() as c:
                c.execute("UPDATE sessions SET last_seen = ? WHERE token_hash = ?", (ts, session.token_hash))

    def revoke(self, token: str) -> None:
        self.revoke_hash(_token_hash(token))

    def revoke_hash(self, token_hash: bytes) -> None:
        with self.store.db.tx() as c:
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))

    def revoke_all(self, except_hash: bytes | None = None) -> None:
        with self.store.db.tx() as c:
            if except_hash is None:
                c.execute("DELETE FROM sessions")
            else:
                c.execute("DELETE FROM sessions WHERE token_hash != ?", (except_hash,))

    def list(self) -> list[dict[str, object]]:
        rows = (
            self.store.db.conn()
            .execute("SELECT token_hash, created_at, last_seen, client_hint FROM sessions ORDER BY last_seen DESC")
            .fetchall()
        )
        return [
            {
                "id": r["token_hash"].hex()[:16],
                "created_at": r["created_at"],
                "last_seen": r["last_seen"],
                "client": r["client_hint"],
            }
            for r in rows
        ]

    def purge_expired(self) -> None:
        ts = now()
        with self.store.db.tx() as c:
            c.execute(
                "DELETE FROM sessions WHERE last_seen < ? OR created_at < ?",
                (ts - self.idle_seconds, ts - self.absolute_seconds),
            )


def csrf_matches(session: Session, header_value: str | None) -> bool:
    return bool(header_value) and hmac.compare_digest(session.csrf_token, header_value or "")


def client_key(ip: str) -> str:
    """Throttle key: IPv6 clients are grouped by /64 (one host usually owns a whole /64)."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return str(addr.ipv4_mapped)
        return str(ipaddress.IPv6Network((addr, 64), strict=False))
    return str(addr)


class LoginThrottle:
    """Exponential back-off per client plus a global ceiling.

    * An attempt is counted when it *starts* (``begin``), so parallel requests
      cannot slip past the limit while their password hashes are still running.
      ``success`` clears the counter again.
    * After 5 attempts without success a client must wait 2^(n-5) seconds
      (max 15 minutes).
    * The global ceiling (many failures across all clients within a minute)
      blocks every client except those that logged in successfully before.
      Spoofed or rotating client addresses therefore cannot multiply the free
      attempts, while the owner's known devices are never locked out.
    """

    FREE_ATTEMPTS = 5
    MAX_DELAY = 15 * 60
    GLOBAL_WINDOW = 60
    GLOBAL_LIMIT = 30
    MAX_TRACKED = 10_000
    MAX_TRUSTED = 64

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, tuple[int, float]] = {}
        self._global: list[float] = []
        self._trusted: dict[str, None] = {}  # clients with a past successful login (insertion-ordered)

    def _wait(self, key: str, t: float) -> int:
        self._global = [x for x in self._global if t - x < self.GLOBAL_WINDOW]
        count, last = self._failures.get(key, (0, 0.0))
        if key not in self._trusted and len(self._global) >= self.GLOBAL_LIMIT:
            return max(1, int(self.GLOBAL_WINDOW - (t - self._global[0]) + 0.999))
        if count < self.FREE_ATTEMPTS:
            return 0
        delay = min(2 ** (count - self.FREE_ATTEMPTS), self.MAX_DELAY)
        return max(0, int(delay - (t - last) + 0.999))

    def retry_after(self, client: str) -> int:
        """Seconds the client still has to wait (0 = may try now); records nothing."""
        with self._lock:
            return self._wait(client_key(client), time.monotonic())

    def begin(self, client: str) -> int:
        """Atomically check the limit and, if allowed, count the attempt.

        Returns the seconds to wait (> 0: rejected, nothing recorded).
        """
        key = client_key(client)
        with self._lock:
            t = time.monotonic()
            wait = self._wait(key, t)
            if wait:
                return wait
            count, _ = self._failures.pop(key, (0, 0.0))
            self._failures[key] = (count + 1, t)  # re-inserted: dict order = least recently used first
            while len(self._failures) > self.MAX_TRACKED:  # bound memory, evict the oldest entry only
                del self._failures[next(iter(self._failures))]
            return 0

    def fail(self, client: str) -> None:
        """Mark an attempt started with ``begin`` as failed (global ceiling only)."""
        with self._lock:
            self._global.append(time.monotonic())

    def success(self, client: str) -> None:
        key = client_key(client)
        with self._lock:
            self._failures.pop(key, None)
            self._trusted.pop(key, None)
            self._trusted[key] = None
            while len(self._trusted) > self.MAX_TRUSTED:
                del self._trusted[next(iter(self._trusted))]


class SetupCode:
    """One-time code that authorises the very first account creation."""

    def __init__(self, preset: str | None) -> None:
        # Normalised like the candidate in ``matches`` so a lower-case preset still works.
        self._code = (preset or "").strip().upper() or "-".join(secrets.token_hex(3).upper() for _ in range(3))

    def announce(self) -> None:
        bar = "=" * 60
        # Deliberately logged: the operator reads it from the container log.
        log.warning("\n%s\n  Forma Ersteinrichtung – Setup-Code: %s\n%s", bar, self._code, bar)

    def matches(self, candidate: str) -> bool:
        normalised = candidate.strip().upper()
        return hmac.compare_digest(normalised.encode(), self._code.encode())
