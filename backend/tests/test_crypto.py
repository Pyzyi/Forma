from __future__ import annotations

import base64
import os
import stat
from pathlib import Path

import pytest

from app.core.crypto import Cipher, DecryptionError, KeyRing, load_or_create_master_key


@pytest.fixture
def cipher() -> Cipher:
    return Cipher(os.urandom(32))


def test_roundtrip_bytes_json_str(cipher: Cipher) -> None:
    assert cipher.decrypt(cipher.encrypt(b"\x00payload", "a"), "a") == b"\x00payload"
    value = {"hrv": 61, "nested": [1, 2.5, None], "text": "Übung"}
    assert cipher.decrypt_json(cipher.encrypt_json(value, "row:1"), "row:1") == value
    assert cipher.decrypt_str(cipher.encrypt_str("geheim", "s"), "s") == "geheim"


def test_nonce_is_random(cipher: Cipher) -> None:
    assert cipher.encrypt(b"same", "aad") != cipher.encrypt(b"same", "aad")


def test_ciphertext_does_not_contain_plaintext(cipher: Cipher) -> None:
    blob = cipher.encrypt_json({"exercise": "Bench Press"}, "x")
    assert b"Bench" not in blob


@pytest.mark.parametrize("position", [0, 1, 13, -1])
def test_tamper_detection(cipher: Cipher, position: int) -> None:
    blob = bytearray(cipher.encrypt(b"health data", "aad"))
    blob[position] ^= 0x01
    with pytest.raises(DecryptionError):
        cipher.decrypt(bytes(blob), "aad")


def test_truncated_blob_rejected(cipher: Cipher) -> None:
    blob = cipher.encrypt(b"x", "aad")
    for cut in (0, 1, 12, 28):
        with pytest.raises(DecryptionError):
            cipher.decrypt(blob[:cut], "aad")


def test_aad_mismatch_rejected(cipher: Cipher) -> None:
    blob = cipher.encrypt_json({"v": 1}, "daily:2024-01-01")
    with pytest.raises(DecryptionError):
        cipher.decrypt_json(blob, "daily:2024-01-02")


def test_wrong_key_rejected(cipher: Cipher) -> None:
    blob = cipher.encrypt(b"x", "aad")
    with pytest.raises(DecryptionError):
        Cipher(os.urandom(32)).decrypt(blob, "aad")


def test_keyring_purposes_are_separate() -> None:
    ring = KeyRing(os.urandom(32))
    blob = ring.secrets.encrypt_str("token", "secret:x")
    with pytest.raises(DecryptionError):
        ring.data.decrypt_str(blob, "secret:x")


def test_invalid_key_lengths() -> None:
    with pytest.raises(ValueError):
        Cipher(b"short")
    with pytest.raises(ValueError):
        KeyRing(b"x" * 31)


def test_key_file_created_with_0600(tmp_path: Path) -> None:
    key_file = tmp_path / "keys" / "master.key"
    key = load_or_create_master_key(key_file, None)
    assert len(key) == 32
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(key_file.parent.stat().st_mode) & 0o077 == 0
    # Second call returns the same key instead of overwriting it.
    assert load_or_create_master_key(key_file, None) == key


def test_key_file_with_wrong_length_rejected(tmp_path: Path) -> None:
    key_file = tmp_path / "bad.key"
    key_file.write_bytes(base64.b64encode(b"x" * 16))
    with pytest.raises(ValueError):
        load_or_create_master_key(key_file, None)


def test_env_key_takes_precedence(tmp_path: Path) -> None:
    raw = os.urandom(32)
    key_file = tmp_path / "unused.key"
    assert load_or_create_master_key(key_file, base64.b64encode(raw).decode()) == raw
    assert not key_file.exists()


@pytest.mark.parametrize("value", [base64.b64encode(b"x" * 16).decode(), "not base64!!"])
def test_env_key_invalid(tmp_path: Path, value: str) -> None:
    with pytest.raises(ValueError):
        load_or_create_master_key(tmp_path / "k", value)


def test_wrong_master_key_refuses_start(tmp_path: Path) -> None:
    from app.db.database import Database
    from app.db.store import Store

    db = Database(tmp_path / "forma.db")
    db.migrate()
    Store(db, KeyRing(os.urandom(32))).verify_master_key()  # first start writes the check value
    with pytest.raises(RuntimeError, match="Master-Schlüssel"):
        Store(db, KeyRing(os.urandom(32))).verify_master_key()


def test_rotate_master_key(tmp_path: Path) -> None:
    from app.core.crypto import erase_and_rotate

    key_file = tmp_path / "keys" / "master.key"
    first = load_or_create_master_key(key_file, None)
    second = erase_and_rotate(key_file, None, lambda: None)
    assert second is not None and second != first
    assert load_or_create_master_key(key_file, None) == second
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600
    assert [p.name for p in key_file.parent.iterdir()] == ["master.key"]  # no temp files left
    assert erase_and_rotate(key_file, base64.b64encode(os.urandom(32)).decode(), lambda: None) is None
