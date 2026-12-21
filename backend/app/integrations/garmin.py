"""Garmin Connect integration via Garmin's official *Personal API*.

https://developer.garmin.com/gc-developer-program/personal/personal-api/

* The user creates a personal API key in Garmin Connect (Settings → Personal
  API Token). Keys expire after 30 days to one year and can be revoked there.
* Forma stores only that key – encrypted (see ``Store.set_secret``). The
  Garmin password is never seen. No unofficial library is involved.
* The key is exchanged for a short-lived bearer token (JWT, ≤ 24 h). The token
  lives in memory only and is re-issued when it is about to expire.
* Upstream responses are untrusted: size-capped, type-checked and reduced to
  the few fields the app uses (data minimisation) before anything is stored.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any, Protocol

import httpx

from .base import IntegrationError, as_dict, as_list, day_str, dig, integer, num, prune, text

log = logging.getLogger(__name__)

BASE_URLS = {
    "global": "https://personal.connectapi.garmin.com",
    "cn": "https://personal.connectapi.garmin.cn",
}
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"  # noqa: S105  # nosec B105 - URL path

# The key is sent in an HTTP header: printable ASCII only, no whitespace.
API_KEY_RE = re.compile(r"^[\x21-\x7e]{16,1024}$")
JWT_RE = re.compile(r"^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*$")
MAX_TOKEN_LEN = 16_384
TOKEN_MAX_LIFETIME_S = 24 * 3600
TOKEN_REFRESH_MARGIN_S = 3600  # re-issue tokens that expire within the hour
MIN_REISSUE_INTERVAL_S = 600

MAX_RESPONSE_BYTES = 8 * 1024 * 1024
CHUNK_DAYS = 28  # the sleep range endpoint allows at most 31 days
WEIGHT_CHUNK_DAYS = 364  # documented maximum of the weight range endpoint
ACTIVITY_PAGE_SIZE = 99  # documented default page size
MAX_ACTIVITY_PAGES = 200
CALL_DELAY_S = 0.2  # be polite to Garmin; avoids 429 during backfill

STRENGTH_TYPES = {"strength_training", "indoor_strength", "hiit", "fitness_equipment"}


# ---------------------------------------------------------------------------
# Normalisers (pure functions – unit tested)
# ---------------------------------------------------------------------------


def _kg(value: Any) -> float | None:
    """Weight in kilograms; older Garmin endpoints reported grams."""
    v = num(value, 0, 500_000)
    if v is None or v == 0:
        return None
    kg = v / 1000 if v > 500 else v
    return round(kg, 2) if 20 <= kg <= 400 else None


def normalize_summary(s: Any) -> dict[str, Any]:
    """One entry of ``/usersummary-service/v2/dailysummaries``."""
    s = as_dict(s)
    move, cal, hr = as_dict(s.get("movement")), as_dict(s.get("calories")), as_dict(s.get("heartRate"))
    steps, bb = as_dict(move.get("steps")), as_dict(s.get("bodyBattery"))
    intensity, stress = as_dict(s.get("intensityMinutes")), as_dict(s.get("stress"))
    return prune(
        {
            "steps": integer(steps.get("value"), 0, 300_000),
            "step_goal": integer(steps.get("goal"), 0, 300_000),
            "distance_m": integer(steps.get("distanceInMeters"), 0, 1_000_000),
            "calories_total": integer(cal.get("burnedTotal"), 0, 20_000),
            "calories_active": integer(cal.get("burnedActive"), 0, 20_000),
            "floors": integer(dig(move, "floorsAscended", "value"), 0, 2_000),
            "resting_hr": integer(hr.get("restingValue"), 25, 150),
            "min_hr": integer(hr.get("minValue"), 20, 200),
            "max_hr": integer(hr.get("maxValue"), 40, 240),
            "stress_avg": integer(stress.get("avgLevel"), 0, 100),
            "body_battery_high": integer(bb.get("maxValue"), 0, 100),
            "body_battery_low": integer(bb.get("minValue"), 0, 100),
            "body_battery_latest": integer(bb.get("latestValue"), 0, 100),
            "body_battery_charged": integer(bb.get("chargedValue"), 0, 100),
            "body_battery_drained": integer(bb.get("drainedValue"), 0, 100),
            "intensity_min_moderate": integer(intensity.get("moderate"), 0, 1440),
            "intensity_min_vigorous": integer(intensity.get("vigorous"), 0, 1440),
            "spo2_avg": integer(dig(s, "pulseOx", "avgValue"), 50, 100),
            "respiration_avg": num(dig(s, "respiration", "avgValue"), 4, 60),
        }
    )


def _local_iso(value: Any) -> str | None:
    """A *Local timestamp as 'YYYY-MM-DDTHH:MM' wall-clock time.

    Garmin sends either epoch milliseconds that encode local wall-clock time as
    if it were UTC, or an ISO date-time string without offset.
    """
    if isinstance(value, str):
        s = text(value, 40)
        if not s:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "").replace(" ", "T"))
        except ValueError:
            return None
        return dt.strftime("%Y-%m-%dT%H:%M")
    v = num(value, 0, 4_102_444_800_000)
    if v is None:
        return None
    return datetime.fromtimestamp(v / 1000, tz=UTC).strftime("%Y-%m-%dT%H:%M")


def normalize_sleep(d: Any) -> dict[str, Any]:
    """A ``DailySleepDTO`` (also accepts the legacy ``{"dailySleepDTO": …}`` wrapper)."""
    dto = as_dict(d)
    if isinstance(dto.get("dailySleepDTO"), dict):
        dto = dto["dailySleepDTO"]
    return prune(
        {
            "total_s": integer(dto.get("sleepTimeSeconds"), 0, 86_400),
            "deep_s": integer(dto.get("deepSleepSeconds"), 0, 86_400),
            "light_s": integer(dto.get("lightSleepSeconds"), 0, 86_400),
            "rem_s": integer(dto.get("remSleepSeconds"), 0, 86_400),
            "awake_s": integer(dto.get("awakeSleepSeconds"), 0, 86_400),
            "score": integer(dig(dto, "sleepScores", "overall", "value"), 0, 100),
            "start": _local_iso(dto.get("sleepStartTimestampLocal")),
            "end": _local_iso(dto.get("sleepEndTimestampLocal")),
            "respiration_avg": num(dto.get("averageRespirationValue"), 4, 60),
        }
    )


def normalize_hrv(d: Any) -> dict[str, Any]:
    """A ``HrvSummaryDTO`` (also accepts ``{"hrvSummary": …}``)."""
    s = as_dict(d)
    if isinstance(s.get("hrvSummary"), dict):
        s = s["hrvSummary"]
    status = text(s.get("status"), 20)
    return prune(
        {
            "last_night": integer(s.get("lastNightAvg"), 5, 300),
            "weekly_avg": integer(s.get("weeklyAvg"), 5, 300),
            "status": status.lower() if status else None,
            "baseline_low": integer(dig(s, "baseline", "balancedLow"), 5, 300),
            "baseline_high": integer(dig(s, "baseline", "balancedUpper"), 5, 300),
        }
    )


def normalize_vo2max(item: Any) -> tuple[str, float] | None:
    """One ``MaxMetDTO`` → (day, generic VO2max)."""
    generic = as_dict(dig(item, "generic"))
    day = day_str(generic.get("calendarDate"))
    value = num(generic.get("vo2MaxPreciseValue"), 10, 100) or num(generic.get("vo2MaxValue"), 10, 100)
    if not day or value is None:
        return None
    return day, round(value, 1)


def normalize_hr_zones(zones: Any) -> dict[str, Any]:
    """Max HR and lactate threshold HR from the heart-rate zone settings."""
    entries = [z for z in as_list(zones) if isinstance(z, dict)]
    default = [z for z in entries if z.get("sport") == "DEFAULT"]
    entry = (default or entries or [{}])[0]
    return prune(
        {
            "max_hr": integer(entry.get("maxHeartRateUsed"), 120, 230),
            "lactate_threshold_hr": integer(entry.get("lactateThresholdHeartRateUsed"), 80, 220),
        }
    )


def _parse_gmt(value: Any) -> int | None:
    s = text(value, 30)
    if not s:
        return None
    try:
        return int(datetime.fromisoformat(s.replace(" ", "T")).replace(tzinfo=UTC).timestamp())
    except ValueError:
        return None


def normalize_activity(a: Any) -> tuple[str, int, dict[str, Any]] | None:
    """One ``SummarizedActivityDTO``. GPS, comments, likes etc. are dropped."""
    a = as_dict(a)
    activity_id = integer(a.get("activityId"), 0, 10**15)
    start_ts = _parse_gmt(a.get("startTimeGMT"))
    if activity_id is None or start_ts is None:
        return None
    type_key = text(dig(a, "activityType", "typeKey"), 40) or "other"
    duration = num(a.get("duration"), 0, 7 * 86_400) or 0
    payload = prune(
        {
            "type": type_key,
            "name": text(a.get("activityName"), 80),
            "start_local": (text(a.get("startTimeLocal"), 19) or "").replace(" ", "T") or None,
            "duration_s": int(duration),
            "distance_m": integer(a.get("distance"), 0, 1_000_000),
            "calories": integer(a.get("calories"), 0, 20_000),
            "avg_hr": integer(a.get("averageHR"), 25, 240),
            "max_hr": integer(a.get("maxHR"), 25, 250),
            "training_load": num(a.get("activityTrainingLoad"), 0, 2_000),
            "aerobic_te": num(a.get("aerobicTrainingEffect"), 0, 5),
            "anaerobic_te": num(a.get("anaerobicTrainingEffect"), 0, 5),
            "elevation_gain_m": integer(a.get("elevationGain"), 0, 20_000),
            "avg_speed_mps": num(a.get("averageSpeed"), 0, 100),
        }
    )
    payload["end_ts"] = start_ts + int(duration)
    return f"garmin:{activity_id}", start_ts, payload


def normalize_weighins(items: Any) -> list[tuple[str, str, dict[str, Any]]]:
    """``DateWeightDTO`` entries (also accepts the legacy ``dateWeightList`` wrapper)."""
    if isinstance(items, dict):
        items = items.get("dateWeightList")
    out = []
    for item in as_list(items):
        if not isinstance(item, dict):
            continue
        day = day_str(item.get("calendarDate"))
        weight = _kg(item.get("weight"))
        if not day or weight is None:
            continue
        sample = integer(item.get("samplePk") or item.get("timestampGMT") or item.get("date"), 0, 10**15) or 0
        out.append(
            (
                f"garmin:{day}:{sample}",
                day,
                prune(
                    {
                        "weight_kg": weight,
                        "fat_percent": num(item.get("bodyFat"), 2, 70),
                        "bmi": num(item.get("bmi"), 10, 80),
                    }
                ),
            )
        )
    return out


def _jwt_expiry(token: str) -> float | None:
    """The ``exp`` claim of a JWT. The signature is not ours to verify – the
    value only decides when to ask Garmin for a fresh token."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, TypeError):
        return None
    return num(claims.get("exp") if isinstance(claims, dict) else None, 0, 4_102_444_800)


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class GarminSession(Protocol):
    def profile(self) -> dict[str, Any]: ...
    def days(self, start: str, end: str) -> tuple[dict[str, dict[str, Any]], bool]: ...
    def activities(self, start: str, end: str) -> list[tuple[str, int, dict[str, Any]]]: ...
    def weighins(self, start: str, end: str) -> list[tuple[str, str, dict[str, Any]]]: ...
    def close(self) -> None: ...


class _SoftError(Exception):
    """A single call failed; the sync continues and retries that span later."""


def _iso(day: str) -> str:
    """Only well-formed calendar dates ever reach a URL path."""
    return date.fromisoformat(day).isoformat()


def _date_chunks(start: str, end: str, size: int) -> list[tuple[str, str]]:
    s, e = date.fromisoformat(start), date.fromisoformat(end)
    out = []
    while s <= e:
        chunk_end = min(e, s + timedelta(days=size - 1))
        out.append((s.isoformat(), chunk_end.isoformat()))
        s = chunk_end + timedelta(days=1)
    return out


class _LiveSession:
    def __init__(self, connector: GarminConnector, api_key: str) -> None:
        self._connector = connector
        self._api_key = api_key
        self._http = connector.http_client()
        self.failed_calls = 0

    def close(self) -> None:
        self._http.close()

    # -- transport -----------------------------------------------------------
    def _request(self, path: str, params: dict[str, Any] | None, token: str) -> tuple[int, bytes]:
        try:
            with self._http.stream(
                "GET", path, params=params, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
            ) as resp:
                raw = bytearray()
                for chunk in resp.iter_bytes():
                    raw += chunk
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise _SoftError("response too large")
                return resp.status_code, bytes(raw)
        except httpx.TimeoutException as exc:
            raise _SoftError("timeout") from exc
        except httpx.HTTPError as exc:
            raise IntegrationError("Garmin Connect ist momentan nicht erreichbar.") from exc

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        status, raw = self._request(path, params, self._connector.token(self._api_key))
        if status == 401:  # token revoked or expired early – re-issue once
            status, raw = self._request(path, params, self._connector.token(self._api_key, force=True))
            if status == 401:
                raise IntegrationError(GarminConnector.AUTH_MESSAGE, auth=True)
        if status == 429:
            raise IntegrationError("Garmin begrenzt gerade die Anfragen. Später erneut versuchen.", rate_limited=True)
        if status in (204, 404) or (status == 200 and not raw):
            return None
        if status != 200:
            raise _SoftError(f"status {status}")
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise _SoftError("invalid json") from exc

    def _call(self, path: str, params: dict[str, Any] | None = None) -> Any:
        time.sleep(CALL_DELAY_S)
        try:
            return self._get(path, params)
        except _SoftError as exc:
            log.info("Garmin call %s failed: %s", path.split("/", 2)[1] if "/" in path else "?", exc)
            self.failed_calls += 1
            return None

    # -- data ----------------------------------------------------------------
    def profile(self) -> dict[str, Any]:
        out = normalize_hr_zones(self._call("/biometric-service/heartRateZones/v2", {"generateDefaults": "false"}))
        end = date.today()
        start = end - timedelta(days=CHUNK_DAYS * 2)
        vo2 = [v for v in (normalize_vo2max(i) for i in as_list(self._call(f"/metrics-service/metrics/maxmet/daily/{start}/{end}"))) if v]
        if vo2:
            out["vo2max"] = max(vo2)[1]  # most recent day
        return out

    def days(self, start: str, end: str) -> tuple[dict[str, dict[str, Any]], bool]:
        """Daily metrics for an inclusive range of at most ``CHUNK_DAYS`` days.

        Returns the payload per day and whether every call succeeded.
        """
        start, end = _iso(start), _iso(end)
        before = self.failed_calls
        out: dict[str, dict[str, Any]] = {}

        def put(day: Any, key: str | None, value: Any) -> None:
            d = day_str(day)
            if not d or not start <= d <= end or not value:
                return
            if key is None:
                out.setdefault(d, {}).update(value)
            else:
                out.setdefault(d, {})[key] = value

        summaries = self._call("/usersummary-service/v2/dailysummaries", {"startDate": start, "endDate": end})
        for s in as_list(dig(summaries, "data")):
            put(dig(s, "calendarDate"), None, normalize_summary(s))
        sleep = self._call("/sleep-service/sleep/dailySleepSummariesByDate", {"startDate": start, "endDate": end})
        for s in as_list(sleep):
            put(dig(s, "calendarDate"), "sleep", normalize_sleep(s))
        hrv = self._call(f"/hrv-service/hrv/daily/{start}/{end}")
        for s in as_list(dig(hrv, "hrvSummaries")):
            put(dig(s, "calendarDate"), "hrv", normalize_hrv(s))
        for item in as_list(self._call(f"/metrics-service/metrics/maxmet/daily/{start}/{end}")):
            if v := normalize_vo2max(item):
                put(v[0], "vo2max", v[1])
        return out, self.failed_calls == before

    def activities(self, start: str, end: str) -> list[tuple[str, int, dict[str, Any]]]:
        start, end = _iso(start), _iso(end)
        out: list[tuple[str, int, dict[str, Any]]] = []
        for page in range(MAX_ACTIVITY_PAGES):
            items = as_list(
                self._call(
                    "/activitylist-service/activities/search/activities",
                    {
                        "start": page * ACTIVITY_PAGE_SIZE,
                        "limit": ACTIVITY_PAGE_SIZE,
                        "startDate": start,
                        "endDate": end,
                        "sortOrder": "asc",
                    },
                )
            )
            out.extend(n for a in items if (n := normalize_activity(a)))
            if len(items) < ACTIVITY_PAGE_SIZE:
                break
        return out

    def weighins(self, start: str, end: str) -> list[tuple[str, str, dict[str, Any]]]:
        out: list[tuple[str, str, dict[str, Any]]] = []
        for s, e in _date_chunks(_iso(start), _iso(end), WEIGHT_CHUNK_DAYS):
            out.extend(normalize_weighins(self._call(f"/weight-service/weight/all/{s}/{e}")))
        return out


class GarminConnector:
    """Entry point used by the API layer and the sync engine."""

    AUTH_MESSAGE = (
        "Garmin hat den API-Schlüssel abgelehnt. Er ist ungültig, abgelaufen oder wurde widerrufen – "
        "bitte in Garmin Connect einen neuen Schlüssel erstellen."
    )

    def __init__(
        self,
        region: str = "global",
        transport: httpx.BaseTransport | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        if region not in BASE_URLS:
            raise ValueError("unknown Garmin region")
        self.base_url = BASE_URLS[region]
        self._transport = transport
        self._clock = clock
        self._lock = threading.Lock()
        # (fingerprint of the key, token, expiry, issued, expiry known) – memory only.
        self._cached: tuple[str, str, float, float, bool] | None = None

    def http_client(self) -> httpx.Client:
        return httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(30.0, connect=10.0),
            transport=self._transport,
            follow_redirects=False,
        )

    @staticmethod
    def check_key_format(api_key: str) -> None:
        if not API_KEY_RE.fullmatch(api_key):
            raise IntegrationError("Der Garmin-API-Schlüssel hat ein ungültiges Format.", auth=True)

    def token(self, api_key: str, *, force: bool = False) -> str:
        """A bearer token for ``api_key``, re-issued shortly before it expires."""
        self.check_key_format(api_key)
        fingerprint = hashlib.sha256(api_key.encode()).hexdigest()
        with self._lock:
            cached, now = self._cached, self._clock()
            # A key that itself expires soon yields short tokens: those are not
            # re-issued on every request, only every few minutes.
            if (
                not force
                and cached is not None
                and cached[0] == fingerprint
                and now < cached[2]
                and (cached[2] - now > TOKEN_REFRESH_MARGIN_S or now - cached[3] < MIN_REISSUE_INTERVAL_S)
            ):
                return cached[1]
            token, expiry, known = self._exchange(api_key)
            self._cached = (fingerprint, token, expiry, now, known)
            return token

    def forget_token(self) -> None:
        with self._lock:
            self._cached = None

    def key_expires_at(self) -> int | None:
        """When the API key itself runs out, if Garmin's last token revealed it.

        Tokens live 24 h unless the key expires sooner – a shorter token
        lifetime therefore marks the key's expiry.
        """
        with self._lock:
            cached = self._cached
        if cached is None or not cached[4] or cached[2] - cached[3] > TOKEN_MAX_LIFETIME_S - TOKEN_REFRESH_MARGIN_S:
            return None
        return int(cached[2])

    def _exchange(self, api_key: str) -> tuple[str, float, bool]:
        try:
            with self.http_client() as http:
                resp = http.post(TOKEN_PATH, headers={"Authorization": f"ApiKey {api_key}", "Accept": "*/*"})
        except httpx.HTTPError as exc:
            raise IntegrationError("Garmin Connect ist momentan nicht erreichbar.") from exc
        if resp.status_code in (400, 401, 403):
            raise IntegrationError(self.AUTH_MESSAGE, auth=True)
        if resp.status_code == 429:
            raise IntegrationError("Garmin begrenzt gerade die Anfragen. Später erneut versuchen.", rate_limited=True)
        if resp.status_code != 200 or len(resp.content) > MAX_TOKEN_LEN:
            raise IntegrationError("Garmin Connect ist momentan nicht erreichbar.")
        token = resp.text.strip()
        if not JWT_RE.fullmatch(token):
            raise IntegrationError("Garmin lieferte ein unerwartetes Token.")
        now = self._clock()
        expiry = _jwt_expiry(token)
        if expiry is None:  # unknown lifetime → use the token for one hour
            return token, now + 2 * TOKEN_REFRESH_MARGIN_S, False
        # Never trust a lifetime beyond what Garmin documents.
        return token, min(expiry, now + TOKEN_MAX_LIFETIME_S), True

    def validate(self, api_key: str) -> None:
        """Exchange the key once – proves that Garmin accepts it."""
        self.token(api_key, force=True)

    def session(self, api_key: str) -> GarminSession:
        return _LiveSession(self, api_key)
