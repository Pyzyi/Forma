"""Deterministic synthetic integrations for demo mode and tests.

They never touch the network. All values are generated – no real person's data.
"""

from __future__ import annotations

import math
import random
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

from .base import IntegrationError
from .garmin import GarminConnector
from .openrouter import Privacy

# Demo keys that simulate Garmin rejecting the key.
DEMO_INVALID_GARMIN_KEY = "invalid-garmin-key-000"

_EXERCISES = [
    ("t-bench", "Bench Press (Barbell)", "chest", ["triceps", "shoulders"], 80.0, 8),
    ("t-squat", "Squat (Barbell)", "quadriceps", ["glutes", "hamstrings"], 100.0, 6),
    ("t-dead", "Deadlift (Barbell)", "hamstrings", ["glutes", "lower_back"], 130.0, 5),
    ("t-ohp", "Overhead Press (Barbell)", "shoulders", ["triceps"], 50.0, 8),
    ("t-row", "Bent Over Row (Barbell)", "upper_back", ["lats", "biceps"], 70.0, 10),
    ("t-pull", "Lat Pulldown (Cable)", "lats", ["biceps"], 65.0, 10),
    ("t-curl", "Bicep Curl (Dumbbell)", "biceps", ["forearms"], 16.0, 12),
    ("t-dip", "Triceps Pushdown (Cable)", "triceps", [], 30.0, 12),
    ("t-lunge", "Lunge (Dumbbell)", "quadriceps", ["glutes"], 22.0, 10),
    ("t-calf", "Standing Calf Raise (Machine)", "calves", [], 90.0, 12),
]
_SPLITS = {
    "Push": ["t-bench", "t-ohp", "t-dip"],
    "Pull": ["t-dead", "t-row", "t-pull", "t-curl"],
    "Legs": ["t-squat", "t-lunge", "t-calf"],
}


def _rng(*parts: object) -> random.Random:
    return random.Random("|".join(map(str, parts)))  # noqa: S311  # nosec B311 - synthetic data only


def _training_days(days: int = 400) -> list[tuple[date, str]]:
    today = date.today()
    out = []
    order = list(_SPLITS)
    i = 0
    for offset in range(days, -1, -1):
        d = today - timedelta(days=offset)
        if d.weekday() in (0, 2, 4, 5):
            out.append((d, order[i % 3]))
            i += 1
    return out


def _workout_start(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, 17, 30, tzinfo=UTC).timestamp())


class FakeGarminSession:
    def __init__(self) -> None:
        self.failed_calls = 0
        self.denied: set[str] = set()

    def close(self) -> None:
        return None

    def profile(self) -> dict[str, Any]:
        # The Personal API exposes no birth date, sex or height – onboarding asks for those.
        return {"max_hr": 192, "vo2max": 51.0, "lactate_threshold_hr": 168, "weight_kg": 81.4, "body_fat_percent": 16.5}

    def days(self, start: str, end: str) -> tuple[dict[str, dict[str, Any]], bool]:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
        out = {}
        while s <= e:
            out[s.isoformat()] = self.day(s.isoformat())
            s += timedelta(days=1)
        return out, True

    def day(self, day: str) -> dict[str, Any]:
        d = date.fromisoformat(day)
        r = _rng("day", day)
        n = (date.today() - d).days
        trend = math.sin(n / 9)
        hrv = int(62 + 8 * trend + r.gauss(0, 5))
        rhr = int(50 - 2 * trend + r.gauss(0, 1.5))
        sleep_s = int(7.2 * 3600 + r.gauss(0, 2400))
        deep = int(sleep_s * r.uniform(0.15, 0.22))
        rem = int(sleep_s * r.uniform(0.18, 0.25))
        payload: dict[str, Any] = {
            "steps": int(9000 + r.gauss(0, 2500)) if n > 0 else int(5200 + r.gauss(0, 800)),
            "step_goal": 10000,
            "distance_m": int(7000 + r.gauss(0, 1500)),
            "calories_total": int(2600 + r.gauss(0, 250)),
            "calories_active": int(700 + r.gauss(0, 200)),
            "floors": max(0, int(r.gauss(10, 4))),
            "resting_hr": rhr,
            "min_hr": rhr - 4,
            "max_hr": int(150 + r.gauss(0, 15)),
            "stress_avg": max(5, min(80, int(28 - 5 * trend + r.gauss(0, 6)))),
            "body_battery_high": max(30, min(100, int(84 + 8 * trend + r.gauss(0, 6)))),
            "body_battery_low": max(5, min(60, int(22 + r.gauss(0, 6)))),
            "body_battery_latest": max(5, min(100, int(64 + r.gauss(0, 10)))),
            "intensity_min_moderate": max(0, int(r.gauss(25, 12))),
            "intensity_min_vigorous": max(0, int(r.gauss(15, 10))),
            "spo2_avg": int(r.uniform(94, 98)),
            "respiration_avg": round(r.uniform(13.5, 16), 1),
            "sleep": {
                "total_s": sleep_s,
                "deep_s": deep,
                "rem_s": rem,
                "light_s": sleep_s - deep - rem,
                "awake_s": int(r.uniform(600, 2400)),
                "score": max(40, min(98, int(78 + 8 * trend + r.gauss(0, 6)))),
                "start": f"{(d - timedelta(days=1)).isoformat()}T23:{r.randint(0, 50):02d}",
                "end": f"{day}T07:{r.randint(0, 40):02d}",
            },
            "hrv": {
                "last_night": hrv,
                "weekly_avg": int(62 + 6 * trend),
                "status": "balanced" if hrv > 55 else "unbalanced",
                "baseline_low": 54,
                "baseline_high": 72,
            },
        }
        if d.weekday() in (1, 6):  # VO2max is re-estimated after runs
            payload["vo2max"] = round(51.0 + 0.6 * trend, 1)
        return payload

    def activities(self, start: str, end: str) -> list[tuple[str, int, dict[str, Any]]]:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
        out = []
        for d, split in _training_days():
            if s <= d <= e:
                st = _workout_start(d) + 120
                r = _rng("gact", d)
                out.append(
                    (
                        f"garmin:9{d.strftime('%Y%m%d')}1",
                        st,
                        {
                            "type": "strength_training",
                            "name": f"Krafttraining – {split}",
                            "start_local": datetime.fromtimestamp(st, UTC).strftime("%Y-%m-%dT%H:%M:%S"),
                            "duration_s": 3900,
                            "calories": int(r.uniform(320, 480)),
                            "avg_hr": int(r.uniform(108, 124)),
                            "max_hr": int(r.uniform(150, 168)),
                            "training_load": round(r.uniform(55, 95), 1),
                            "aerobic_te": round(r.uniform(1.8, 2.8), 1),
                            "anaerobic_te": round(r.uniform(1.0, 2.4), 1),
                            "end_ts": st + 3900,
                        },
                    )
                )
        d = s
        while d <= e:
            if d.weekday() in (1, 6):
                r = _rng("run", d)
                km = 10.5 if d.weekday() == 6 else r.uniform(5, 8)
                dur = int(km * r.uniform(310, 345))
                st = int(datetime(d.year, d.month, d.day, 7, 15, tzinfo=UTC).timestamp())
                out.append(
                    (
                        f"garmin:8{d.strftime('%Y%m%d')}2",
                        st,
                        {
                            "type": "running",
                            "name": "Langer Lauf" if d.weekday() == 6 else "Lockerer Lauf",
                            "start_local": datetime.fromtimestamp(st, UTC).strftime("%Y-%m-%dT%H:%M:%S"),
                            "duration_s": dur,
                            "distance_m": int(km * 1000),
                            "calories": int(km * 68),
                            "avg_hr": int(r.uniform(138, 152)),
                            "max_hr": int(r.uniform(165, 182)),
                            "training_load": round(km * r.uniform(11, 15), 1),
                            "aerobic_te": round(r.uniform(2.6, 3.8), 1),
                            "anaerobic_te": round(r.uniform(0.2, 1.2), 1),
                            "elevation_gain_m": int(r.uniform(20, 120)),
                            "avg_speed_mps": round(km * 1000 / dur, 2),
                            "end_ts": st + dur,
                        },
                    )
                )
            d += timedelta(days=1)
        return out

    def weighins(self, start: str, end: str) -> list[tuple[str, str, dict[str, Any]]]:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
        out = []
        d = s
        while d <= e:
            if d.weekday() in (0, 3):
                n = (date.today() - d).days
                r = _rng("w", d)
                out.append(
                    (
                        f"garmin:{d}:1",
                        d.isoformat(),
                        {"weight_kg": round(81.4 + n * 0.012 + r.gauss(0, 0.3), 1), "fat_percent": round(16.5 + n * 0.008, 1)},
                    )
                )
            d += timedelta(days=1)
        return out


class FakeGarminConnector:
    def validate(self, api_key: str) -> None:
        GarminConnector.check_key_format(api_key)
        if api_key == DEMO_INVALID_GARMIN_KEY:
            raise IntegrationError("Garmin hat den API-Schlüssel abgelehnt.", auth=True)

    def session(self, api_key: str) -> FakeGarminSession:
        return FakeGarminSession()

    def forget_token(self) -> None:
        return None

    def key_expires_at(self, api_key: str | None) -> int | None:
        return None


class FakeHevyClient:
    def __init__(self, api_key: str) -> None:
        if api_key == "invalid-key-0000000":
            raise IntegrationError("Hevy hat den API-Key abgelehnt (Hevy Pro erforderlich).", auth=True)

    def __enter__(self) -> FakeHevyClient:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def close(self) -> None:
        return None

    def validate(self) -> None:
        return None

    def _workout(self, d: date, split: str, idx: int) -> tuple[str, int, dict[str, Any]]:
        start = _workout_start(d)
        weeks = idx / 4
        exercises = []
        lookup = {e[0]: e for e in _EXERCISES}
        for tid in _SPLITS[split]:
            _, title, _, _, base, reps = lookup[tid]
            r = _rng("set", d, tid)
            top = round((base * (0.85 + min(weeks, 40) * 0.004)) / 2.5) * 2.5
            sets = [{"type": "warmup", "weight_kg": round(top * 0.6 / 2.5) * 2.5, "reps": reps}]
            for _ in range(3):
                sets.append({"type": "normal", "weight_kg": top, "reps": max(3, reps + r.randint(-2, 1)), "rpe": round(r.uniform(7, 9), 1)})
            exercises.append({"title": title, "template_id": tid, "sets": sets})
        return f"hevy:demo-{d.isoformat()}", start, {"title": f"{split} Day", "end_ts": start + 4000, "exercises": exercises}

    def workouts(self) -> Iterator[tuple[str, int, dict[str, Any]]]:
        for idx, (d, split) in enumerate(_training_days()):
            yield self._workout(d, split, idx)

    def workout_events(self, since_iso: str) -> tuple[list[tuple[str, int, dict[str, Any]]], list[str]]:
        since = datetime.fromisoformat(since_iso.replace("Z", "+00:00")).date()
        updated = [self._workout(d, split, idx) for idx, (d, split) in enumerate(_training_days()) if d >= since - timedelta(days=1)]
        return updated, []

    def templates(self) -> list[dict[str, Any]]:
        return [
            {"id": tid, "title": title, "type": "weight_reps", "primary": primary, "secondary": secondary or None}
            for tid, title, primary, secondary, _, _ in _EXERCISES
        ]

    def body_measurements(self) -> list[tuple[str, str, dict[str, Any]]]:
        d = date.today() - timedelta(days=3)
        return [(f"hevy:{d}", d.isoformat(), {"weight_kg": 81.2, "waist_cm": 84.0})]


class FakeOpenRouterClient:
    def __init__(self, api_key: str) -> None:
        if not api_key.startswith("sk-or-"):
            raise IntegrationError("Der OpenRouter-API-Key hat ein ungültiges Format (sk-or-…).", auth=True)

    def __enter__(self) -> FakeOpenRouterClient:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def close(self) -> None:
        return None

    def validate(self) -> None:
        return None

    def mistral_models(self) -> list[dict[str, Any]]:
        return [
            {
                "id": "mistralai/mistral-medium-3.1",
                "name": "Mistral: Mistral Medium 3.1",
                "created": 1755000000,
                "context_length": 131072,
                "price_in": 0.4,
                "price_out": 2.0,
            },
            {
                "id": "mistralai/mistral-small-3.2-24b-instruct",
                "name": "Mistral: Mistral Small 3.2 24B",
                "created": 1750000000,
                "context_length": 131072,
                "price_in": 0.05,
                "price_out": 0.1,
            },
        ]

    _BRIEF = (
        '{"headline": "Solide erholt – heute ist ein guter Tag für Qualität.", '
        '"status": "Deine HRV liegt im oberen Bereich deiner Baseline und der Ruhepuls ist stabil. '
        'Der Schlaf war etwas kürzer als dein Ziel.", '
        '"recommendation": "Pull-Einheit wie geplant. Schwere Kreuzheber mit 2–3 Wiederholungen Reserve, danach Rudern und Latzug.", '
        '"focus": ["Mindestens 7,5 h Schlaf anpeilen", "Protein ≈ 1,8 g/kg über den Tag verteilen", "Nach dem Training 10 Minuten locker auslaufen"]}'
    )

    def complete(self, model: str, messages: list[dict[str, str]], privacy: Privacy, max_tokens: int = 900) -> str:
        return self._BRIEF

    def stream(self, model: str, messages: list[dict[str, str]], privacy: Privacy, max_tokens: int = 1200) -> Iterator[str]:
        answer = (
            "Gute Frage. Basierend auf deinen letzten zwei Wochen:\n\n"
            "**Erholung:** Deine HRV ist stabil und liegt in deiner Baseline – du verträgst die aktuelle Belastung gut.\n\n"
            "**Empfehlung für diese Woche:**\n"
            "- Behalte die drei Krafteinheiten bei, steigere bei Kniebeugen um 2,5 kg.\n"
            "- Der lange Lauf am Sonntag bleibt locker (Zone 2).\n"
            "- Plane nach dem Beintag einen Ruhetag ein.\n\n"
            "_Hinweis: Das ist keine medizinische Beratung._"
        )
        for word in answer.split(" "):
            time.sleep(0.01)
            yield word + " "
