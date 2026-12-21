from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.db.store import Store
from app.services.analytics import MIN_BASELINE, Analytics, e1rm, recovery_score, workout_metrics, zone

TODAY = date.today()


def _ts(d: date, hour: int = 12) -> int:
    """Timestamp at ``hour`` local time – the app assigns activities to local days."""
    return int(datetime(d.year, d.month, d.day, hour).timestamp())


def _history(n: int, hrv: int = 60, rhr: int = 50) -> list[dict[str, Any]]:
    return [{"hrv": {"last_night": hrv + (i % 3) - 1}, "resting_hr": rhr + (i % 2)} for i in range(n)]


# -- recovery ------------------------------------------------------------------


def test_recovery_no_data() -> None:
    assert recovery_score({}, [], 8) is None
    assert recovery_score({"hrv": None, "sleep": None}, _history(30), 8) is None


def test_recovery_short_history_uses_sleep_only() -> None:
    day = {"hrv": {"last_night": 60}, "resting_hr": 50, "sleep": {"score": 80}}
    result = recovery_score(day, _history(MIN_BASELINE - 1), 8)
    assert result is not None
    assert result["components"] == {"sleep": 80}
    assert result["score"] == 80


def test_recovery_short_history_without_sleep_is_none() -> None:
    assert recovery_score({"hrv": {"last_night": 60}, "resting_hr": 50}, _history(3), 8) is None


def test_recovery_full_components_and_bounds() -> None:
    hist = _history(30)
    good = recovery_score({"hrv": {"last_night": 200}, "resting_hr": 20, "sleep": {"score": 100}}, hist, 8)
    bad = recovery_score({"hrv": {"last_night": 5}, "resting_hr": 120, "sleep": {"score": 0}}, hist, 8)
    assert good is not None and bad is not None
    assert good["score"] == 100 and good["zone"] == "high"
    assert bad["score"] == 0 and bad["zone"] == "low"
    assert set(good["components"]) == {"hrv", "rhr", "sleep"}


def test_recovery_constant_history_no_division_by_zero() -> None:
    hist = [{"hrv": {"last_night": 60}, "resting_hr": 50} for _ in range(10)]
    result = recovery_score({"hrv": {"last_night": 60}, "resting_hr": 50}, hist, 8)
    assert result is not None and result["score"] == 60
    zero = [{"hrv": {"last_night": 0}, "resting_hr": 0} for _ in range(10)]
    assert recovery_score({"hrv": {"last_night": 0}, "resting_hr": 0}, zero, 8) is not None


def test_recovery_sleep_duration_fallback() -> None:
    result = recovery_score({"sleep": {"total_s": 8 * 3600}}, [], 8)
    assert result is not None and result["score"] == 85
    result = recovery_score({"sleep": {"total_s": 20 * 3600}}, [], 8)
    assert result is not None and result["score"] == 100


@pytest.mark.parametrize(("score", "expected"), [(0, "low"), (33.9, "low"), (34, "medium"), (66.9, "medium"), (67, "high"), (100, "high")])
def test_zone(score: float, expected: str) -> None:
    assert zone(score) == expected


# -- strength math ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("weight", "reps", "expected"),
    [
        (100, 1, 100),
        (100, 10, 133.3),
        (100, 12, 140.0),
        (100, 13, None),
        (100, 0, None),
        (100, -1, None),
        (0, 5, None),
        (None, 5, None),
        (100, None, None),
    ],
)
def test_e1rm_bounds(weight: float | None, reps: int | None, expected: float | None) -> None:
    assert e1rm(weight, reps) == expected


def test_workout_metrics_ignores_warmups_and_missing_values() -> None:
    payload = {
        "exercises": [
            {
                "title": "Bench",
                "sets": [{"type": "warmup", "weight_kg": 50, "reps": 10}, {"weight_kg": 100, "reps": 5}, {"type": "failure", "reps": 10}],
            },
            {"title": "Plank", "sets": [{"type": "normal", "duration_s": 60}]},
        ]
    }
    m = workout_metrics(payload)
    assert m == {"tonnage_kg": 500, "work_sets": 3, "exercise_count": 2, "best_e1rm": {"Bench": 116.7}}
    assert workout_metrics({}) == {"tonnage_kg": 0, "work_sets": 0, "exercise_count": 0, "best_e1rm": {}}


# -- load ------------------------------------------------------------------------------


def test_load_summary_states(store: Store) -> None:
    a = Analytics(store)
    assert a.load_summary(TODAY) == {"acute": 0, "chronic": 0, "ratio": None, "state": "unknown", "today": 0}

    # Constant daily load -> acute == chronic weekly average -> ratio 1.0.
    for i in range(28):
        d = TODAY - timedelta(days=i)
        store.upsert_activity(f"garmin:{i}", "garmin", _ts(d), {"type": "running", "training_load": 10})
    s = a.load_summary(TODAY)
    assert s["ratio"] == 1.0 and s["state"] == "optimal" and s["today"] == 10 and s["acute"] == 70


def test_load_summary_spike_and_detraining(store: Store) -> None:
    a = Analytics(store)
    for i in range(28):  # four weeks of watch data without training
        store.upsert_daily((TODAY - timedelta(days=i)).isoformat(), {"steps": 5000})
    store.upsert_activity("garmin:spike", "garmin", _ts(TODAY), {"type": "running", "training_load": 500})
    assert a.load_summary(TODAY)["state"] == "very_high"  # everything in the acute week -> ratio 4
    store.delete_activity("garmin:spike")
    store.upsert_activity("garmin:old", "garmin", _ts(TODAY - timedelta(days=20)), {"type": "running", "training_load": 500})
    assert a.load_summary(TODAY)["state"] == "detraining"


def test_load_summary_needs_history(store: Store) -> None:
    # A single workout on a brand-new account is not a "very high" spike.
    a = Analytics(store)
    store.upsert_activity("garmin:first", "garmin", _ts(TODAY), {"type": "running", "training_load": 120})
    s = a.load_summary(TODAY)
    assert s["state"] == "unknown" and s["ratio"] is None and s["today"] == 120
    # With two weeks of history the chronic load is averaged over those 14 days only.
    store.upsert_daily((TODAY - timedelta(days=13)).isoformat(), {"steps": 1})
    store.upsert_activity("garmin:old", "garmin", _ts(TODAY - timedelta(days=10)), {"type": "running", "training_load": 120})
    s = a.load_summary(TODAY)
    assert s["chronic"] == 120 and s["acute"] == 120 and s["ratio"] == 1.0


def test_load_ignores_hevy_and_missing_load(store: Store) -> None:
    store.upsert_activity("hevy:x", "hevy", _ts(TODAY), {"title": "x", "training_load": 999})
    store.upsert_activity("garmin:x", "garmin", _ts(TODAY), {"type": "running"})
    assert Analytics(store).load_summary(TODAY)["state"] == "unknown"


# -- views on empty / sparse data ------------------------------------------------------------


def test_views_on_empty_db(store: Store) -> None:
    a = Analytics(store)
    today = a.today()
    assert today["has_data"] is False
    assert today["recovery"] is None
    assert today["recent_sessions"] == []
    assert len(today["series"]["hrv"]) == 14
    trends = a.trends(7)
    assert len(trends["days"]) == 7 and trends["recovery"] == [None] * 7
    stats = a.strength_stats(4)
    assert stats["prs"] == [] and stats["muscle_sets_7d"] == {} and stats["exercise_history"] == {}
    assert all(v == 0 for v in stats["tonnage"])
    assert a.sessions(TODAY - timedelta(days=30), TODAY) == []
    assert a.session_detail("hevy:none") is None


def test_today_without_data_for_today(store: Store) -> None:
    store.upsert_daily((TODAY - timedelta(days=3)).isoformat(), {"vo2max": 49.0})
    store.upsert_daily((TODAY - timedelta(days=1)).isoformat(), {"resting_hr": 50, "vo2max": 50.5})
    t = Analytics(store).today()
    assert t["has_data"] is True
    assert t["resting_hr"] is None
    assert t["vo2max"] == 50.5  # most recent device estimate


def test_vo2max_falls_back_to_profile(store: Store) -> None:
    assert Analytics(store).today()["vo2max"] is None
    store.set_profile_field("sync:vo2max", 48.0, "garmin", False)
    assert Analytics(store).today()["vo2max"] == 48.0
    store.set_profile_field("manual:vo2max", 52.0, "manual", True)
    assert Analytics(store).today()["vo2max"] == 52.0
    store.upsert_daily(TODAY.isoformat(), {"vo2max": 51.0})
    assert Analytics(store).today()["vo2max"] == 52.0  # the manual value wins, as in profile and coach
    assert Analytics(store).trends(7)["vo2max"][-1] == 51.0


def test_strength_stats_and_session_detail(store: Store) -> None:
    store.upsert_templates([{"id": "T1", "title": "Bench", "primary": "chest", "secondary": ["triceps"]}])
    workout = {
        "title": "Push",
        "end_ts": _ts(TODAY) + 3600,
        "exercises": [
            {
                "title": "Bench",
                "template_id": "T1",
                "sets": [{"type": "warmup", "weight_kg": 40, "reps": 10}, {"weight_kg": 100, "reps": 5}],
            }
        ],
    }
    store.upsert_activity("hevy:w1", "hevy", _ts(TODAY), workout)
    store.upsert_activity("garmin:1", "garmin", _ts(TODAY) + 60, {"type": "strength_training", "avg_hr": 120})
    store.set_activity_link("hevy:w1", "garmin:1")
    store.set_activity_link("garmin:1", "hevy:w1")
    a = Analytics(store)
    stats = a.strength_stats(4)
    assert stats["muscle_sets_7d"] == {"chest": 1.0, "triceps": 0.5}
    assert stats["prs"][0]["e1rm"] == 116.7
    assert sum(stats["tonnage"]) == 500

    sessions = a.sessions(TODAY - timedelta(days=1), TODAY)
    assert [s["id"] for s in sessions] == ["hevy:w1"]  # the linked Garmin activity is merged
    assert sessions[0]["sources"] == ["hevy", "garmin"] and sessions[0]["avg_hr"] == 120

    detail = a.session_detail("hevy:w1")
    assert detail is not None
    assert detail["exercises"][0]["muscle"] == "chest" and detail["exercises"][0]["volume_kg"] == 500


def test_cardio_session_label(store: Store) -> None:
    store.upsert_activity("garmin:9", "garmin", _ts(TODAY), {"type": "some_new_sport", "duration_s": 60})
    s = Analytics(store).sessions(TODAY, TODAY)
    assert s[0]["title"] == "Some New Sport" and s[0]["kind"] == "cardio"


def test_dashboard_endpoints_empty(client: Any, auth: dict[str, str]) -> None:
    assert client.get("/api/dashboard", headers=auth).status_code == 200
    assert client.get("/api/trends?days=7", headers=auth).status_code == 200
    assert client.get("/api/trends?days=1000", headers=auth).status_code == 422
    assert client.get("/api/training/strength?weeks=4", headers=auth).status_code == 200
    assert client.get("/api/training/sessions?days=0", headers=auth).status_code == 422
    assert client.get("/api/training/sessions/hevy:unknown", headers=auth).status_code == 404
    assert client.get("/api/training/sessions/..%2F..%2Fetc", headers=auth).status_code in (404, 422)


def test_activities_use_the_local_calendar_day(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    import os
    import time

    old = os.environ.get("TZ")
    os.environ["TZ"] = "Europe/Berlin"
    time.tzset()
    try:
        from app.core.dates import day_start, local_day

        monday = date(2026, 12, 21)
        ts = day_start(monday) + 30 * 60  # 00:30 local = 23:30 UTC on Sunday
        assert local_day(ts) == monday
        assert datetime.fromtimestamp(ts, UTC).date() == monday - timedelta(days=1)
        store.upsert_activity("garmin:late", "garmin", ts, {"type": "running", "training_load": 80})
        store.upsert_activity("hevy:late", "hevy", ts, {"title": "Push", "exercises": []})
        a = Analytics(store)
        assert a.load_summary(monday)["today"] == 80
        assert a._load_by_day(monday, monday) == {monday.isoformat(): 80}
    finally:
        # Restore the caller's zone exactly – later tests rely on it.
        if old is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = old
        time.tzset()
