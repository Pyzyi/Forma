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
import zlib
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
BATTERY_CHUNKS = 48  # half-hour resolution
CALL_DELAY_S = 0.2  # be polite to Garmin; avoids 429 during backfill

HRV_STATUSES = {"poor", "low", "unbalanced", "balanced"}
STRENGTH_TYPES = {"strength_training", "indoor_strength", "hiit", "fitness_equipment"}


# ---------------------------------------------------------------------------
# Normalisers (pure functions – unit tested)
# ---------------------------------------------------------------------------


def _kg(value: Any, lowest: float = 20) -> float | None:
    """Weight in kilograms; older Garmin endpoints reported grams."""
    v = num(value, 0, 500_000)
    if v is None or v == 0:
        return None
    kg = v / 1000 if v > 500 else v
    return round(kg, 2) if lowest <= kg <= 400 else None


def _ms_to_s(value: Any) -> int | None:
    ms = num(value, 0, 86_400_000)
    return None if ms is None else round(ms / 1000)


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
            # From the food diary connected to Garmin Connect, e.g. MyFitnessPal; 0: nothing logged.
            "calories_eaten": integer(cal.get("consumedValue"), 0, 20_000),
            "calories_goal": integer(cal.get("consumedGoal"), 0, 20_000),
            "floors": integer(dig(move, "floorsAscended", "value"), 0, 2_000),
            "resting_hr": integer(hr.get("restingValue"), 25, 150),
            "min_hr": integer(hr.get("minValue"), 20, 200),
            "max_hr": integer(hr.get("maxValue"), 40, 240),
            "stress_avg": integer(stress.get("avgLevel"), 0, 100),
            "stress_rest_s": _ms_to_s(stress.get("restDurationInMillis")),
            "stress_low_s": _ms_to_s(stress.get("lowStressDurationInMillis")),
            "stress_medium_s": _ms_to_s(stress.get("mediumStressDurationInMillis")),
            "stress_high_s": _ms_to_s(stress.get("highStressDurationInMillis")),
            "body_battery_high": integer(bb.get("maxValue"), 0, 100),
            "body_battery_low": integer(bb.get("minValue"), 0, 100),
            "body_battery_latest": integer(bb.get("latestValue"), 0, 100),
            "body_battery_charged": integer(bb.get("chargedValue"), 0, 100),
            "body_battery_drained": integer(bb.get("drainedValue"), 0, 100),
            "intensity_min_moderate": integer(intensity.get("moderate"), 0, 1440),
            "intensity_min_vigorous": integer(intensity.get("vigorous"), 0, 1440),
            "spo2_avg": integer(dig(s, "pulseOx", "avgValue"), 50, 100),
            "respiration_avg": num(dig(s, "respiration", "avgValue"), 4, 60),
            # When the watch last delivered data – later than that nothing is known.
            "measured_until": integer(_epoch(dig(s, "wellnessChronology", "endTimestampGmt")), 0, 4_102_444_800),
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
        return dt.replace(tzinfo=None).isoformat(timespec="minutes") if 2000 <= dt.year < 2100 else None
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
            "avg_hr": integer(dto.get("avgHeartRate"), 25, 150),
            "spo2_avg": integer(dto.get("averageSpO2Value"), 50, 100),
            "awakenings": integer(dto.get("awakeCount"), 0, 100),
        }
    )


def normalize_hrv(d: Any) -> dict[str, Any]:
    """A ``HrvSummaryDTO`` (also accepts ``{"hrvSummary": …}``)."""
    s = as_dict(d)
    if isinstance(s.get("hrvSummary"), dict):
        s = s["hrvSummary"]
    status = (text(s.get("status"), 20) or "").lower()
    return prune(
        {
            "last_night": integer(s.get("lastNightAvg"), 5, 300),
            "weekly_avg": integer(s.get("weeklyAvg"), 5, 300),
            # NONE (baseline still building) and INVALID are no status.
            "status": status if status in HRV_STATUSES else None,
            "baseline_low": integer(dig(s, "baseline", "balancedLow"), 5, 300),
            "baseline_high": integer(dig(s, "baseline", "balancedUpper"), 5, 300),
        }
    )


def normalize_vo2max(item: Any) -> tuple[str, float] | None:
    """One ``MaxMetDTO`` → (day, VO2max): running/walking first, cycling otherwise."""
    for sport in ("generic", "cycling"):
        entry = as_dict(dig(item, sport))
        day = day_str(entry.get("calendarDate"))
        value = num(entry.get("vo2MaxPreciseValue"), 10, 100) or num(entry.get("vo2MaxValue"), 10, 100)
        if day and value is not None:
            return day, round(value, 1)
    return None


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


def normalize_weighins(items: Any) -> list[tuple[str | None, str, dict[str, Any]]]:
    """``DateWeightDTO`` entries (also accepts the legacy ``dateWeightList`` wrapper).

    The id is None if Garmin gave the measurement none; the store derives one.
    """
    if isinstance(items, dict):
        items = items.get("dateWeightList")
    out: list[tuple[str | None, str, dict[str, Any]]] = []
    for item in as_list(items):
        if not isinstance(item, dict):
            continue
        day = day_str(item.get("calendarDate"))
        weight = _kg(item.get("weight"))
        if not day or weight is None:
            continue
        payload = prune(
            {
                "weight_kg": weight,
                "fat_percent": num(item.get("bodyFat"), 2, 70),
                "bmi": num(item.get("bmi"), 10, 80),
                # Only scales that measure body composition deliver these.
                "water_percent": num(item.get("bodyWater"), 20, 80),
                "muscle_mass_kg": _kg(item.get("muscleMass"), 5),
                "visceral_fat": num(item.get("visceralFat"), 1, 60),
            }
        )
        sample = integer(item.get("samplePk") or item.get("timestampGMT"), 0, 10**15)
        out.append((f"garmin:{day}:{sample}" if sample is not None else None, day, payload))
    return out


# -- course of a day -------------------------------------------------------------
#
# Points are ``[minute, value]`` with the minute in local wall-clock time since
# midnight of the day they belong to (negative: the evening before).

MAX_POINTS = 1500  # one per minute plus some slack
EVENT_TYPES = {"SLEEP", "NAP", "ACTIVITY", "STRESS", "RECOVERY"}


def _epoch(value: Any) -> int | None:
    """Epoch milliseconds, an ISO time in GMT or ``{"date": …}`` → seconds."""
    if isinstance(value, dict):  # ConnectTimestamp
        value = value.get("date")
    if isinstance(value, str):
        return _parse_gmt(value.removesuffix("Z").split(".")[0])
    ms = num(value, 0, 4_102_444_800_000)
    return None if ms is None else int(ms // 1000)


def _wall_minute(value: Any, day: date) -> int | None:
    """A point in time → local minute relative to ``day``. In autumn the repeated
    hour falls on the same minutes; its later readings win."""
    ts = _epoch(value)
    if ts is None or not 0 <= ts < 4_102_444_800:  # up to the year 2100
        return None
    local = datetime.fromtimestamp(ts)
    return (local.date() - day).days * 1440 + local.hour * 60 + local.minute


def _points(rows: Any, day: date, columns: tuple[int, int], limits: tuple[int, int], earliest: int = 0) -> list[list[int]]:
    """``columns``: indexes of time and value in a row; ``limits``: plausible values."""
    time_index, value_index = columns
    out: dict[int, int] = {}
    for row in as_list(rows)[: 4 * MAX_POINTS]:
        if not isinstance(row, list) or len(row) <= max(time_index, value_index):
            continue
        minute, value = _wall_minute(row[time_index], day), integer(row[value_index], *limits)
        if minute is not None and value is not None and earliest <= minute < 1440:
            out[minute] = value
    return [[m, out[m]] for m in sorted(out)][:MAX_POINTS]


def _columns(descriptors: Any, index_key: str, name_key: str) -> dict[str, int]:
    """Column layout of a value array: name (lower case) → index."""
    out = {}
    for d in as_list(descriptors)[:20]:
        name, index = text(dig(d, name_key), 40), integer(dig(d, index_key), 0, 20)
        if name and index is not None:
            out[name.lower()] = index
    return out


def normalize_heart_rate(d: Any, day: date) -> list[list[int]]:
    """``DailyHeartRateDTO`` → points in bpm."""
    d = as_dict(d)
    cols = _columns(d.get("heartRateValueDescriptors"), "index", "key")
    return _points(d.get("heartRateValues"), day, (cols.get("timestamp", 0), cols.get("heartrate", 1)), (25, 250))


def normalize_hrv_readings(d: Any, day: date) -> list[list[int]]:
    """Five-minute HRV readings of the night that ends on ``day``."""
    rows = [[r.get("readingTimeGMT"), r.get("hrvValue")] for r in as_list(as_dict(d).get("hrvReadings")) if isinstance(r, dict)]
    return _points(rows, day, (0, 1), (5, 300), earliest=-720)


def normalize_battery_report(d: Any) -> tuple[str, dict[str, Any]] | None:
    """``BodyBatteryDailyReportDTO`` → (day, {"bb": points, "events": …})."""
    d = as_dict(d)
    iso = day_str(d.get("date"))
    if not iso:
        return None
    day = date.fromisoformat(iso)
    cols = _columns(d.get("bodyBatteryValueDescriptorDTOList"), "bodyBatteryValueDescriptorIndex", "bodyBatteryValueDescriptorKey")
    rows = as_list(d.get("bodyBatteryValuesArray"))
    level = cols.get("bodybatterylevel")
    if level is None:  # undocumented layouts: [time, level] or [time, status, level, …]
        first = next((r for r in rows if isinstance(r, list) and len(r) > 1), [])
        level = 1 if len(first) > 1 and not isinstance(first[1], str) else 2
    events = []
    for e in as_list(d.get("bodyBatteryActivityEvent"))[:50]:
        kind = text(dig(e, "eventType"), 20)
        start = _wall_minute(dig(e, "eventStartTimeGmt"), day)
        length = num(dig(e, "durationInMilliseconds"), 0, 86_400_000)
        if kind not in EVENT_TYPES or start is None or length is None or not -1440 < start < 1440:
            continue
        events.append(
            prune(
                {
                    "type": kind.lower(),
                    "start": start,
                    "minutes": round(length / 60_000),
                    "impact": integer(dig(e, "bodyBatteryImpact"), -100, 100),
                }
            )
        )
    return iso, prune({"bb": _points(rows, day, (cols.get("timestamp", 0), level), (0, 100)) or None, "events": events or None})


def _fingerprint(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


def _jwt_lifetime(token: str) -> tuple[float | None, float | None]:
    """``exp`` and ``iat`` of a JWT. The signature is not ours to verify – the
    values only decide when to ask Garmin for a fresh token."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (IndexError, ValueError, TypeError, RecursionError):
        return None, None
    if not isinstance(claims, dict):
        return None, None
    return num(claims.get("exp"), 0, 4_102_444_800), num(claims.get("iat"), 0, 4_102_444_800)


def _read_capped(resp: httpx.Response, limit: int) -> bytes:
    """The decoded body, aborted as soon as it exceeds ``limit`` bytes.

    Decompression is done here in bounded steps, so a small gzip bomb cannot
    expand to hundreds of megabytes before the size check sees it.
    """
    if resp.is_stream_consumed:  # already read into memory (in-process test transports)
        if len(resp.content) > limit:
            raise _SoftError("response too large")
        return resp.content
    encoding = resp.headers.get("content-encoding", "identity").strip().lower()
    if encoding in ("gzip", "x-gzip", "deflate"):
        inflater = zlib.decompressobj(zlib.MAX_WBITS | 32)  # auto-detects gzip/zlib headers
    elif encoding in ("", "identity"):
        inflater = None
    else:
        raise _SoftError("unsupported encoding")
    out = bytearray()
    try:
        for raw in resp.iter_raw(64 * 1024):
            if inflater is None:
                out += raw
            else:
                pending = raw
                while pending:
                    out += inflater.decompress(pending, limit + 1 - len(out))
                    pending = inflater.unconsumed_tail
                    if len(out) > limit:
                        break
            if len(out) > limit:
                raise _SoftError("response too large")
            if inflater is not None and inflater.eof:  # complete; anything after it is junk – do not read on
                break
        if inflater is not None:
            out += inflater.flush()
    except zlib.error as exc:
        raise _SoftError("invalid compression") from exc
    if len(out) > limit:
        raise _SoftError("response too large")
    return bytes(out)


def _decode_json(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:  # deeply nested JSON raises RecursionError
        raise _SoftError("invalid json") from exc


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class GarminSession(Protocol):
    failed_calls: int  # calls that failed softly; their data is retried later
    denied: set[str]  # data sets Garmin refused for this key (shown to the user)

    def profile(self) -> dict[str, Any]: ...
    def days(self, start: str, end: str) -> tuple[dict[str, dict[str, Any]], bool]: ...
    def summary(self, day: str) -> dict[str, Any]: ...
    def battery(self, start: str, end: str) -> dict[str, dict[str, Any]] | None: ...
    def course(self, day: str, with_hrv: bool = True) -> tuple[dict[str, Any], bool]: ...
    def activities(self, start: str, end: str) -> list[tuple[str, int, dict[str, Any]]]: ...
    def weighins(self, start: str, end: str) -> list[tuple[str | None, str, dict[str, Any]]]: ...
    def close(self) -> None: ...


class _SoftError(Exception):
    """A single call failed; the sync continues and retries that span later."""


class _DeniedError(Exception):
    """Garmin refuses one data set for this key (400/403); reported, not retried."""


HEART_COURSE = "Pulsverlauf"
DAILY_LABELS = {"Tageswerte", "Schlaf", "HRV", "VO2max"}
SERVICE_LABELS = {
    "usersummary-service": "Tageswerte",
    "sleep-service": "Schlaf",
    "hrv-service": "HRV",
    "metrics-service": "VO2max",
    "activitylist-service": "Aktivitäten",
    "weight-service": "Gewicht",
    "wellness-service": HEART_COURSE,
    "biometric-service": "Herzfrequenz-Zonen",
}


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
        self._generation = connector.generation
        self._http = connector.http_client()
        self.failed_calls = 0
        self.denied: set[str] = set()

    def close(self) -> None:
        self._http.close()

    # -- transport -----------------------------------------------------------
    def _request(self, path: str, params: dict[str, Any] | None, token: str) -> tuple[int, bytes]:
        try:
            with self._http.stream(
                "GET", path, params=params, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}
            ) as resp:
                return resp.status_code, _read_capped(resp, MAX_RESPONSE_BYTES)
        except httpx.TimeoutException as exc:
            raise _SoftError("timeout") from exc
        except httpx.HTTPError as exc:
            raise IntegrationError("Garmin Connect ist momentan nicht erreichbar.") from exc

    def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        status, raw = self._request(path, params, self._connector.token(self._api_key, generation=self._generation))
        if status == 401:  # token revoked or expired early – re-issue once
            status, raw = self._request(path, params, self._connector.token(self._api_key, force=True, generation=self._generation))
            if status == 401:
                raise IntegrationError(GarminConnector.AUTH_MESSAGE, auth=True)
        if status == 429:
            raise IntegrationError("Garmin begrenzt gerade die Anfragen. Später erneut versuchen.", rate_limited=True)
        if status in (204, 404) or (status == 200 and not raw):
            return None
        if status in (400, 403):
            # Not a passing glitch: the data set is not available for this key.
            # Reported to the user instead of being retried on every run.
            raise _DeniedError(f"status {status}")
        if status != 200:
            raise _SoftError(f"status {status}")
        return _decode_json(raw)

    def _call(self, path: str, params: dict[str, Any] | None = None) -> Any:
        time.sleep(CALL_DELAY_S)
        service = path.split("/", 2)[1] if path.count("/") >= 2 else "?"
        try:
            return self._get(path, params)
        except _DeniedError as exc:
            log.info("Garmin call %s denied: %s", service, exc)
            self.denied.add("Body-Battery-Verlauf" if "bodyBattery" in path else SERVICE_LABELS.get(service, service))
            return None
        except _SoftError as exc:
            log.info("Garmin call %s failed: %s", service, exc)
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
        weights = normalize_weighins(self._call(f"/weight-service/weight/all/{end - timedelta(days=90)}/{end}"))
        if weights:
            latest = sorted(weights, key=lambda w: w[1])[-1][2]
            out["weight_kg"] = latest["weight_kg"]
            if "fat_percent" in latest:
                out["body_fat_percent"] = latest["fat_percent"]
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

    def summary(self, day: str) -> dict[str, Any]:
        """Daily totals of one day – a single call, for frequent refreshes."""
        day = _iso(day)
        reply = self._call("/usersummary-service/v2/dailysummaries", {"startDate": day, "endDate": day})
        for s in as_list(dig(reply, "data")):
            if day_str(dig(s, "calendarDate")) == day:
                return normalize_summary(s)
        return {}

    def battery(self, start: str, end: str) -> dict[str, dict[str, Any]] | None:
        """Body Battery courses of at most 31 days with one call; None if it failed."""
        path = "/wellness-service/wellness/bodyBattery/reports/daily"
        params = {"startDate": _iso(start), "endDate": _iso(end)}
        before = self.failed_calls
        time.sleep(CALL_DELAY_S)
        try:
            reply = self._get(path, {**params, "chunks": BATTERY_CHUNKS})
        except (_DeniedError, _SoftError):  # finer resolution refused: take Garmin's default
            reply = self._call(path, params)
        if self.failed_calls > before:
            return None
        return {r[0]: r[1] for r in map(normalize_battery_report, as_list(reply)) if r}

    def course(self, day: str, with_hrv: bool = True) -> tuple[dict[str, Any], bool]:
        """Heart rate (and nightly HRV) of one day, and whether that is all there is."""
        d = date.fromisoformat(day)
        before, refused = self.failed_calls, HEART_COURSE in self.denied
        self.denied.discard(HEART_COURSE)
        hr = normalize_heart_rate(self._call("/wellness-service/wellness/dailyHeartRate", {"date": d.isoformat()}), d)
        hrv = normalize_hrv_readings(self._call(f"/hrv-service/hrv/{d.isoformat()}"), d) if with_hrv else []
        ok = self.failed_calls == before and HEART_COURSE not in self.denied
        if refused:  # noted for an earlier day
            self.denied.add(HEART_COURSE)
        return prune({"hr": hr or None, "hrv": hrv or None}), ok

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
            # Stop only at an empty (or failed) page: should Garmin cap the page
            # size below ours, a short page would otherwise end the listing early.
            if not items:
                break
        return out

    def weighins(self, start: str, end: str) -> list[tuple[str | None, str, dict[str, Any]]]:
        out: list[tuple[str | None, str, dict[str, Any]]] = []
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
        self._exchange_lock = threading.Lock()
        self.generation = 0  # raised by every ``forget_token``
        # fingerprint of the key → (token, expiry, issued, expiry known) – memory only.
        # Two slots: a sync still running with a replaced key must not evict the new one.
        self._cached: dict[str, tuple[str, float, float, bool]] = {}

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

    def token(self, api_key: str, *, force: bool = False, generation: int | None = None) -> str:
        """A bearer token for ``api_key``, re-issued shortly before it expires.

        ``generation``: refuse if ``forget_token`` was called since – a sync still
        running after a disconnect must not contact Garmin again.
        """
        self.check_key_format(api_key)
        fingerprint = _fingerprint(api_key)
        with self._exchange_lock:  # one exchange at a time; ``_lock`` is never held while waiting for Garmin
            started = self.generation if generation is None else generation
            cached, now = self._cached.get(fingerprint), self._clock()
            self._require_generation(started)
            # Short-lived tokens (a key that expires soon, odd clocks) are not
            # re-issued on every request, only every few minutes; a token that
            # really ran out answers 401, which forces a new one.
            if not force and cached is not None and (cached[1] - now > TOKEN_REFRESH_MARGIN_S or now - cached[2] < MIN_REISSUE_INTERVAL_S):
                return cached[0]
            token, expiry, known = self._exchange(api_key)
            with self._lock:
                self._require_generation(started)  # disconnected in the meantime: do not keep the token
                self._cached.pop(fingerprint, None)
                self._cached[fingerprint] = (token, expiry, now, known)
                while len(self._cached) > 2:
                    del self._cached[next(iter(self._cached))]
            return token

    def _require_generation(self, generation: int) -> None:
        if generation != self.generation:
            raise IntegrationError("Die Verbindung zu Garmin wurde getrennt.")

    def forget_token(self) -> None:
        with self._lock:
            self.generation += 1
            self._cached.clear()

    def key_expires_at(self, api_key: str | None) -> int | None:
        """When ``api_key`` itself runs out, if Garmin's last token revealed it.

        Tokens live 24 h unless the key expires sooner – a shorter token
        lifetime therefore marks the key's expiry (at most a day ahead).
        """
        if not api_key:
            return None
        with self._lock:
            cached = self._cached.get(_fingerprint(api_key))
        if cached is None or not cached[3] or cached[1] - cached[2] > TOKEN_MAX_LIFETIME_S - TOKEN_REFRESH_MARGIN_S:
            return None
        return int(cached[1])

    def _exchange(self, api_key: str) -> tuple[str, float, bool]:
        try:
            with (
                self.http_client() as http,
                http.stream("POST", TOKEN_PATH, headers={"Authorization": f"ApiKey {api_key}", "Accept": "*/*"}) as resp,
            ):
                status = resp.status_code
                body = _read_capped(resp, MAX_TOKEN_LEN) if status == 200 else b""
        except httpx.HTTPError as exc:
            raise IntegrationError("Garmin Connect ist momentan nicht erreichbar.") from exc
        except _SoftError as exc:
            raise IntegrationError("Garmin lieferte ein unerwartetes Token.") from exc
        if status in (400, 401, 403):
            raise IntegrationError(self.AUTH_MESSAGE, auth=True)
        if status == 429:
            raise IntegrationError("Garmin begrenzt gerade die Anfragen. Später erneut versuchen.", rate_limited=True)
        if status != 200:
            raise IntegrationError("Garmin Connect ist momentan nicht erreichbar.")
        token = body.decode("ascii", "replace").strip()
        if not JWT_RE.fullmatch(token):
            raise IntegrationError("Garmin lieferte ein unerwartetes Token.")
        now = self._clock()
        exp, iat = _jwt_lifetime(token)
        if exp is not None and iat is not None and exp > iat:
            # Lifetime from Garmin's own clock, anchored to ours: a wrong host
            # clock can neither expire the token at once nor fake a key expiry.
            return token, now + min(exp - iat, TOKEN_MAX_LIFETIME_S), True
        if exp is not None and exp > now + 60:
            return token, min(exp, now + TOKEN_MAX_LIFETIME_S), True  # never beyond what Garmin documents
        return token, now + 2 * TOKEN_REFRESH_MARGIN_S, False  # unknown lifetime → use it for two hours

    def validate(self, api_key: str) -> None:
        """Exchange the key once – proves that Garmin accepts it."""
        self.token(api_key, force=True)

    def session(self, api_key: str) -> GarminSession:
        return _LiveSession(self, api_key)
