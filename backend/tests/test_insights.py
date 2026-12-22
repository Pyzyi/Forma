"""Relations: found when there are any, silent when not, permission for the coach."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.context import AppContext
from app.core.dates import day_start
from app.db.store import Store
from app.services import insights
from app.services.analytics import Analytics
from app.services.insights import QUESTIONS, InsightService, accepted, adjust, ranks, relation, show


def ago(days: int) -> str:
    return (date.today() - timedelta(days=days)).isoformat()


def fill(store: Store, days: int, effect: float, seed: int = 1) -> None:
    """Sleep, stress and calories; ``effect``: stress points per hour of sleep."""
    r = random.Random(seed)
    for d in range(1, days + 1):
        h = 7 + r.gauss(0, 0.8)
        store.upsert_daily(
            ago(d),
            {
                "sleep": {"total_s": int(h * 3600), "score": round(75 + r.gauss(0, 6))},
                "hrv": {"last_night": round(60 + r.gauss(0, 6))},
                "resting_hr": round(50 + r.gauss(0, 2)),
                "stress_rest_s": 40_000,
                "stress_medium_s": round((30 + effect * (h - 7) + r.gauss(0, 4)) / 100 * (24 - h) * 3600),
                "steps": round(9000 + r.gauss(0, 2500)),
                "calories_eaten": round(2300 - 200 * (h - 7) * (effect != 0) + r.gauss(0, 150)),
            },
        )


def view(store: Store) -> dict[str, Any]:
    return InsightService(store, Analytics(store)).relations()


def test_finds_a_real_relation_with_the_right_direction(store: Store) -> None:
    fill(store, 200, -5)
    got = {x["key"]: x for x in view(store)["found"]}
    x = got["sleep_h-stress"]
    assert x["high"]["value"] < 30 < x["low"]["value"] and x["grade"] == "stark" and x["days"] == 200
    text = x["text"].replace("\u00a0", " ")
    assert text.startswith("Nach langen Nächten (Ø 7,9 h)") and "lag dein Anteil stressiger Stunden im Schnitt bei 2" in text
    assert got["sleep_h-kcal"]["nutrition"] and not x["nutrition"]


def test_noise_gives_no_findings_in_most_cases() -> None:
    r, alarms = random.Random(4), 0
    for _ in range(60):
        p = {}
        for k in range(15):
            a: list[float | None] = [r.gauss(0, 1) + (i % 7) + i / 20 for i in range(150)]
            b: list[float | None] = [r.gauss(0, 1) + (i % 7) + i / 20 for i in range(150)]
            res = relation(adjust(a), adjust(b), k % 2)
            assert res is not None
            p[str(k)] = res["p"]
        alarms += bool(accepted(p))
    assert alarms <= 9  # expected: about 3 of 60


def test_a_shared_monthly_rhythm_is_not_a_relation() -> None:
    r, alarms = random.Random(5), 0
    for n in range(40):
        a, b = ([r.gauss(0, 1) + 0.8 * math.sin(i * 2 * math.pi / 30 + n) for i in range(300)] for _ in range(2))
        res = relation(adjust(list(a)), adjust(list(b)), 0)
        assert res is not None
        alarms += res["p"] < 0.01
    assert alarms <= 4


def test_empty_short_and_constant_data(store: Store) -> None:
    empty = view(store)
    assert not empty["found"] and not empty["none"] and len(empty["waiting"]) == len(QUESTIONS)
    fill(store, 20, -5)
    assert not view(store)["found"]
    for d in range(1, 100):
        store.upsert_daily(
            ago(d), {"sleep": {"total_s": 25200, "score": 80}, "stress_rest_s": 40_000, "stress_high_s": 9000, "steps": 0, "resting_hr": 50}
        )
    got = view(store)
    assert not got["found"] and "sleep_h-stress" in {x["key"] for x in got["none"]}


def test_today_does_not_count(store: Store) -> None:
    fill(store, 60, -5)
    before = view(store)
    store.upsert_daily(ago(0), {"stress_rest_s": 40_000, "stress_high_s": 30_000, "sleep": {"total_s": 60}})
    assert view(store) == before


def test_helpers() -> None:
    assert ranks([3, 1, 1, 2]) == [3, 0.5, 0.5, 2]
    assert accepted({"a": 0.001, "b": 0.03, "c": 0.9}) == {"a", "b"} and accepted({}) == set()
    assert show("late", 18.51) == "18:30 Uhr" and show("late", 24.25) == "0:15 Uhr" and show("strength", -0.01) == "+0,0\u00a0%"
    assert show("kcal", 2345.6) == "2.346\u00a0kcal" and show("strength", -1.25) == "−1,2\u00a0%" and show("strength", 2) == "+2,0\u00a0%"
    # A slow trend and the weekly rhythm alone leave nothing.
    flat = adjust([i / 10 + (i % 7) for i in range(100)])
    assert max(abs(v) for v in flat[20:80] if v is not None) < 0.2


@pytest.mark.parametrize(
    ("chosen", "insight", "food"),
    [
        ({"ai_consent": True}, False, False),
        ({"ai_consent": True, "ai_share_insights": True}, True, False),
        ({"ai_consent": True, "ai_share_insights": True, "ai_share_nutrition": True}, True, True),
        ({"ai_consent": True, "ai_share_insights": False, "ai_share_nutrition": True}, False, False),
    ],
)
def test_coach_needs_the_permission(ctx: AppContext, chosen: dict[str, Any], insight: bool, food: bool) -> None:
    fill(ctx.store, 120, -5)
    ctx.store.set_settings(chosen)
    text = ctx.coach.build_context()
    assert ("Schlafdauer und Stress" in text) is insight
    assert ("Schlafdauer und Gegessene Kalorien" in text) is food


def test_asked_once_and_only_if_there_is_something(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    client.headers.update(auth)
    ctx.store.set_settings({"ai_consent": True})
    assert client.get("/api/coach/status").json()["ask_insights"] is False
    fill(ctx.store, 120, -5)
    assert client.get("/api/coach/status").json()["ask_insights"] is True
    assert client.get("/api/insights").json()["found"]
    assert client.put("/api/settings", json={"ai_share_insights": True}).status_code == 200
    ctx.store.add_coach_message("assistant", "Schlaf und Stress")
    assert client.put("/api/settings", json={"ai_share_insights": False}).json()["ai_history_after"] == ctx.store.last_coach_message_id()
    assert client.get("/api/coach/status").json()["ask_insights"] is False


def test_needs_a_login(client: TestClient) -> None:
    assert client.get("/api/insights").status_code == 401


def test_every_question_can_be_described() -> None:
    e = {"days": 50, "x_low": 1.0, "x_high": 2.0, "y_low": 3.0, "y_high": 4.0}
    for q in QUESTIONS:
        d = InsightService._describe(q, 0.4, e)
        assert d["text"].endswith(".") and d["grade"] == "mittel" and q.x in insights._LABEL


def test_a_changed_weekly_rhythm_is_not_a_relation() -> None:
    r, alarms = random.Random(6), 0
    for _ in range(30):
        week = [2.0 * (i % 7 in ((0, 1) if i < 180 else (3, 4))) for i in range(360)]
        a, b = ([w + r.gauss(0, 1) for w in week] for _ in range(2))
        res = relation(adjust(list(a)), adjust(list(b)), 0)
        assert res is not None
        alarms += res["p"] < 0.01
    assert alarms <= 4


def test_longer_sleep_alone_does_not_lower_stress(store: Store) -> None:
    r = random.Random(8)
    for d in range(1, 300):
        h, awake = 7 + r.gauss(0, 1), 36 + r.gauss(0, 5)
        medium = round(awake / 100 * (24 - h) * 3600)
        store.upsert_daily(
            ago(d),
            {
                "sleep": {"total_s": int(h * 3600)},
                "stress_avg": round((15 * h + awake * (24 - h)) / 24),
                "stress_medium_s": medium,
                "stress_rest_s": 80_000 - medium,
            },
        )
    assert not view(store)["found"]


def test_training_without_a_load_is_unknown_not_rest(store: Store) -> None:
    noon = day_start(date.today() - timedelta(days=3)) + 12 * 3600
    for d in range(1, 9):
        store.upsert_daily(ago(d), {"steps": 5000})
    store.upsert_activity("hevy:a", "hevy", noon, {"title": "x", "end_ts": noon + 3600, "exercises": []})
    store.upsert_activity("garmin:1", "garmin", noon + 86400, {"type": "running", "training_load": 80, "duration_s": 1800})
    load = InsightService(store, Analytics(store))._series(date.today() - timedelta(days=8), date.today() - timedelta(days=1))["load"]
    assert load == [0, 0, 0, 0, 0, None, 80, 0]


def test_training_after_midnight_belongs_to_the_evening(store: Store) -> None:
    start = day_start(date.today() - timedelta(days=3)) + 20 * 60
    store.upsert_activity("garmin:1", "garmin", start, {"type": "running", "training_load": 80, "duration_s": 3600})
    late = InsightService(store, Analytics(store))._series(date.today() - timedelta(days=8), date.today() - timedelta(days=1))["late"]
    assert [round(x, 1) if x else x for x in late] == [None] * 4 + [25.3] + [None] * 3


def test_odd_stored_values_do_no_harm(store: Store) -> None:
    fill(store, 120, -5)
    odd: list[dict[str, Any]] = [
        {"sleep": []},
        {"sleep": {"total_s": None}},
        {"steps": "9"},
        {"stress_medium_s": "x"},
        {"hrv": {"last_night": None}},
    ]
    for d, values in enumerate(odd, 3):
        store.upsert_daily(ago(d), values)
    assert "sleep_h-stress" in {x["key"] for x in view(store)["found"]}


def test_not_asked_if_nothing_would_be_sent(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.headers.update(auth)
    ctx.store.set_settings({"ai_consent": True, "ai_share_nutrition": False})
    monkeypatch.setattr(ctx.insights, "relations", lambda: {"found": [{"nutrition": True}]})
    assert client.get("/api/coach/status").json()["ask_insights"] is False
