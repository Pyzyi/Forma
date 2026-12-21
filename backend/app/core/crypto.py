"""Envelope encryption for data at rest.

Design (aligned with BSI TR-02102-1):
* One 256-bit master key, kept outside the database (key file / Docker secret).
* Purpose-bound sub-keys derived with HKDF-SHA256, so a key is never reused
  across purposes (credentials vs. health data).
* AES-256-GCM with a random 96-bit nonce per message.
* Associated data binds every ciphertext to its storage location (table, row),
  so encrypted blobs cannot be swapped between rows undetected.

Blob layout: ``version (1 byte) || nonce (12 bytes) || ciphertext+tag``.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import json
import logging
import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

log = logging.getLogger(__name__)

_VERSION = 1
_NONCE_LEN = 12
_KEY_LEN = 32
_PAD_TO = 256


class DecryptionError(Exception):
    """Raised when a blob cannot be authenticated (tampered or wrong key)."""


def _derive(master: bytes, purpose: str) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=_KEY_LEN,
        salt=b"forma-hkdf-salt-v1",
        info=f"forma/{purpose}/v1".encode(),
    ).derive(master)


class Cipher:
    """AES-256-GCM cipher bound to one purpose-specific key."""

    def __init__(self, key: bytes) -> None:
        if len(key) != _KEY_LEN:
            raise ValueError("key must be 32 bytes")
        self._aead = AESGCM(key)

    def encrypt(self, plaintext: bytes, aad: str) -> bytes:
        nonce = os.urandom(_NONCE_LEN)
        return bytes([_VERSION]) + nonce + self._aead.encrypt(nonce, plaintext, aad.encode())

    def decrypt(self, blob: bytes, aad: str) -> bytes:
        if len(blob) < 1 + _NONCE_LEN + 16 or blob[0] != _VERSION:
            raise DecryptionError("unsupported or truncated ciphertext")
        nonce = blob[1 : 1 + _NONCE_LEN]
        try:
            return self._aead.decrypt(nonce, blob[1 + _NONCE_LEN :], aad.encode())
        except InvalidTag as exc:
            raise DecryptionError("ciphertext authentication failed") from exc

    def encrypt_json(self, value: Any, aad: str) -> bytes:
        """JSON padded with spaces: AES-GCM keeps the length, and that alone would
        tell "male" from "female" or a long note from none."""
        raw = json.dumps(value, separators=(",", ":")).encode()
        return self.encrypt(raw + b" " * (-len(raw) % _PAD_TO), aad)

    def decrypt_json(self, blob: bytes, aad: str) -> Any:
        return json.loads(self.decrypt(blob, aad))

    def encrypt_str(self, value: str, aad: str) -> bytes:
        return self.encrypt(value.encode(), aad)

    def decrypt_str(self, blob: bytes, aad: str) -> str:
        return self.decrypt(blob, aad).decode()


class KeyRing:
    """Holds the purpose-specific ciphers derived from the master key."""

    def __init__(self, master: bytes) -> None:
        if len(master) != _KEY_LEN:
            raise ValueError("master key must be 32 bytes")
        self.secrets = Cipher(_derive(master, "secrets"))
        self.data = Cipher(_derive(master, "health-data"))
        self._row_ids = _derive(master, "row-ids")

    def row_id(self, content: str) -> str:
        """Stable id for content without one. Keyed: ids are stored in plain text,
        and an ordinary hash of a body weight could simply be guessed."""
        return hmac.new(self._row_ids, content.encode(), hashlib.sha256).hexdigest()[:24]


def load_or_create_master_key(key_file: Path, env_b64: str | None) -> bytes:
    """Return the master key from env, an existing key file, or a new key file.

    A newly generated key is written atomically with mode 0600.
    """
    if env_b64:
        key = base64.b64decode(env_b64, validate=True)
        if len(key) != _KEY_LEN:
            raise ValueError("FORMA_MASTER_KEY must decode to 32 bytes")
        return key

    if key_file.exists():
        raw = key_file.read_bytes().strip()
        key = base64.b64decode(raw, validate=True)
        if len(key) != _KEY_LEN:
            raise ValueError(f"key file {key_file} does not contain a 32-byte key")
        mode = key_file.stat().st_mode & 0o777
        if mode & 0o077:
            log.warning("Key file permissions are too open (%o); expected 0600 or 0400", mode)
        return key

    key = secrets.token_bytes(_KEY_LEN)
    tmp = _write_temp(key_file, key)
    try:
        os.link(tmp, key_file)  # unlike a rename, fails if another start was faster
    except FileExistsError:
        return load_or_create_master_key(key_file, None)
    except OSError:  # file system without hard links
        os.replace(tmp, key_file)
    finally:
        tmp.unlink(missing_ok=True)
    _sync_directory(key_file.parent)
    log.warning(
        "Generated a new master key at %s. Back it up separately from the data volume – without it the encrypted data cannot be recovered.",
        key_file,
    )
    return key


def _write_temp(key_file: Path, key: bytes) -> Path:
    """Write ``key`` durably next to ``key_file``; the caller moves it into place."""
    key_file.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = key_file.with_name(f".{key_file.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(base64.b64encode(key) + b"\n")
            fh.flush()
            os.fsync(fh.fileno())
    except OSError:
        tmp.unlink(missing_ok=True)
        raise
    return tmp


def _sync_directory(path: Path) -> None:
    """Make a rename durable. Best effort: some network file systems refuse it,
    and the key is in place by then – that must not count as a failure."""
    with contextlib.suppress(OSError):
        directory = os.open(path, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def erase_and_rotate(key_file: Path, env_b64: str | None, erase: Callable[[], None]) -> bytes | None:
    """Run ``erase`` and replace the key file with a fresh key.

    Old backups of the data volume then become undecryptable with the current
    key file. Returns None when the key could not be replaced: it is supplied
    via environment variable, or the key file is read-only (e.g. a Docker
    secret). The erase always runs; the new key is prepared before it.
    """
    if env_b64:
        erase()
        log.warning("Master key comes from FORMA_MASTER_KEY and cannot be rotated automatically – replace it manually.")
        return None
    key = secrets.token_bytes(_KEY_LEN)
    tmp: Path | None = None
    try:
        tmp = _write_temp(key_file, key)
    except OSError as exc:
        log.warning("No new master key can be written next to %s (%s)", key_file, type(exc).__name__)
    try:
        erase()
        if tmp is not None and _replace_key(tmp, key_file):
            return key
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)
    log.warning("The master key was NOT rotated – replace it manually, otherwise old backups stay readable.")
    return None


def _replace_key(tmp: Path, key_file: Path) -> bool:
    try:
        os.replace(tmp, key_file)
    except OSError as exc:  # e.g. a bind-mounted single file
        log.warning("The master key file %s cannot be replaced (%s)", key_file, type(exc).__name__)
        return False
    _sync_directory(key_file.parent)
    log.warning("Master key rotated after full erasure. Replace any backup of %s with the new key.", key_file)
    return True
