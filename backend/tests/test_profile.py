"""Profile provenance: synced vs. manual override vs. reset, and validation."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.db.store import Store
from app.services.analytics import Analytics
from app.services.profile import ProfileService, ProfileValidationError, age_from, validate_value

from .conftest import connect_all


@pytest.fixture
def profile(store: Store) -> ProfileService:
    return ProfileService(store)


def test_synced_value_has_source(profile: ProfileService) -> None:
    profile.apply_synced({"height_cm": 181.04, "unknown": 1, "max_hr": 190, "goals": ["muscle"]}, "garmin")
    eff = profile.effective()
    assert eff["height_cm"] == {"value": 181.0, "source": "garmin", "overridden": False, "synced_value": 181.0, "synced_source": "garmin"}
    assert eff["max_hr"]["value"] == 190 and eff["max_hr"]["source"] == "garmin"
    assert eff["goals"]["value"] is None  # not a syncable field


def test_synced_invalid_values_are_dropped(profile: ProfileService) -> None:
    profile.apply_synced({"height_cm": 999, "weight_kg": float("nan"), "sex": "robot", "birth_date": "1900-01-01"}, "garmin")
    assert all(v["value"] is None for v in profile.effective().values())


def test_manual_overrides_sync_and_reset_restores(profile: ProfileService) -> None:
    profile.apply_synced({"height_cm": 180}, "garmin")
    profile.update_manual({"height_cm": 182})
    eff = profile.effective()["height_cm"]
    assert eff["value"] == 182.0 and eff["source"] == "manual" and eff["overridden"] is True and eff["synced_value"] == 180.0

    # A later sync updates the synced value but never the manual override.
    profile.apply_synced({"height_cm": 179}, "garmin")
    eff = profile.effective()["height_cm"]
    assert eff["value"] == 182.0 and eff["synced_value"] == 179.0

    profile.reset_to_synced("height_cm")
    eff = profile.effective()["height_cm"]
    assert eff["value"] == 179.0 and eff["source"] == "garmin" and eff["overridden"] is False


def test_manual_without_sync_is_not_marked_overridden(profile: ProfileService) -> None:
    profile.update_manual({"experience_level": "advanced"})
    eff = profile.effective()["experience_level"]
    assert eff["value"] == "advanced" and eff["overridden"] is False


def test_manual_none_deletes_override(profile: ProfileService) -> None:
    profile.update_manual({"nickname": "Runner"})
    profile.update_manual({"nickname": None})
    assert profile.effective()["nickname"]["value"] is None


def test_reset_unknown_field(profile: ProfileService) -> None:
    with pytest.raises(ProfileValidationError):
        profile.reset_to_synced("password_hash")


def test_update_manual_is_all_or_nothing(profile: ProfileService) -> None:
    with pytest.raises(ProfileValidationError):
        profile.update_manual({"height_cm": 180, "weight_kg": 5000})
    assert profile.effective()["height_cm"]["value"] is None


def test_weight_from_latest_body_measurement(store: Store, profile: ProfileService) -> None:
    analytics = Analytics(store)
    profile.apply_synced({"weight_kg": 85.0}, "garmin")
    today = date.today()
    store.upsert_body("garmin:a", (today - timedelta(days=10)).isoformat(), "garmin", {"weight_kg": 83.0, "fat_percent": 18.0})
    store.upsert_body("hevy:b", (today - timedelta(days=2)).isoformat(), "hevy", {"weight_kg": 81.5})
    store.upsert_body("hevy:c", (today - timedelta(days=1)).isoformat(), "hevy", {"waist_cm": 80.0})
    body = analytics.latest_body()
    assert body is not None
    eff = profile.effective(body)
    assert eff["weight_kg"]["value"] == 81.5 and eff["weight_kg"]["source"] == "hevy"
    assert eff["body_fat_percent"]["value"] == 18.0  # carried over from the last measurement that had it
    profile.update_manual({"weight_kg": 80.0})
    eff = profile.effective(body)
    assert eff["weight_kg"]["value"] == 80.0 and eff["weight_kg"]["synced_value"] == 81.5


def test_latest_body_empty(store: Store) -> None:
    assert Analytics(store).latest_body() is None


def test_missing_required(profile: ProfileService) -> None:
    assert "birth_date" in profile.missing_required()
    profile.update_manual({"goals": []})
    assert "goals" in profile.missing_required()


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("height_cm", 99),
        ("height_cm", "180"),
        ("height_cm", True),
        ("height_cm", float("nan")),
        ("height_cm", float("inf")),
        ("height_cm", 10**400),
        ("days_per_week", 8),
        ("birth_date", "2024-02-30"),
        ("birth_date", date.today().isoformat()),
        ("birth_date", "1800-01-01"),
        ("birth_date", 19900101),
        ("sex", "x"),
        ("goals", ["muscle", "flying"]),
        ("goals", "muscle"),
        ("nickname", "x" * 41),
        ("nickname", 5),
        ("share_limitations_with_ai", "true"),
        ("unknown_field", 1),
    ],
)
def test_validate_value_rejects(field: str, value: Any) -> None:
    with pytest.raises(ProfileValidationError):
        validate_value(field, value)


def test_validate_value_normalises() -> None:
    assert validate_value("goals", ["strength", "muscle", "muscle"]) == ["muscle", "strength"]
    assert validate_value("days_per_week", 3.0) == 3
    assert validate_value("weight_kg", 80.456) == 80.5
    assert validate_value("limitations", "  Knie\x00\u202e links\n ") == "Knie links"
    assert validate_value("nickname", "   ") is None


def test_age_from() -> None:
    assert age_from("2000-06-15", date(2024, 6, 14)) == 23
    assert age_from("2000-06-15", date(2024, 6, 15)) == 24
    assert age_from(None) is None


# -- API ------------------------------------------------------------------------


def test_profile_api_flow(client: TestClient, auth: dict[str, str]) -> None:
    r = client.post("/api/onboarding/complete", headers=auth)
    assert r.status_code == 422

    r = client.post("/api/connections/garmin", json={"api_key": "demo-garmin-personal-api-key-0000"}, headers=auth)
    # Garmin's Personal API provides heart-rate settings, VO2max and the latest weigh-in right away …
    assert r.json() == {"status": "connected", "detected": ["body_fat_percent", "lactate_threshold_hr", "max_hr", "vo2max", "weight_kg"]}
    connect_all(client, auth)
    view = client.get("/api/profile", headers=auth).json()
    assert view["fields"]["vo2max"]["source"] == "garmin"
    assert view["fields"]["weight_kg"]["source"] == "garmin"
    # … but no birth date, sex or height – onboarding asks for those.
    assert set(view["missing_required"]) == {
        "birth_date",
        "sex",
        "height_cm",
        "experience_level",
        "goals",
        "days_per_week",
    }

    r = client.put("/api/profile", json={"values": {"height_cm": 5000}}, headers=auth)
    assert r.status_code == 422
    r = client.put(
        "/api/profile",
        json={
            "values": {
                "experience_level": "intermediate",
                "goals": ["muscle"],
                "days_per_week": 4,
                "height_cm": 183,
                "birth_date": "1990-02-03",
                "sex": "female",
                "weight_kg": 70,
                "vo2max": 55,
            }
        },
        headers=auth,
    )
    assert r.status_code == 200
    data = r.json()
    assert data["missing_required"] == []
    assert data["fields"]["vo2max"]["source"] == "manual" and data["fields"]["vo2max"]["overridden"] is True

    r = client.post("/api/profile/reset", json={"field": "vo2max"}, headers=auth)
    assert r.json()["fields"]["vo2max"]["source"] == "garmin"
    assert client.post("/api/profile/reset", json={"field": "nope"}, headers=auth).status_code == 422


def test_profile_api_rejects_too_many_fields(client: TestClient, auth: dict[str, str]) -> None:
    values = {f"f{i}": 1 for i in range(100)}
    assert client.put("/api/profile", json={"values": values}, headers=auth).status_code == 422


def test_sleep_goal_keeps_quarter_hours() -> None:
    assert validate_value("sleep_goal_h", 7.25) == 7.25
    assert validate_value("weight_kg", 80.04) == 80.0
