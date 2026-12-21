"""Authentication: password hashing, sessions, setup code and brute-force protection.

* Passwords: Argon2id (recommended by BSI TR-02102-1 for password hashing).
* Sessions: 256-bit random tokens; only their SHA-256 hash is stored, so a
  database leak does not reveal usable session cookies.
* CSRF: per-session synchroniser token, required as header on every API call.
* First-run setup is gated by a one-time setup code printed to the container
  log, so nobody else on the LAN can claim a fresh instance.
"""

from __future__ import annotations

import functools
import hashlib
import hmac
import ipaddress
import logging
import re
import secrets
import sqlite3
import threading
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from pathlib import Path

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


class AccountChangedError(RuntimeError):
    """The password was changed or the account erased while a login was being verified."""


def _require_unchanged(c: sqlite3.Connection, verified_hash: str) -> None:
    """Inside a write transaction: the verified password hash must still be the current one."""
    row = c.execute("SELECT password_hash FROM app_user WHERE id = 1").fetchone()
    if row is None or row["password_hash"] != verified_hash:
        raise AccountChangedError


# Normalised common passwords (SecLists "10k most common", MIT licence, plus
# German and app-specific words): lower case, digits/symbols at both ends
# removed, simple leetspeak undone. See ``_normalise``.
_COMMON_FILE = Path(__file__).with_name("common_passwords.txt")
_LEET = str.maketrans("013457@$!", "oieastasi")
_EDGE_NOISE = re.compile(r"^[\W\d_]+|[\W\d_]+$")  # letters of any script count as content
_APP_WORDS = ("forma", "garmin", "hevy", "passwort", "password", "kennwort", "fitness")
_SEQUENCES = (
    "abcdefghijklmnopqrstuvwxyz",
    "01234567890",
    "qwertzuiopasdfghjklyxcvbnm",
    "qwertyuiopasdfghjklzxcvbnm",
    "1qaz2wsx3edc4rfv5tgb6yhn",
    "1q2w3e4r5t6z7u8i9o0p",
)
_TOO_SIMPLE = "Das Passwort ist zu leicht zu erraten. Bitte wähle eine längere, eigene Passphrase."


@functools.cache
def _common_passwords() -> frozenset[str]:
    return frozenset(_COMMON_FILE.read_text(encoding="utf-8").split())


def _normalise(password: str) -> str:
    return _EDGE_NOISE.sub("", password.lower()).translate(_LEET)


def _strip_sequences(text: str) -> str:
    """Remove runs of 4+ characters that follow the alphabet, digits or keyboard."""
    out, i = "", 0
    while i < len(text):
        n = 0
        for seq in _SEQUENCES:
            for direction in (seq, seq[::-1]):
                while text[i : i + n + 1] in direction and i + n < len(text):
                    n += 1
        if n >= 4:
            i += n
        else:
            out += text[i]
            i += 1
    return out


def _is_guessable(password: str) -> bool:
    lowered = password.lower()
    distinct = len(set(lowered))
    if distinct < 5 or len(_strip_sequences(lowered)) < 6:
        return True
    long_and_varied = len(lowered) >= 16 and distinct >= 8
    if lowered.isdigit():
        return not long_and_varied
    core = _normalise(password)
    common = _common_passwords()
    if core in common or (len(core) < 6 and not long_and_varied):
        return True
    # "passwortpasswort", "abcabcabcabc": a short or common block repeated.
    repeated = re.fullmatch(r"(.+?)\1+", core)
    if repeated and (len(repeated.group(1)) <= 4 or repeated.group(1) in common):
        return True
    # Little more than the app's name or an obvious word plus a few characters.
    rest = core
    for word in _APP_WORDS:
        rest = rest.replace(word, "")
    return rest != core and len(rest) < 6


def validate_password_policy(password: str) -> None:
    """Length first (BSI IT-Grundschutz ORP.4), then a check against common
    and trivially guessable passwords (NIST SP 800-63B 3.1.1.2)."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(f"Das Passwort muss mindestens {MIN_PASSWORD_LENGTH} Zeichen lang sein.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise PasswordPolicyError("Das Passwort ist zu lang.")
    if _is_guessable(password):
        raise PasswordPolicyError(_TOO_SIMPLE)


def _canonical(password: str) -> str:
    """The same characters typed on another system may be encoded differently (ä = a + ¨)."""
    return unicodedata.normalize("NFC", password)


def hash_password(password: str) -> str:
    if not _HASH_SLOTS.acquire(timeout=_HASH_WAIT_S):
        raise AuthBusyError
    try:
        return _hasher.hash(_canonical(password))
    finally:
        _HASH_SLOTS.release()


def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant-effort verification (a dummy hash is checked if no user exists)."""
    if len(password) > MAX_PASSWORD_LENGTH:
        return False
    if not _HASH_SLOTS.acquire(timeout=_HASH_WAIT_S):
        raise AuthBusyError
    try:
        return _hasher.verify(password_hash or _dummy_hash, _canonical(password)) and password_hash is not None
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

    def create(self, client_hint: str, *, verified_hash: str | None = None) -> tuple[str, str]:
        """New session. With ``verified_hash`` only if that password is still valid –
        verification takes a while, and a password change or an erase in the
        meantime must not leave a session behind (``AccountChangedError``)."""
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        ts = now()
        with self.store.db.tx() as c:
            if verified_hash is not None:
                _require_unchanged(c, verified_hash)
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

    def revoke_by_id(self, session_id: str, except_hash: bytes) -> bool:
        """Revoke one *other* session by the short id ``list`` shows."""
        if not re.fullmatch(r"[0-9a-f]{16}", session_id) or except_hash.hex().startswith(session_id):
            return False
        with self.store.db.tx() as c:
            rows = c.execute("SELECT token_hash FROM sessions").fetchall()
            matches = [r["token_hash"] for r in rows if r["token_hash"].hex().startswith(session_id)]
            if len(matches) != 1:  # unknown or (astronomically unlikely) ambiguous
                return False
            c.execute("DELETE FROM sessions WHERE token_hash = ?", (matches[0],))
        return True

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
    return bool(header_value) and hmac.compare_digest(session.csrf_token.encode(), (header_value or "").encode())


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
    """Exponential back-off per client plus two global ceilings.

    * An attempt is counted when it *starts* (``begin``), so parallel requests
      cannot slip past the per-client limit while their password hashes are
      still running. ``success`` clears the counter again. (The global ceilings
      count finished failures and can be overshot by the few requests in flight.)
    * After 5 attempts without success a client must wait 2^(n-5) seconds
      (max 15 minutes).
    * The global ceilings (30 failures across all clients within a minute,
      300 within a day) stop spoofed or rotating client addresses from
      multiplying the free attempts. They block every client except trusted
      ones: a browser that carries a valid device token (see ``DeviceTrust``,
      survives restarts) or an address that logged in successfully since the
      last start. The owner's known devices are therefore not locked out.
    * A trusted browser has its own counter (``DeviceTrust.throttle_key``), so
      someone behind the same address cannot block it, and a stolen device token
      gains nothing from rotating addresses.
    """

    FREE_ATTEMPTS = 5
    MAX_DELAY = 15 * 60
    GLOBAL_WINDOW = 60
    GLOBAL_LIMIT = 30
    DAY_WINDOW = 24 * 3600
    DAY_LIMIT = 300
    MAX_TRACKED = 10_000
    MAX_TRUSTED = 64

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, tuple[int, float]] = {}
        self._global: deque[float] = deque()
        self._trusted: dict[str, None] = {}  # clients with a past successful login (insertion-ordered)

    def _ceiling_wait(self, t: float) -> int:
        while self._global and t - self._global[0] >= self.DAY_WINDOW:
            self._global.popleft()
        if len(self._global) >= self.DAY_LIMIT:
            return max(1, int(self.DAY_WINDOW - (t - self._global[-self.DAY_LIMIT]) + 0.999))
        if len(self._global) >= self.GLOBAL_LIMIT:
            oldest_in_window = self._global[-self.GLOBAL_LIMIT]
            if t - oldest_in_window < self.GLOBAL_WINDOW:
                return max(1, int(self.GLOBAL_WINDOW - (t - oldest_in_window) + 0.999))
        return 0

    def _wait(self, key: str, t: float, trusted_device: bool) -> int:
        ceiling = self._ceiling_wait(t)
        if ceiling and not trusted_device and key not in self._trusted:
            return ceiling
        count, last = self._failures.get(key, (0, 0.0))
        if count < self.FREE_ATTEMPTS:
            return 0
        delay = min(2 ** (count - self.FREE_ATTEMPTS), self.MAX_DELAY)
        return max(0, int(delay - (t - last) + 0.999))

    def retry_after(self, client: str, *, trusted_device: bool = False) -> int:
        """Seconds the client still has to wait (0 = may try now); records nothing."""
        with self._lock:
            return self._wait(client_key(client), time.monotonic(), trusted_device)

    def begin(self, client: str, *, trusted_device: bool = False) -> int:
        """Atomically check the limit and, if allowed, count the attempt.

        Returns the seconds to wait (> 0: rejected, nothing recorded).
        """
        key = client_key(client)
        with self._lock:
            t = time.monotonic()
            wait = self._wait(key, t, trusted_device)
            if wait:
                return wait
            count, _ = self._failures.pop(key, (0, 0.0))
            self._failures[key] = (count + 1, t)  # re-inserted: dict order = least recently used first
            while len(self._failures) > self.MAX_TRACKED:  # bound memory, evict the oldest entry only
                del self._failures[next(iter(self._failures))]
            return 0

    def fail(self, client: str) -> None:
        """Mark an attempt started with ``begin`` as failed (global ceilings only)."""
        with self._lock:
            self._global.append(time.monotonic())
            while len(self._global) > self.DAY_LIMIT:  # older entries can no longer decide anything
                self._global.popleft()

    def success(self, client: str) -> None:
        key = client_key(client)
        with self._lock:
            self._failures.pop(key, None)
            if key.startswith(DeviceTrust.KEY_PREFIX):
                return  # trusted through its cookie, says nothing about the address
            self._trusted.pop(key, None)
            self._trusted[key] = None
            while len(self._trusted) > self.MAX_TRUSTED:
                del self._trusted[next(iter(self._trusted))]

    def forget_trusted(self) -> None:
        """Withdraw the trust of every address (password change, sign-out of other devices)."""
        with self._lock:
            self._trusted.clear()


class DeviceTrust:
    """Long-lived random token for browsers the owner logged in with.

    The token only exempts its browser from the *global* brute-force
    ceilings and gives it a back-off counter of its own, so guesses from
    elsewhere cannot lock the owner out, not even after a restart. It is no
    credential: login still needs the password, and wrong passwords are
    throttled as for everyone else.
    """

    KEY_PREFIX = "device:"

    MAX_DEVICES = 20
    MAX_AGE_S = 400 * 24 * 3600  # browsers cap cookie lifetime at 400 days

    def __init__(self, store: Store) -> None:
        self.store = store

    def is_trusted(self, token: str | None) -> bool:
        if not token or len(token) > 128:
            return False
        row = self.store.db.conn().execute("SELECT last_seen FROM trusted_devices WHERE token_hash = ?", (_token_hash(token),)).fetchone()
        return row is not None and now() - row["last_seen"] < self.MAX_AGE_S

    def throttle_key(self, token: str | None) -> str | None:
        return self.KEY_PREFIX + _token_hash(token).hex() if token and self.is_trusted(token) else None

    def list(self) -> list[dict[str, int]]:
        rows = self.store.db.conn().execute("SELECT created_at, last_seen FROM trusted_devices ORDER BY last_seen DESC").fetchall()
        return [dict(r) for r in rows]

    def forget_others(self, token: str | None) -> None:
        """Withdraw trust from every device except the one with ``token``."""
        keep = _token_hash(token) if token and len(token) <= 128 else b""
        with self.store.db.tx() as c:
            c.execute("DELETE FROM trusted_devices WHERE token_hash != ?", (keep,))

    def remember(self, token: str | None, *, verified_hash: str | None = None) -> str:
        """Refresh a known token or issue a new one; returns the token to set.
        ``verified_hash`` as in ``SessionManager.create``."""
        ts = now()
        with self.store.db.tx() as c:
            if verified_hash is not None:
                _require_unchanged(c, verified_hash)
            if token and len(token) <= 128:
                updated = c.execute(
                    "UPDATE trusted_devices SET last_seen = ? WHERE token_hash = ? AND last_seen > ?",
                    (ts, _token_hash(token), ts - self.MAX_AGE_S),
                ).rowcount
                if updated:
                    return token
            token = secrets.token_urlsafe(32)
            c.execute(
                "INSERT INTO trusted_devices(token_hash, created_at, last_seen) VALUES(?, ?, ?)",
                (_token_hash(token), ts, ts),
            )
            c.execute(
                "DELETE FROM trusted_devices WHERE token_hash NOT IN "
                "(SELECT token_hash FROM trusted_devices ORDER BY last_seen DESC, rowid DESC LIMIT ?)",
                (self.MAX_DEVICES,),
            )
        return token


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
