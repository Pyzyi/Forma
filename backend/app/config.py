"""Runtime configuration, read once from environment variables.

All settings have safe defaults. Nothing secret is configured here except the
optional master key, which is preferably supplied as a file (Docker secret).
"""

from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(f"FORMA_{name}", default).strip()


def _env_int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = _env(name, str(default))
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"FORMA_{name} must be an integer") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"FORMA_{name} must be between {minimum} and {maximum}")
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = _env(name, "true" if default else "false").lower()
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ValueError(f"FORMA_{name} must be a boolean")


def _parse_networks(raw: str) -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    networks = []
    for part in (p.strip() for p in raw.split(",")):
        if part:
            networks.append(ipaddress.ip_network(part, strict=False))
    return tuple(networks)


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    key_file: Path
    master_key_b64: str | None
    cookie_secure: str  # "auto" | "true" | "false"
    trusted_proxies: tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]
    session_idle_minutes: int
    session_absolute_hours: int
    sync_interval_minutes: int
    initial_backfill_days: int
    log_level: str
    demo_mode: bool
    setup_code: str | None
    static_dir: Path
    allowed_hosts: tuple[str, ...] = field(default_factory=tuple)
    garmin_region: str = "global"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "forma.db"


def load_settings() -> Settings:
    data_dir = Path(_env("DATA_DIR", "/data"))
    cookie_secure = _env("COOKIE_SECURE", "auto").lower()
    if cookie_secure not in {"auto", "true", "false"}:
        raise ValueError("FORMA_COOKIE_SECURE must be auto, true or false")
    level = _env("LOG_LEVEL", "INFO").upper()
    if level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        raise ValueError("FORMA_LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR")
    region = _env("GARMIN_REGION", "global").lower()
    if region not in {"global", "cn"}:
        raise ValueError("FORMA_GARMIN_REGION must be global or cn")
    hosts = tuple(h.strip().lower() for h in _env("ALLOWED_HOSTS", "").split(",") if h.strip())
    default_static = Path(__file__).resolve().parent.parent / "static"
    return Settings(
        data_dir=data_dir,
        key_file=Path(_env("KEY_FILE", "/keys/master.key")),
        master_key_b64=os.environ.get("FORMA_MASTER_KEY") or None,
        cookie_secure=cookie_secure,
        trusted_proxies=_parse_networks(_env("TRUSTED_PROXIES", "")),
        session_idle_minutes=_env_int("SESSION_IDLE_MINUTES", 720, 5, 10080),
        session_absolute_hours=_env_int("SESSION_ABSOLUTE_HOURS", 168, 1, 720),
        sync_interval_minutes=_env_int("SYNC_INTERVAL_MINUTES", 120, 15, 1440),
        initial_backfill_days=_env_int("INITIAL_BACKFILL_DAYS", 90, 7, 365),
        log_level=level,
        demo_mode=_env_bool("DEMO", False),
        setup_code=os.environ.get("FORMA_SETUP_CODE") or None,
        static_dir=Path(_env("STATIC_DIR", str(default_static))),
        allowed_hosts=hosts,
        garmin_region=region,
    )
