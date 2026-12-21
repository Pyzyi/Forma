"""Upstream payloads are untrusted: normalisers must never raise and must clamp/drop."""

from __future__ import annotations

from typing import Any

import pytest

from app.integrations import garmin, hevy
from app.integrations.base import IntegrationError, as_dict, as_list, day_str, dig, integer, num, prune, text
from app.integrations.openrouter import Privacy, validate_model

HOSTILE: list[Any] = [
    None,
    0,
    -1,
    True,
    "string",
    "",
    [],
    [1, "x", None],
    {},
    {"a": {"b": []}},
    float("nan"),
    float("inf"),
    10**400,
    -(10**400),
    "1e400",
    "NaN",
    {"x": float("nan")},
    b"bytes",
    ("tuple",),
    object(),
]


def _deep_hostile(value: Any) -> dict[str, Any]:
    """A dict where every key any normaliser might read holds ``value``."""

    class Everything(dict):  # type: ignore[type-arg]
        def get(self, key: Any, default: Any = None) -> Any:
            return value

        def __getitem__(self, key: Any) -> Any:
            return value

        def __contains__(self, key: object) -> bool:
            return True

    return Everything()


# -- base helpers -----------------------------------------------------------


@pytest.mark.parametrize("value", HOSTILE)
def test_num_never_raises(value: Any) -> None:
    result = num(value)
    assert result is None or (isinstance(result, float) and -1e9 <= result <= 1e9)


def test_num_bounds_and_types() -> None:
    assert num(5, 0, 10) == 5.0
    assert num("7.5", 0, 10) == 7.5
    assert num(11, 0, 10) is None
    assert num(True) is None
    assert num(float("nan")) is None
    assert num(10**400) is None  # regression: used to raise OverflowError
    assert integer(2.6, 0, 10) == 3
    assert integer("abc") is None


def test_text_strips_control_chars_and_truncates() -> None:
    assert text("a\x00b\u202ec\n", 10) == "abc"
    assert text("x" * 500, 5) == "xxxxx"
    assert text("   ") is None
    assert text(123) is None


def test_dig_and_shapes() -> None:
    assert dig({"a": [{"b": 1}]}, "a", 0, "b") == 1
    assert dig({"a": [1]}, "a", 5) is None
    assert dig({"a": "str"}, "a", "b") is None
    assert dig(None, "a") is None
    assert as_dict([1]) == {} and as_dict({"a": 1}) == {"a": 1}
    assert as_list({"a": 1}) == [] and as_list([1]) == [1]
    assert day_str("2024-02-29") == "2024-02-29"
    assert day_str("2023-02-29") is None
    assert day_str("2024-01-01T10:00:00Z") == "2024-01-01"
    assert day_str("../../etc") is None
    assert prune({"a": None, "b": {"c": None}, "d": 0}) == {"d": 0}


# -- garmin -------------------------------------------------------------------

GARMIN_NORMALIZERS = [
    garmin.normalize_summary,
    garmin.normalize_sleep,
    garmin.normalize_hrv,
    garmin.normalize_vo2max,
    garmin.normalize_hr_zones,
    garmin.normalize_weighins,
    garmin.normalize_activity,
]


@pytest.mark.parametrize("fn", GARMIN_NORMALIZERS, ids=lambda f: f.__name__)
@pytest.mark.parametrize("value", HOSTILE, ids=repr)
def test_garmin_normalizers_never_raise(fn: Any, value: Any) -> None:
    fn(value)
    fn(_deep_hostile(value))
    fn([value])


@pytest.mark.parametrize("value", HOSTILE, ids=repr)
def test_garmin_nested_wrong_types(value: Any) -> None:
    garmin.normalize_summary({"movement": value, "heartRate": value, "bodyBattery": {"maxValue": value}})
    garmin.normalize_summary({"movement": {"steps": value, "floorsAscended": value}, "pulseOx": value})
    garmin.normalize_sleep({"dailySleepDTO": value})
    garmin.normalize_sleep({"sleepScores": value, "sleepStartTimestampLocal": value})
    garmin.normalize_hrv({"hrvSummary": value})
    garmin.normalize_hrv({"baseline": value, "status": value})
    garmin.normalize_vo2max({"generic": value})
    garmin.normalize_vo2max({"generic": {"calendarDate": value, "vo2MaxPreciseValue": value}})
    garmin.normalize_hr_zones([{"sport": value, "maxHeartRateUsed": value}])
    garmin.normalize_weighins({"dateWeightList": value})
    garmin.normalize_weighins([value, {"calendarDate": value, "weight": value, "timestampGMT": value}])
    garmin.normalize_activity({"activityId": value, "startTimeGMT": value, "duration": value, "activityType": value})


def test_garmin_summary_v2() -> None:
    out = garmin.normalize_summary(
        {
            "calendarDate": "2026-08-24",
            "movement": {"steps": {"value": 10**9, "goal": 8000, "distanceInMeters": 6123.4}, "floorsAscended": {"value": 12}},
            "calories": {"burnedTotal": 2500, "burnedActive": 600},
            "heartRate": {"restingValue": 55, "minValue": 48, "maxValue": 171},
            "stress": {"avgLevel": -5},
            "bodyBattery": {"maxValue": 88, "minValue": 21, "latestValue": 64, "chargedValue": 60, "drainedValue": 70},
            "intensityMinutes": {"moderate": 20, "vigorous": 10},
            "pulseOx": {"avgValue": "97"},
            "respiration": {"avgValue": 15},
        }
    )
    assert out == {
        "step_goal": 8000,
        "distance_m": 6123,
        "calories_total": 2500,
        "calories_active": 600,
        "floors": 12,
        "resting_hr": 55,
        "min_hr": 48,
        "max_hr": 171,
        "body_battery_high": 88,
        "body_battery_low": 21,
        "body_battery_latest": 64,
        "body_battery_charged": 60,
        "body_battery_drained": 70,
        "intensity_min_moderate": 20,
        "intensity_min_vigorous": 10,
        "spo2_avg": 97,
        "respiration_avg": 15.0,
    }


def test_garmin_hr_zones_prefer_default_sport() -> None:
    zones = [
        {"sport": "RUNNING", "maxHeartRateUsed": 200, "lactateThresholdHeartRateUsed": 175},
        {"sport": "DEFAULT", "maxHeartRateUsed": 191, "lactateThresholdHeartRateUsed": 999},
    ]
    assert garmin.normalize_hr_zones(zones) == {"max_hr": 191}
    assert garmin.normalize_hr_zones([zones[0]]) == {"max_hr": 200, "lactate_threshold_hr": 175}
    assert garmin.normalize_hr_zones(None) == {}


def test_garmin_vo2max() -> None:
    assert garmin.normalize_vo2max({"generic": {"calendarDate": "2026-08-24", "vo2MaxPreciseValue": 51.26}}) == ("2026-08-24", 51.3)
    assert garmin.normalize_vo2max({"generic": {"calendarDate": "2026-08-24", "vo2MaxValue": 49}}) == ("2026-08-24", 49.0)
    assert garmin.normalize_vo2max({"generic": {"calendarDate": "bad", "vo2MaxValue": 49}}) is None
    # Cyclists without a running estimate still get theirs; rowing is not comparable.
    assert garmin.normalize_vo2max({"generic": None, "cycling": {"calendarDate": "2026-08-24", "vo2MaxValue": 49}}) == ("2026-08-24", 49.0)
    assert garmin.normalize_vo2max({"rowing": {"calendarDate": "2026-08-24", "vo2MaxValue": 49}}) is None


@pytest.mark.parametrize(
    ("raw", "expected"), [(80000, 80.0), (80, 80.0), (80.55, 80.55), (5, None), (0, None), (450_000, None), ("x", None)]
)
def test_garmin_weight_units(raw: Any, expected: float | None) -> None:
    assert garmin._kg(raw) == expected


def test_garmin_sleep_and_hrv() -> None:
    dto = {
        "calendarDate": "2023-11-15",
        "sleepTimeSeconds": 27000,
        "deepSleepSeconds": 10**7,
        "sleepScores": {"overall": {"value": 81, "qualifierKey": "GOOD"}},
        "sleepStartTimestampLocal": 1_700_000_000_000,
        "sleepEndTimestampLocal": "2023-11-15T06:41:00.0",
    }
    expected = {"total_s": 27000, "score": 81, "start": "2023-11-14T22:13", "end": "2023-11-15T06:41"}
    assert garmin.normalize_sleep(dto) == expected
    assert garmin.normalize_sleep({"dailySleepDTO": dto}) == expected  # legacy wrapper
    assert garmin.normalize_sleep({"sleepStartTimestampLocal": "not a date"}) == {}
    summary = {"calendarDate": "2023-11-15", "lastNightAvg": 58, "status": "BALANCED", "baseline": {"balancedLow": 1}}
    assert garmin.normalize_hrv(summary) == {"last_night": 58, "status": "balanced"}
    assert garmin.normalize_hrv({"hrvSummary": summary}) == {"last_night": 58, "status": "balanced"}


def test_garmin_activity() -> None:
    assert garmin.normalize_activity({"activityId": "x", "startTimeGMT": "2024-01-01 10:00:00"}) is None
    assert garmin.normalize_activity({"activityId": 1, "startTimeGMT": "not a date"}) is None
    result = garmin.normalize_activity(
        {
            "activityId": 42,
            "startTimeGMT": "2024-01-01 10:00:00",
            "startTimeLocal": "2024-01-01 11:00:00",
            "activityType": {"typeKey": "running"},
            "activityName": "Run in Some City",
            "duration": 1800.7,
            "averageHR": 999,
            "distance": float("nan"),
            "startLatitude": 48.1,
            "ownerFullName": "Somebody",
            "comments": [{"body": "nice"}],
        }
    )
    assert result is not None
    aid, start, payload = result
    assert aid == "garmin:42"
    assert start == 1704103200
    assert payload["end_ts"] == start + 1800
    assert payload["start_local"] == "2024-01-01T11:00:00"
    assert "avg_hr" not in payload and "distance_m" not in payload
    # Data minimisation: location, people and comments are never kept.
    assert not {"startLatitude", "ownerFullName", "comments"} & set(payload)


def test_garmin_weighins() -> None:
    items = [
        {"calendarDate": "2024-01-02", "weight": 80.5, "bodyFat": 18.2, "timestampGMT": 1704182400000, "metabolicAge": 30},
        {"calendarDate": "2024-99-99", "weight": 80500},
        {"calendarDate": "2024-01-03", "weight": None},
        "garbage",
    ]
    expected = [("garmin:2024-01-02:1704182400000", "2024-01-02", {"weight_kg": 80.5, "fat_percent": 18.2})]
    assert garmin.normalize_weighins(items) == expected
    assert garmin.normalize_weighins({"dateWeightList": items}) == expected


def test_garmin_jwt_expiry() -> None:
    import base64
    import json

    def jwt(claims: Any) -> str:
        part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return f"eyJhbGciOiJub25lIn0.{part}.sig"

    assert garmin._jwt_lifetime(jwt({"exp": 1_800_000_000})) == (1_800_000_000, None)
    assert garmin._jwt_lifetime(jwt({"exp": 1_800_000_000, "iat": 1_799_913_600})) == (1_800_000_000, 1_799_913_600)
    assert garmin._jwt_lifetime(jwt({"exp": "soon"})) == (None, None)
    assert garmin._jwt_lifetime(jwt(["x"])) == (None, None)
    assert garmin._jwt_lifetime("no-dots") == (None, None)
    assert garmin._jwt_lifetime("a.!!!.c") == (None, None)
    deep = "[" * 100_000 + "]" * 100_000  # RecursionError in json – must not escape
    part = base64.urlsafe_b64encode(deep.encode()).decode().rstrip("=")
    assert garmin._jwt_lifetime(f"a.{part}.c") == (None, None)


# -- hevy ---------------------------------------------------------------------


@pytest.mark.parametrize("value", HOSTILE, ids=repr)
def test_hevy_normalizers_never_raise(value: Any) -> None:
    for fn in (hevy.normalize_workout, hevy.normalize_template, hevy.normalize_body):
        fn(
            {"id": "abc", "start_time": "2024-01-01T10:00:00Z", "date": "2024-01-01"}
            | {k: value for k in ("exercises", "secondary_muscle_groups", "weight_kg")}
        )
        fn(_deep_hostile(value))
    hevy.normalize_workout({"id": "w", "start_time": "2024-01-01T10:00:00Z", "exercises": [value, {"sets": value}, {"sets": [value]}]})


def test_hevy_workout() -> None:
    result = hevy.normalize_workout(
        {
            "id": "abc-123",
            "title": "Push",
            "start_time": "2024-01-01T10:00:00Z",
            "end_time": "2024-01-01T09:00:00Z",  # before start -> dropped
            "description": "private notes",
            "exercises": [
                {
                    "title": "Bench",
                    "exercise_template_id": "T1",
                    "notes": "private",
                    "sets": [
                        {"type": "warmup", "weight_kg": 60, "reps": 10},
                        {"type": "weird", "weight_kg": 5000, "reps": -3, "rpe": 8.5},
                    ],
                }
            ],
        }
    )
    assert result is not None
    wid, start, payload = result
    assert wid == "hevy:abc-123"
    assert start == 1704103200
    assert "end_ts" not in payload
    assert "description" not in payload
    ex = payload["exercises"][0]
    assert "notes" not in ex
    assert ex["sets"] == [{"type": "warmup", "weight_kg": 60.0, "reps": 10}, {"type": "normal", "rpe": 8.5}]


def test_hevy_naive_timestamp_is_utc() -> None:
    assert hevy._ts("2024-01-01T10:00:00") == hevy._ts("2024-01-01T10:00:00Z") == 1704103200
    assert isinstance(hevy._ts("0001-01-01T00:00:00"), int)  # extreme but valid: must not raise
    assert hevy._ts("garbage") is None


def test_hevy_workout_requires_id_and_start() -> None:
    assert hevy.normalize_workout({"id": "", "start_time": "2024-01-01T10:00:00Z"}) is None
    assert hevy.normalize_workout({"id": "x", "start_time": "yesterday"}) is None


def test_hevy_template() -> None:
    assert hevy.normalize_template({"id": None}) is None
    t = hevy.normalize_template({"id": "T1", "title": "Bench", "primary_muscle_group": "chest", "secondary_muscle_groups": "triceps"})
    assert t == {"id": "T1", "title": "Bench", "primary": "chest"}  # a string is not a list of muscles
    t = hevy.normalize_template({"id": "T2", "secondary_muscle_groups": ["a", 1, None] + [f"m{i}" for i in range(20)]})
    assert t is not None and len(t["secondary"]) == 8


def test_hevy_body() -> None:
    assert hevy.normalize_body({"date": "2024-01-01", "weight_kg": 81.2, "waist": 84}) == (
        "hevy:2024-01-01",
        "2024-01-01",
        {"weight_kg": 81.2, "waist_cm": 84.0},
    )
    assert hevy.normalize_body({"date": "2024-01-01", "weight_kg": 9999}) is None
    assert hevy.normalize_body({"date": "<script>", "weight_kg": 80}) is None


# -- openrouter -------------------------------------------------------------------


def test_privacy_block() -> None:
    assert Privacy().provider_block() == {"data_collection": "deny", "allow_fallbacks": False, "zdr": True, "only": ["mistral"]}
    assert Privacy(zdr=False, only_mistral=False).provider_block() == {"data_collection": "deny", "allow_fallbacks": False}


@pytest.mark.parametrize("model", ["mistralai/mistral-medium-3.1", "mistralai/codestral-2508"])
def test_validate_model_ok(model: str) -> None:
    assert validate_model(model) == model


@pytest.mark.parametrize(
    "model",
    [
        "",
        "openai/gpt-4o",
        "mistralai/",
        "mistralai/mistral-7b-instruct:free",
        "mistralai/../../etc",
        "mistralai/Mistral-Large",
        "mistralai/x\n",
        "mistralai/" + "a" * 81,
        " mistralai/mistral-small",
    ],
)
def test_validate_model_rejects(model: str) -> None:
    with pytest.raises(IntegrationError):
        validate_model(model)
