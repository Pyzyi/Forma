"""Body measurements: entries, trend, sources and estimates."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.context import AppContext
from app.db.store import Store
from app.integrations import garmin, hevy
from app.services.analytics import Analytics, by_day
from app.services.body import BodyService, tape_fat, weekly_rate, weight_trend
from app.services.profile import ProfileService


def ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def test_trend_smooths_and_ignores_gaps() -> None:
    noisy = [(ago(30 - i), 80 + (0.8 if i % 2 else -0.8)) for i in range(30)]
    tail = [v for _, v in weight_trend(noisy)[20:]]
    assert max(tail) - min(tail) < 0.6
    assert weight_trend([(ago(400), 90.0), (ago(0), 80.0)])[-1][1] == 80.0  # after a year the old value does not count
    assert weight_trend([]) == []


def test_weekly_rate() -> None:
    down = [(ago(28 - i), 80 - i * 0.05) for i in range(29)]
    assert weekly_rate(down, date.today()) == -0.35
    assert weekly_rate(down[-5:], date.today()) is None  # five days are no trend
    assert weekly_rate([], date.today()) is None


def test_tape_method() -> None:
    assert tape_fat({"abdomen_cm": 86, "neck_cm": 38}, "male", 180) == pytest.approx(16.6, abs=0.6)
    assert tape_fat({"waist_cm": 72, "hips_cm": 98, "neck_cm": 33}, "female", 168) == pytest.approx(26, abs=1.5)
    assert tape_fat({"waist_cm": 30, "neck_cm": 38}, "male", 180) is None
    assert tape_fat({"waist_cm": 86, "neck_cm": 38}, "other", 180) is None
    assert tape_fat({"waist_cm": 86, "neck_cm": 38}, "male", None) is None


def test_one_day_from_several_sources(store: Store) -> None:
    store.upsert_body("garmin:x", ago(0), "garmin", {"weight_kg": 81.0, "fat_percent": 17.0})
    store.upsert_body("manual:0123456789abcdef", ago(0), "manual", {"waist_cm": 83.0})
    merged = by_day(store.get_body_range(ago(1), ago(0)))
    assert merged[ago(0)]["weight_kg"] == 81.0 and merged[ago(0)]["waist_cm"] == 83.0
    assert Analytics(store).trends(7)["weight"][-1] == 81.0  # the tape entry does not hide the scale
    latest = BodyService(store).overview(30)["latest"]
    assert latest["weight_kg"]["source"] == "garmin" and latest["waist_cm"]["source"] == "manual"


def test_fat_methods_stay_apart(store: Store) -> None:
    body = BodyService(store)
    store.upsert_body("garmin:x", ago(3), "garmin", {"weight_kg": 81.0, "fat_percent": 18.0})
    body.save(None, date.today(), {"fat_percent": 14.5}, "dexa", None)
    body.save(None, date.today() - timedelta(days=300), {"fat_percent": 30}, "caliper", None)
    out = body.overview(30)
    assert [(f["method"], f["value"]) for f in out["fat"]] == [("dexa", 14.5), ("caliper", 30), ("scale", 18.0)]
    assert out["fat_range"] == {"low": 14.5, "high": 18.0, "methods": ["dexa", "scale"]}  # the old one does not count


def test_change_compares_with_two_months(store: Store) -> None:
    for days, waist in ((200, 95.0), (55, 85.5), (28, 84.0), (0, 83.5)):
        store.upsert_body(f"hevy:{days}", ago(days), "hevy", {"waist_cm": waist})
    out = BodyService(store).overview(30)
    assert out["latest"]["waist_cm"] == {"day": ago(0), "value": 83.5, "delta": -2.0, "since": ago(55), "source": "hevy"}
    assert out["series"]["waist_cm"] == [(ago(28), 84.0), (ago(0), 83.5)]
    assert out["next_girth"] == ago(-14)


def test_blood_pressure_is_averaged_per_day(store: Store) -> None:
    body = BodyService(store)
    body.save(None, date.today(), {"systolic": 130, "diastolic": 80}, None, None)
    body.save(None, date.today(), {"systolic": 120, "diastolic": 76, "pulse": 58}, None, None)
    latest = body.overview(30)["latest"]
    assert (latest["systolic"]["value"], latest["diastolic"]["value"], latest["pulse"]["value"]) == (125, 78, 58)


def test_api(client: TestClient, ctx: AppContext, auth: dict[str, str]) -> None:
    assert client.get("/api/body", headers=auth).json()["latest"] == {}
    body: dict[str, Any] = {"day": ago(0), "values": {"weight_kg": 80.44, "waist_cm": 84}, "note": " nüchtern\u0000 "}
    entry = client.post("/api/body/entries", json=body, headers=auth).json()["id"]
    out = client.get("/api/body?days=30", headers=auth).json()
    assert out["entries"] == [{"id": entry, "day": ago(0), "weight_kg": 80.4, "waist_cm": 84, "note": "nüchtern"}]
    assert client.put(f"/api/body/entries/{entry}", json=body | {"values": {"weight_kg": 79}}, headers=auth).status_code == 200
    assert "waist_cm" not in client.get("/api/body", headers=auth).json()["entries"][0]
    assert client.get("/api/profile", headers=auth).json()["fields"]["weight_kg"]["value"] == 79
    # Synced measurements cannot be changed or removed here.
    ctx.store.upsert_body("garmin:x", ago(1), "garmin", {"weight_kg": 81.0})
    assert client.delete("/api/body/entries/garmin:x", headers=auth).status_code == 422
    assert client.delete("/api/body/entries/manual:0123456789abcdef", headers=auth).status_code == 404
    assert client.put("/api/body/entries/manual:0123456789abcdef", json=body, headers=auth).status_code == 404
    assert client.delete(f"/api/body/entries/{entry}", headers=auth).status_code == 200
    assert client.get("/api/body", headers=auth).json()["entries"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"values": {}}, {"values": {"weight_kg": 5}}, {"values": {"weight_kg": 1e400}}, {"values": {"systolic": 120}}, {"values": {"systolic": 80, "diastolic": 90}},
        {"values": {"unknown": 5}}, {"values": {"weight_kg": 80}, "day": "2999-01-01"}, {"values": {"weight_kg": 80}, "day": "1900-01-01"},
        {"values": {"fat_percent": 15}, "fat_method": "guess"}, {"values": {"weight_kg": "NaN"}}, {"values": {"weight_kg": 80}, "note": "x" * 201},
    ],
)  # fmt: skip
def test_invalid_entries(client: TestClient, auth: dict[str, str], body: dict[str, Any]) -> None:
    import json

    raw = json.dumps({"day": ago(0)} | body)
    assert client.post("/api/body/entries", content=raw, headers=auth | {"content-type": "application/json"}).status_code == 422


def test_synced_body_fields() -> None:
    row = hevy.normalize_body(
        {"date": "2025-01-01", "abdomen": 85, "hips": 95, "left_bicep_cm": 35, "right_calf": 999, "picture_url": "https://x"}
    )
    assert row == ("hevy:2025-01-01", "2025-01-01", {"abdomen_cm": 85, "hips_cm": 95, "left_arm_cm": 35})
    weighin = {"calendarDate": "2025-01-01", "weight": 80500, "bodyWater": 58.2, "muscleMass": 36100, "visceralFat": 7, "samplePk": 1}
    [(_, _, payload)] = garmin.normalize_weighins([weighin])
    assert payload == {"weight_kg": 80.5, "water_percent": 58.2, "muscle_mass_kg": 36.1, "visceral_fat": 7}


def test_newest_fat_and_weight_count_separately(store: Store) -> None:
    body, latest = BodyService(store), Analytics(store).latest_body
    assert latest() is None
    body.save(None, date.today() - timedelta(days=500), {"fat_percent": 20}, "dexa", None)
    assert latest() and latest()["fat_percent"] == 20  # type: ignore[index]  # own entries do not expire
    store.upsert_body("garmin:x", ago(5), "garmin", {"weight_kg": 81.0, "fat_percent": 18.0})
    body.save(None, date.today(), {"fat_percent": 14.5}, "dexa", None)
    fields = ProfileService(store).effective(latest())
    assert (fields["weight_kg"]["value"], fields["weight_kg"]["source"]) == (81.0, "garmin")
    assert (fields["body_fat_percent"]["value"], fields["body_fat_percent"]["source"]) == (14.5, "manual")


def test_later_measurement_replaces_the_onboarding_weight(store: Store) -> None:
    profile, body, latest = ProfileService(store), BodyService(store), Analytics(store).latest_body

    def weight() -> Any:
        return profile.values(latest())["weight_kg"]

    profile.update_manual({"weight_kg": 90})
    store.upsert_body("garmin:x", ago(0), "garmin", {"weight_kg": 85.0})
    assert weight() == 90  # a synced value never overrides what the user typed in
    body.save(None, date.today() - timedelta(days=3), {"weight_kg": 95}, None, None)
    assert weight() == 90  # older than the profile entry
    with store.db.tx() as c:
        c.execute("UPDATE profile SET updated_at = updated_at - 60")
    entry = body.save(None, date.today(), {"weight_kg": 80}, None, None)
    assert weight() == 80
    store.delete_manual_body(entry)
    assert weight() == 90


def test_later_entry_of_a_day_counts(store: Store) -> None:
    for i in range(20):
        day = date.today() - timedelta(days=i)
        store.upsert_body(f"manual:{i:011x}fffff", day.isoformat(), "manual", {"weight_kg": 70})
        BodyService(store).save(None, day, {"weight_kg": 85}, None, None)
    assert {v for _, v in BodyService(store).overview(30)["series"]["weight_kg"]} == {85}


def test_known_weighins_keep_their_id(store: Store) -> None:
    store.upsert_body(None, ago(0), "garmin", {"weight_kg": 80.0})
    store.upsert_body(None, ago(0), "garmin", {"weight_kg": 80.0, "water_percent": 55.0})
    assert len(store.get_body_range(ago(0), ago(0))) == 1


def test_stale_rate_is_hidden() -> None:
    assert weekly_rate([(ago(28 - i), 80 - i * 0.1) for i in range(16)], date.today()) is None
