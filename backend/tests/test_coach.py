"""Coach: data minimisation of the model context, brief parsing and endpoint gating."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.db.store import Store
from app.integrations.base import IntegrationError
from app.services.analytics import Analytics
from app.services.coach import CoachService, privacy_from_settings

from .conftest import connect_all

TODAY = date.today()
BIRTH = (TODAY - timedelta(days=365 * 34 + 20)).isoformat()


def _ts(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, 12, tzinfo=UTC).timestamp())


@pytest.fixture
def coach(store: Store) -> CoachService:
    svc = CoachService(store, Analytics(store))
    svc.profile.update_manual(
        {
            "nickname": "UniqueNick",
            "birth_date": BIRTH,
            "sex": "female",
            "height_cm": 170,
            "limitations": "SecretKneeIssue",
            "goals": ["strength"],
        }
    )
    store.upsert_daily(TODAY.isoformat(), {"resting_hr": 48, "sleep": {"total_s": 27000, "score": 80}, "hrv": {"last_night": 66}})
    store.upsert_activity(
        "garmin:123456789",
        "garmin",
        _ts(TODAY),
        {"type": "running", "name": "Morning Run in Hometown", "duration_s": 1800, "distance_m": 5000, "avg_hr": 150},
    )
    store.upsert_activity(
        "hevy:abcdef-uuid",
        "hevy",
        _ts(TODAY - timedelta(days=1)),
        {"title": "PrivateWorkoutTitle", "exercises": [{"title": "Bench Press", "sets": [{"weight_kg": 80, "reps": 5, "rpe": 8}]}]},
    )
    return svc


def test_context_contains_no_identifiers(coach: CoachService) -> None:
    ctx = coach.build_context()
    for forbidden in ("hevy:", "garmin:", "123456789", "abcdef-uuid", "UniqueNick", BIRTH, "Hometown", "PrivateWorkoutTitle"):
        assert forbidden not in ctx, forbidden
    assert "Alter: 34" in ctx
    assert "Bench Press" in ctx and "Laufen" in ctx
    assert "Ruhepuls" in ctx


def test_limitations_only_with_opt_in(coach: CoachService) -> None:
    assert "SecretKneeIssue" not in coach.build_context()
    coach.profile.update_manual({"share_limitations_with_ai": False})
    assert "SecretKneeIssue" not in coach.build_context()
    coach.profile.update_manual({"share_limitations_with_ai": True})
    assert "SecretKneeIssue" in coach.build_context()


def test_context_on_empty_store(store: Store) -> None:
    ctx = CoachService(store, Analytics(store)).build_context()
    assert "keine Einheiten erfasst" in ctx
    assert "Alter: –" in ctx


def test_chat_messages_include_history_and_system(coach: CoachService, store: Store) -> None:
    for i in range(30):
        store.add_coach_message("user" if i % 2 == 0 else "assistant", f"msg {i}")
    msgs = coach.chat_messages("Neue Frage")
    assert msgs[0]["role"] == "system" and msgs[1]["role"] == "system"
    assert msgs[-1] == {"role": "user", "content": "Neue Frage"}
    assert len(msgs) == 2 + 20 + 1
    assert all(m["role"] in {"system", "user", "assistant"} for m in msgs)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "no json at all",
        "{not valid}",
        "[1, 2]",
        '{"headline": "x"}',
        '{"headline": 5, "recommendation": "y"}',
        '{"headline": "", "recommendation": "y"}',
        "{" * 5000,
    ],
)
def test_parse_brief_rejects(raw: str) -> None:
    with pytest.raises(IntegrationError):
        CoachService.parse_brief(raw)


def test_parse_brief_accepts_wrapped_and_sanitises() -> None:
    raw = (
        "Hier ist dein Briefing:\n```json\n"
        + json.dumps(
            {
                "headline": "H\x00eadline " + "x" * 300,
                "status": "ok",
                "recommendation": "Train",
                "focus": ["a", 5, None, "b", "c", "d", "e", "f"],
                "extra": "ignored",
            }
        )
        + "\n```"
    )
    brief = CoachService.parse_brief(raw)
    assert set(brief) == {"headline", "status", "recommendation", "focus"}
    assert brief["headline"].startswith("Headline") and len(brief["headline"]) == 140
    assert brief["focus"] == ["a", "b", "c"]


def test_parse_brief_focus_wrong_type() -> None:
    assert CoachService.parse_brief('{"headline": "h", "recommendation": "r", "focus": "single"}')["focus"] == []


def test_privacy_from_settings_defaults_to_strict() -> None:
    p = privacy_from_settings({})
    assert p.zdr and p.only_mistral
    p = privacy_from_settings({"ai_zdr": False, "ai_only_mistral": False})
    assert not p.zdr and not p.only_mistral


# -- endpoints ------------------------------------------------------------------------


def test_coach_requires_consent_and_config(client: TestClient, auth: dict[str, str]) -> None:
    assert client.post("/api/coach/chat", json={"message": "hi"}, headers=auth).status_code == 403
    client.put("/api/settings", json={"ai_consent": True}, headers=auth)
    assert client.post("/api/coach/chat", json={"message": "hi"}, headers=auth).status_code == 409
    assert client.post("/api/coach/brief", headers=auth).status_code == 409


def test_coach_chat_and_brief_demo(client: TestClient, auth: dict[str, str]) -> None:
    connect_all(client, auth)
    r = client.post("/api/connections/openrouter", json={"api_key": "sk-or-v1-abcdefghijklmnopqrstuvwxyz"}, headers=auth)
    assert r.status_code == 200
    settings = client.get("/api/settings", headers=auth).json()
    assert settings["ai_model"].startswith("mistralai/")
    client.put("/api/settings", json={"ai_consent": True}, headers=auth)

    assert client.post("/api/coach/chat", json={"message": "\x00\x01"}, headers=auth).status_code == 422
    assert client.post("/api/coach/chat", json={"message": "x" * 2001}, headers=auth).status_code == 422
    r = client.post("/api/coach/chat", json={"message": "Wie trainiere ich heute?"}, headers=auth)
    assert r.status_code == 200
    lines = [json.loads(x) for x in r.text.strip().splitlines()]
    assert lines[-1] == {"done": True}
    msgs = client.get("/api/coach/messages", headers=auth).json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]

    r = client.post("/api/coach/brief", headers=auth)
    assert r.status_code == 200 and r.json()["brief"]["content"]["headline"]
    assert client.get("/api/coach/brief", headers=auth).json()["brief"] is not None

    ctx = client.get("/api/coach/context", headers=auth).json()["context"]
    assert "hevy:" not in ctx and "garmin:" not in ctx

    assert client.delete("/api/coach/messages", headers=auth).status_code == 200
    assert client.get("/api/coach/messages", headers=auth).json()["messages"] == []


def test_settings_validation(client: TestClient, auth: dict[str, str]) -> None:
    assert client.put("/api/settings", json={"ai_model": "openai/gpt-4o"}, headers=auth).status_code == 422
    assert client.put("/api/settings", json={"retention_days": -1}, headers=auth).status_code == 422
    assert client.put("/api/settings", json={"theme": "neon"}, headers=auth).status_code == 422
    assert client.put("/api/settings", json={"unknown": 1}, headers=auth).status_code == 422
    r = client.put("/api/settings", json={"ai_consent": True}, headers=auth)
    assert r.json()["ai_consent_at"] is not None
    r = client.put("/api/settings", json={"ai_consent": False}, headers=auth)
    assert r.json()["ai_consent_at"] is None


def test_parse_brief_is_linear_on_hostile_input() -> None:
    import time

    raw = "{" * 200_000 + "x"
    start = time.perf_counter()
    with pytest.raises(IntegrationError):
        CoachService.parse_brief(raw)
    assert time.perf_counter() - start < 1.0
