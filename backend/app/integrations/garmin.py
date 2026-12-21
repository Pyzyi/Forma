"""Garmin Connect integration.

Garmin does not issue personal API keys (its official Health API is only
available to approved companies). This module therefore uses the maintained
open-source ``garminconnect`` library:

* The Garmin password is used exactly once to obtain OAuth tokens and is never
  stored. The library itself also drops it from memory after login.
* Only the OAuth token bundle is persisted – encrypted (see ``Store.set_secret``).
* Pending MFA logins are held in memory only, with a short expiry.
"""

from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol

from .base import IntegrationError, as_dict, as_list, day_str, dig, integer, num, prune, text

log = logging.getLogger(__name__)

_CALL_DELAY_S = 0.25  # be polite to Garmin; avoids 429 during backfill
MFA_TTL_S = 300


# ---------------------------------------------------------------------------
# Normalisers (pure functions – unit tested)
# ---------------------------------------------------------------------------


def _kg(value: Any) -> float | None:
    """Garmin reports weight in grams in most endpoints."""
    v = num(value, 0, 500_000)
    if v is None or v == 0:
        return None
    kg = v / 1000 if v > 500 else v
    return round(kg, 2) if 20 <= kg <= 400 else None


def normalize_profile(info: dict[str, Any] | None) -> dict[str, Any]:
    birth = text(dig(info, "userInfo", "birthDate"), 10)
    if birth:
        try:
            date.fromisoformat(birth)
        except ValueError:
            birth = None
    gender = text(dig(info, "userInfo", "genderType"), 10)
    sex = {"MALE": "male", "FEMALE": "female"}.get((gender or "").upper())
    height = num(dig(info, "biometricProfile", "height"), 80, 260)
    return prune(
        {
            "birth_date": birth,
            "sex": sex,
            "height_cm": round(height, 1) if height else None,
            "weight_kg": _kg(dig(info, "biometricProfile", "weight")),
            "vo2max": num(dig(info, "biometricProfile", "vo2Max"), 10, 100),
            "lactate_threshold_hr": integer(dig(info, "biometricProfile", "lactateThresholdHeartRate"), 60, 230),
        }
    )


def normalize_summary(s: dict[str, Any] | None) -> dict[str, Any]:
    s = as_dict(s)
    return prune(
        {
            "steps": integer(s.get("totalSteps"), 0, 300_000),
            "step_goal": integer(s.get("dailyStepGoal"), 0, 300_000),
            "distance_m": integer(s.get("totalDistanceMeters"), 0, 1_000_000),
            "calories_total": integer(s.get("totalKilocalories"), 0, 20_000),
            "calories_active": integer(s.get("activeKilocalories"), 0, 20_000),
            "floors": integer(s.get("floorsAscended"), 0, 2_000),
            "resting_hr": integer(s.get("restingHeartRate"), 25, 150),
            "min_hr": integer(s.get("minHeartRate"), 20, 200),
            "max_hr": integer(s.get("maxHeartRate"), 40, 240),
            "stress_avg": integer(s.get("averageStressLevel"), 0, 100),
            "body_battery_high": integer(s.get("bodyBatteryHighestValue"), 0, 100),
            "body_battery_low": integer(s.get("bodyBatteryLowestValue"), 0, 100),
            "body_battery_latest": integer(s.get("bodyBatteryMostRecentValue"), 0, 100),
            "body_battery_charged": integer(s.get("bodyBatteryChargedValue"), 0, 100),
            "body_battery_drained": integer(s.get("bodyBatteryDrainedValue"), 0, 100),
            "intensity_min_moderate": integer(s.get("moderateIntensityMinutes"), 0, 1440),
            "intensity_min_vigorous": integer(s.get("vigorousIntensityMinutes"), 0, 1440),
            "spo2_avg": integer(s.get("averageSpo2"), 50, 100),
            "respiration_avg": num(s.get("avgWakingRespirationValue"), 4, 60),
        }
    )


def _local_iso(ms: Any) -> str | None:
    v = num(ms, 0, 4_102_444_800_000)
    if v is None:
        return None
    # Garmin's *Local timestamps encode wall-clock time as if it were UTC.
    return datetime.fromtimestamp(v / 1000, tz=UTC).strftime("%Y-%m-%dT%H:%M")


def normalize_sleep(d: dict[str, Any] | None) -> dict[str, Any]:
    dto = as_dict(dig(d, "dailySleepDTO"))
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


def normalize_hrv(d: dict[str, Any] | None) -> dict[str, Any]:
    s = as_dict(dig(d, "hrvSummary"))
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


def normalize_readiness(d: Any) -> dict[str, Any]:
    entry = d[0] if isinstance(d, list) and d else d if isinstance(d, dict) else {}
    level = text(dig(entry, "level"), 20)
    return prune(
        {
            "score": integer(dig(entry, "score"), 0, 100),
            "level": level.lower() if level else None,
        }
    )


def normalize_training_status(d: dict[str, Any] | None) -> dict[str, Any]:
    devices = dig(d, "mostRecentTrainingStatus", "latestTrainingStatusData")
    entry: dict[str, Any] = {}
    if isinstance(devices, dict) and devices:
        values = [v for v in devices.values() if isinstance(v, dict)]
        primary = [v for v in values if v.get("primaryTrainingDevice")]
        entry = (primary or values or [{}])[0]
    load = as_dict(entry.get("acuteTrainingLoadDTO"))
    phrase = text(entry.get("trainingStatusFeedbackPhrase"), 60)
    return prune(
        {
            "status": phrase.lower() if phrase else None,
            "acute_load": integer(load.get("dailyTrainingLoadAcute"), 0, 10_000),
            "chronic_load": integer(load.get("dailyTrainingLoadChronic"), 0, 10_000),
            "acwr": num(load.get("dailyAcuteChronicWorkloadRatio"), 0, 10),
            "vo2max": num(dig(d, "mostRecentVO2Max", "generic", "vo2MaxPreciseValue"), 10, 100),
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


STRENGTH_TYPES = {"strength_training", "indoor_strength", "hiit", "fitness_equipment"}


def normalize_activity(a: dict[str, Any]) -> tuple[str, int, dict[str, Any]] | None:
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


def normalize_weighins(d: dict[str, Any] | None) -> list[tuple[str, str, dict[str, Any]]]:
    out = []
    for item in as_list(dig(d, "dateWeightList")):
        if not isinstance(item, dict):
            continue
        day = day_str(item.get("calendarDate"))
        weight = _kg(item.get("weight"))
        if not day or weight is None:
            continue
        sample = integer(item.get("samplePk") or item.get("date"), 0, 10**15) or 0
        muscle = _kg(item.get("muscleMass"))
        out.append(
            (
                f"garmin:{day}:{sample}",
                day,
                prune(
                    {
                        "weight_kg": weight,
                        "fat_percent": num(item.get("bodyFat"), 2, 70),
                        "muscle_mass_kg": muscle,
                        "bmi": num(item.get("bmi"), 10, 80),
                    }
                ),
            )
        )
    return out


# ---------------------------------------------------------------------------
# Client
# ---------------------------------------------------------------------------


class GarminSession(Protocol):
    # Calls that failed and were skipped (a day fetched meanwhile may be incomplete).
    failed_calls: int

    def export_tokens(self) -> str: ...
    def profile(self) -> dict[str, Any]: ...
    def day(self, day: str, extended: bool) -> dict[str, Any]: ...
    def activities(self, start: str, end: str) -> list[tuple[str, int, dict[str, Any]]]: ...
    def weighins(self, start: str, end: str) -> list[tuple[str, str, dict[str, Any]]]: ...


@dataclass
class LoginResult:
    tokens: str | None = None
    mfa_ticket: str | None = None


def _translate(exc: Exception) -> IntegrationError:
    from garminconnect import (
        GarminConnectAuthenticationError,
        GarminConnectTooManyRequestsError,
    )

    if isinstance(exc, GarminConnectAuthenticationError):
        return IntegrationError("Garmin-Anmeldung fehlgeschlagen. Bitte Zugangsdaten prüfen.", auth=True)
    if isinstance(exc, GarminConnectTooManyRequestsError):
        return IntegrationError("Garmin begrenzt gerade die Anfragen. Später erneut versuchen.", rate_limited=True)
    return IntegrationError("Garmin Connect ist momentan nicht erreichbar.")


class _LiveSession:
    def __init__(self, tokens: str) -> None:
        from garminconnect import Garmin

        self._api = Garmin()
        self.failed_calls = 0
        try:
            self._api.login(tokenstore=tokens)
        except Exception as exc:  # library raises several unrelated types
            raise _translate(exc) from exc

    def _call(self, fn: Any, *args: Any) -> Any:
        time.sleep(_CALL_DELAY_S)
        try:
            return fn(*args)
        except Exception as exc:
            err = _translate(exc)
            if err.auth or err.rate_limited:
                raise err from exc
            log.info("Garmin call %s failed: %s", getattr(fn, "__name__", "?"), type(exc).__name__)
            self.failed_calls += 1
            return None

    def export_tokens(self) -> str:
        return str(self._api.client.dumps())

    def profile(self) -> dict[str, Any]:
        return normalize_profile(self._call(self._api.get_personal_information))

    def day(self, day: str, extended: bool) -> dict[str, Any]:
        payload: dict[str, Any] = normalize_summary(self._call(self._api.get_user_summary, day))
        sleep = normalize_sleep(self._call(self._api.get_sleep_data, day))
        hrv = normalize_hrv(self._call(self._api.get_hrv_data, day))
        if sleep:
            payload["sleep"] = sleep
        if hrv:
            payload["hrv"] = hrv
        if extended:
            readiness = normalize_readiness(self._call(self._api.get_training_readiness, day))
            status = normalize_training_status(self._call(self._api.get_training_status, day))
            if readiness:
                payload["readiness"] = readiness
            if status:
                payload["training_status"] = status
        return payload

    def activities(self, start: str, end: str) -> list[tuple[str, int, dict[str, Any]]]:
        raw = self._call(self._api.get_activities_by_date, start, end) or []
        return [n for a in raw if isinstance(a, dict) and (n := normalize_activity(a))]

    def weighins(self, start: str, end: str) -> list[tuple[str, str, dict[str, Any]]]:
        return normalize_weighins(self._call(self._api.get_body_composition, start, end))


class GarminConnector:
    """Entry point used by the API layer and the sync engine."""

    def __init__(self) -> None:
        self._pending: dict[str, tuple[float, Any]] = {}
        self._lock = threading.Lock()

    def _gc(self) -> None:
        cutoff = time.monotonic() - MFA_TTL_S
        for key in [k for k, (t, _) in self._pending.items() if t < cutoff]:
            del self._pending[key]

    def login(self, email: str, password: str) -> LoginResult:
        from garminconnect import Garmin

        api = Garmin(email=email, password=password, return_on_mfa=True)
        try:
            status, state = api.login()
        except Exception as exc:
            raise _translate(exc) from exc
        if status == "needs_mfa":
            ticket = secrets.token_urlsafe(24)
            with self._lock:
                self._gc()
                self._pending[ticket] = (time.monotonic(), state)
            return LoginResult(mfa_ticket=ticket)
        return LoginResult(tokens=str(api.client.dumps()))

    def complete_mfa(self, ticket: str, code: str) -> LoginResult:
        from garminconnect import Garmin

        with self._lock:
            self._gc()
            entry = self._pending.get(ticket)
        if entry is None:
            raise IntegrationError("Die MFA-Anfrage ist abgelaufen. Bitte erneut anmelden.", auth=True)
        api = Garmin()
        try:
            api.resume_login(entry[1], code)
        except Exception as exc:
            raise _translate(exc) from exc
        with self._lock:
            self._pending.pop(ticket, None)
        return LoginResult(tokens=str(api.client.dumps()))

    def session(self, tokens: str) -> GarminSession:
        return _LiveSession(tokens)
