"""What was eaten, compared with what was burned and with the body weight.

Two sources: the calories Garmin Connect knows (total only) and the imported
MyFitnessPal export (macronutrients per meal). For a day in both, the import counts.
A food diary is never complete, so every average says how many days it rests on.
"""

from __future__ import annotations

import math
import statistics
from bisect import bisect_left, bisect_right
from datetime import date, timedelta
from itertools import pairwise
from typing import Any

from ..db.store import Store
from .analytics import by_day
from .body import weight_trend
from .nutrition_file import NUTRIENTS
from .profile import ProfileService

KCAL_PER_KG = 7700  # energy in a kilogram of body weight gained or lost
NEED_DAYS = 28
NEED_BEFORE = 14  # days before that show whether the diet changed
NEED_MIN_LOGGED = 14
NEED_MIN_WEIGHINGS = 6
NEED_MIN_SPAN = 18
NEED_MAX_MARGIN = 500
NEED_MAX_CHANGE = 400  # kcal; after a larger change of diet, water hides what fat does
AROUND = timedelta(days=45)  # a day is judged by the user's days around it
PARTIAL, EXCESSIVE = 0.5, 2.5  # shares of the user's own median day
MIN_FOR_MEDIAN = 7
MACROS = ("protein_g", "carbs_g", "fat_g")
RECENT_DAYS = 14

# Protein per kg body weight and day. ISSN position stand 2017 and the
# meta-analysis of Morton et al. 2018; 0.8 g is the general recommendation.
_PROTEIN_BUILD = (1.6, 2.2)
_PROTEIN_SPORT = (1.2, 1.8)
_PROTEIN_HEALTH = (0.8, 1.6)


def protein_range(goals: list[str]) -> tuple[float, float]:
    if {"muscle", "strength", "fat_loss"} & set(goals):
        return _PROTEIN_BUILD
    return _PROTEIN_SPORT if {"endurance", "performance"} & set(goals) else _PROTEIN_HEALTH


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def slope(points: list[tuple[int, float]]) -> tuple[float, float]:
    """Least squares: change per day and the half width of its 95 % interval.

    Body water carries over from one weighing to the next, so neighbouring
    deviations are alike; they count for less than independent ones."""
    n = len(points)
    mx, my = sum(x for x, _ in points) / n, sum(y for _, y in points) / n
    sxx = sum((x - mx) ** 2 for x, _ in points)
    b = sum((x - mx) * (y - my) for x, y in points) / sxx
    rest = [y - my - b * (x - mx) for x, y in points]
    total = sum(e * e for e in rest)
    echo = sum(e * f for e, f in pairwise(rest)) / total if total else 0.0
    echo = min(0.8, max(0.0, echo + 4 / n))
    df, z = n - 2, 1.96
    t = z + (z**3 + z) / (4 * df) + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df * df)
    return b, t * math.sqrt(total / df / sxx * (1 + echo) / (1 - echo))


class NutritionService:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.profile = ProfileService(store)

    # -- days ------------------------------------------------------------------
    def days(self, start: date, end: date) -> dict[str, dict[str, Any]]:
        """Logged days with ``state``: ok, partial, excessive or open (today)."""
        a, b = (start - AROUND).isoformat(), (end + AROUND).isoformat()
        out: dict[str, dict[str, Any]] = {}
        for day, x in self.store.get_daily_range(a, b).items():
            if x.get("calories_eaten"):
                out[day] = {"kcal": x["calories_eaten"], "source": "garmin"}
        for day, x in self.store.get_nutrition_range(a, b).items():
            out[day] = x | {"source": "import"}
            if not any(x.get(k) for k in MACROS):  # calories only: unknown, not zero
                out[day] |= dict.fromkeys((*MACROS, "fiber_g", "sugar_g"))
        today = date.today().isoformat()
        closed = sorted(d for d in out if d < today)
        amounts = [out[d]["kcal"] for d in closed]
        shown = {d: x for d, x in sorted(out.items()) if start.isoformat() <= d <= end.isoformat()}
        for day, x in shown.items():
            at = date.fromisoformat(day)
            near = amounts[bisect_left(closed, (at - AROUND).isoformat()) : bisect_right(closed, (at + AROUND).isoformat())]
            share = x["kcal"] / statistics.median(near) if len(near) >= MIN_FOR_MEDIAN else 1
            x["state"] = "open" if day >= today else "partial" if share < PARTIAL else "excessive" if share > EXCESSIVE else "ok"
        return shown

    def _weights(self, start: date, end: date) -> list[tuple[str, float]]:
        rows = by_day(self.store.get_body_range(start.isoformat(), end.isoformat()))
        return sorted((d, float(r["weight_kg"])) for d, r in rows.items() if r.get("weight_kg"))

    # -- averages --------------------------------------------------------------
    def average(self, days: dict[str, dict[str, Any]], length: int, weight: float | None) -> dict[str, Any]:
        """Mean of the complete days among the last ``length`` before today."""
        today = date.today()
        start, end = (today - timedelta(days=length)).isoformat(), today.isoformat()
        span = {d: x for d, x in days.items() if start <= d < end}
        good = {d: x for d, x in span.items() if x["state"] == "ok"}
        burned = {d: v for d, x in self.store.get_daily_range(start, end).items() if (v := x.get("calories_total"))}
        both = [d for d in good if d in burned]
        if 2 * len(both) < len(good):  # too few to compare what was eaten with
            both = []
        out: dict[str, Any] = {
            "days": len(good),
            "of": length,
            "left_out": len(span) - len(good),
            "burned": _mean([burned[d] for d in both]),
            "burned_days": len(both),
            "balance": _mean([good[d]["kcal"] - burned[d] for d in both]),
        }
        out |= {k: _mean([x[k] for x in good.values() if x.get(k) is not None]) for k in NUTRIENTS}
        out["macro_days"] = sum(1 for x in good.values() if x.get("protein_g") is not None)
        out = {k: round(v) if isinstance(v, float) else v for k, v in out.items()}
        out["protein_per_kg"] = round(out["protein_g"] / weight, 1) if weight and out["protein_g"] is not None else None
        return out

    # -- real need ---------------------------------------------------------------
    def need(self, days: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """Calories per day at which the weight would stay the same: what was
        eaten minus what went into (or came out of) the body."""
        today = date.today()
        start = today - timedelta(days=NEED_DAYS)
        eaten_on = {d: x["kcal"] for d, x in days.items() if d < today.isoformat() and x["state"] == "ok"}
        window = {d: v for d, v in eaten_on.items() if d >= start.isoformat()}
        logged = list(window.values())
        # Only weighings of the time that was logged: what was eaten before is unknown.
        weights = [
            ((date.fromisoformat(d) - start).days, w) for d, w in self._weights(start, today) if window and min(window) <= d <= max(window)
        ]
        out: dict[str, Any] = {
            "value": None,
            "logged": len(logged),
            "logged_needed": NEED_MIN_LOGGED,
            "weighings": len(weights),
            "weighings_needed": NEED_MIN_WEIGHINGS,
            "reason": None,
        }
        if len(logged) < NEED_MIN_LOGGED:
            return out | {"reason": "logged"}
        if len(weights) < NEED_MIN_WEIGHINGS or weights[-1][0] - weights[0][0] < NEED_MIN_SPAN:
            return out | {"reason": "weighings"}
        before = (start - timedelta(days=NEED_BEFORE)).isoformat()
        middle = (start + timedelta(days=NEED_DAYS // 2)).isoformat()
        phases = (
            [v for d, v in eaten_on.items() if before <= d < start.isoformat()],
            [v for d, v in window.items() if d < middle],
            [v for d, v in window.items() if d >= middle],
        )
        levels = [sum(p) / len(p) for p in phases if len(p) >= 5]
        if max(levels) - min(levels) > NEED_MAX_CHANGE:
            return out | {"reason": "changing"}
        per_day, error = slope(weights)
        # Days without entries are guessed from the others; that adds uncertainty.
        missing = max(0.0, 1 - len(logged) / NEED_DAYS)
        intake_error = 2 * statistics.stdev(logged) / math.sqrt(len(logged)) * math.sqrt(missing)
        margin = math.hypot(error * KCAL_PER_KG, intake_error)
        eaten = sum(logged) / len(logged)
        value = eaten - per_day * KCAL_PER_KG
        if margin > NEED_MAX_MARGIN or not 1000 <= value <= 7000:
            return out | {"reason": "noisy"}
        return out | {
            "value": round(value / 10) * 10,
            "margin": max(100, math.ceil(margin / 50) * 50),
            "eaten": round(eaten),
            "kg_week": round(per_day * 7, 2),
        }

    # -- views -------------------------------------------------------------------
    def ever(self) -> bool:
        """Any logged day at all, however old."""
        daily = self.store.get_daily_range("1900-01-01", "2999-12-31")
        return self.store.nutrition_span() is not None or any(x.get("calories_eaten") for x in daily.values())

    def has_data(self) -> bool:
        today = date.today()
        recent = self.store.get_daily_range((today - timedelta(days=RECENT_DAYS)).isoformat(), today.isoformat())
        return self.store.nutrition_span() is not None or any(x.get("calories_eaten") for x in recent.values())

    def overview(self, length: int) -> dict[str, Any]:
        today = date.today()
        start = today - timedelta(days=length - 1)
        days = self.days(min(start, today - timedelta(days=NEED_DAYS + NEED_BEFORE)), today)
        daily = self.store.get_daily_range(start.isoformat(), today.isoformat())
        trend = weight_trend(self._weights(today - timedelta(days=90), today))
        profile = self.profile.values()
        weight = trend[-1][1] if trend else profile.get("weight_kg")
        low, high = protein_range(profile.get("goals") or [])
        labels = [(start + timedelta(days=i)).isoformat() for i in range(length)]
        shown = [days.get(d, {}) for d in labels]
        now = days.get(today.isoformat(), {})
        current = daily.get(today.isoformat(), {})
        return {
            "has_data": bool(days) or self.ever(),
            "days": labels,
            "eaten": [x.get("kcal") for x in shown],
            "states": [x.get("state") for x in shown],
            "burned": [daily.get(d, {}).get("calories_total") for d in labels],
            "protein": [x.get("protein_g") if x.get("state") == "ok" else None for x in shown],
            "today": {"kcal": now.get("kcal"), "goal": current.get("calories_goal") or None, "burned": current.get("calories_total")},
            "week": self.average(days, 7, weight),
            "month": self.average(days, 28, weight),
            "need": self.need(days),
            "weight_kg": round(weight, 1) if weight else None,
            "protein_range": {"low": low, "high": high},
            "recent": [
                {"day": d, **{k: x.get(k) for k in (*NUTRIENTS, "source", "state")}, "meals": x.get("meals", [])}
                for d, x in sorted(days.items(), reverse=True)[:RECENT_DAYS]
                if d >= (today - timedelta(days=NEED_DAYS)).isoformat()
            ],
            "imported": self.store.nutrition_span(),
        }
