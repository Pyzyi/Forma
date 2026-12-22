"""Body measurements: own entries, weight trend and change over time.

Every number keeps its source. Body fat is shown per method and never averaged:
a scale, a tape measure and a DEXA scan differ by several percentage points.
"""

from __future__ import annotations

import math
import secrets
import time
from datetime import date, timedelta
from typing import Any

from ..db.store import Store
from .analytics import by_day
from .profile import ProfileService

GIRTHS = (
    "neck_cm", "shoulder_cm", "chest_cm", "waist_cm", "abdomen_cm", "hips_cm",
    "left_arm_cm", "right_arm_cm", "left_forearm_cm", "right_forearm_cm",
    "left_thigh_cm", "right_thigh_cm", "left_calf_cm", "right_calf_cm",
)  # fmt: skip
# Plausible limits of everything that can be entered by hand.
LIMITS: dict[str, tuple[float, float]] = {
    "weight_kg": (20, 400),
    "fat_percent": (2, 70),
    "muscle_mass_kg": (5, 200),
    "systolic": (60, 280),
    "diastolic": (30, 180),
    "pulse": (25, 220),
    **dict.fromkeys(GIRTHS, (10.0, 250.0)),
}
SYNCED_ONLY = ("lean_mass_kg", "water_percent", "visceral_fat")
FAT_METHODS = ("scale", "caliper", "dexa")
TREND_DAYS = 7.0  # time constant of the smoothed weight
COMPARE_DAYS = 60
RATE_CURRENT_DAYS = 10  # without a recent weighing there is no current rate
GIRTH_EVERY = timedelta(days=14)
FAT_CURRENT = timedelta(days=120)
MAX_ENTRIES = 5000


class BodyError(ValueError):
    pass


def weight_trend(points: list[tuple[str, float]]) -> list[tuple[str, float]]:
    """Exponentially smoothed, independent of how often one steps on the scale."""
    out: list[tuple[str, float]] = []
    prev_day, trend = None, 0.0
    for day, value in points:
        d = date.fromisoformat(day)
        trend = value if prev_day is None else trend + (value - trend) * (1 - math.exp(-(d - prev_day).days / TREND_DAYS))
        prev_day = d
        out.append((day, round(trend, 2)))
    return out


def weekly_rate(points: list[tuple[str, float]], today: date) -> float | None:
    """kg per week by linear regression over the last 28 days."""
    start = today - timedelta(days=28)
    xy = [((d - start).days, v) for day, v in points if (d := date.fromisoformat(day)) >= start]
    if len(xy) < 4 or xy[-1][0] - xy[0][0] < 14 or xy[-1][0] < 28 - RATE_CURRENT_DAYS:
        return None
    mx, my = sum(x for x, _ in xy) / len(xy), sum(y for _, y in xy) / len(xy)
    return round(sum((x - mx) * (y - my) for x, y in xy) / sum((x - mx) ** 2 for x, _ in xy) * 7, 2)


def tape_fat(m: dict[str, Any], sex: str | None, height_cm: float | None) -> float | None:
    """US Navy circumference method (Hodgdon and Beckett). An estimate, typically ±3–4 points."""
    neck, height = m.get("neck_cm"), height_cm
    if not neck or not height:
        return None
    if sex == "male":
        girth = (m.get("abdomen_cm") or m.get("waist_cm") or 0) - neck  # measured at the navel
        a, b, c = 1.0324, 0.19077, 0.15456
    elif sex == "female" and m.get("waist_cm") and m.get("hips_cm"):
        girth = m["waist_cm"] + m["hips_cm"] - neck
        a, b, c = 1.29579, 0.35004, 0.22100
    else:
        return None
    if girth <= 0:
        return None
    density = a - b * math.log10(girth) + c * math.log10(height)
    if density <= 0:
        return None
    fat = 495 / density - 450
    return round(fat, 1) if 2 <= fat <= 70 else None


class BodyService:
    def __init__(self, store: Store) -> None:
        self.store = store
        self.profile = ProfileService(store)

    # -- own entries ---------------------------------------------------------
    def save(self, entry_id: str | None, day: date, values: dict[str, float], fat_method: str | None, note: str | None) -> str:
        if not values:
            raise BodyError("Trage mindestens einen Wert ein.")
        if day > date.today() + timedelta(days=1):  # the phone may be a time zone ahead
            raise BodyError("Das Datum liegt in der Zukunft.")
        if day < date(1950, 1, 1):
            raise BodyError("Das Datum liegt zu weit zurück.")
        for key, value in values.items():
            lo, hi = LIMITS[key]
            if not lo <= value <= hi:
                raise BodyError(f"Ein Wert liegt außerhalb des möglichen Bereichs ({lo:g}–{hi:g}).")
        if ("systolic" in values) != ("diastolic" in values):
            raise BodyError("Zum Blutdruck gehören beide Werte.")
        if "systolic" in values and values["systolic"] <= values["diastolic"]:
            raise BodyError("Der obere Blutdruckwert muss größer sein als der untere.")
        payload: dict[str, Any] = {k: round(v, 1) for k, v in values.items()}
        if "fat_percent" in values:
            payload["fat_method"] = fat_method or "scale"
        if note:
            payload["note"] = note
        if entry_id is None:
            # Starts with the time in ms: of two entries for one day the later one counts.
            entry_id = f"manual:{time.time_ns() // 1_000_000:011x}{secrets.token_hex(3)[:5]}"
        self.store.upsert_body(entry_id, day.isoformat(), "manual", payload)
        return entry_id

    # -- view ------------------------------------------------------------------
    def overview(self, days: int) -> dict[str, Any]:
        today = date.today()
        rows = self.store.get_body_range("1900-01-01", "2999-12-31")
        merged = by_day(rows)
        self._average_pressure(rows, merged)
        series: dict[str, list[tuple[str, float]]] = {}
        for day, record in merged.items():
            for key in (*LIMITS, *SYNCED_ONLY):
                if key != "fat_percent" and record.get(key) is not None:
                    series.setdefault(key, []).append((day, record[key]))
        source = {(r["day"], k): r["source"] for r in rows for k in (*LIMITS, *SYNCED_ONLY) if r.get(k) is not None}
        trend = weight_trend(series.get("weight_kg", []))
        profile = self.profile.values()
        fat = self._fat(rows, merged, profile.get("sex"), profile.get("height_cm"))
        start = (today - timedelta(days=days - 1)).isoformat()
        latest = {}
        for key, points in series.items():
            basis = trend if key == "weight_kg" else points
            latest[key] = self._latest(points, basis) | {"source": source.get((points[-1][0], key))}
        girth_days = [p[-1][0] for k, p in series.items() if k in GIRTHS]
        return {
            "start": start,
            "end": max([today.isoformat(), *merged]),  # the phone may be a day ahead
            "series": {k: p for k, all_points in series.items() if (p := [x for x in all_points if x[0] >= start])},
            "trend": [x for x in trend if x[0] >= start],
            "rate_kg_week": weekly_rate(series.get("weight_kg", []), today),
            "latest": latest,
            "fat": [
                {"method": method, "day": points[-1][0], "value": points[-1][1], "points": [x for x in points if x[0] >= start]}
                for method, points in fat.items()
            ],
            "fat_range": self._fat_range(fat, today),
            "next_girth": (date.fromisoformat(max(girth_days)) + GIRTH_EVERY).isoformat() if girth_days else None,
            "entries": [{k: v for k, v in r.items() if k != "source"} for r in reversed(rows) if r["source"] == "manual"],
        }

    @staticmethod
    def _average_pressure(rows: list[dict[str, Any]], merged: dict[str, dict[str, Any]]) -> None:
        """Blood pressure is often taken several times a day: the mean counts."""
        readings: dict[str, list[dict[str, Any]]] = {}
        for r in rows:
            if r.get("systolic") is not None or r.get("pulse") is not None:
                readings.setdefault(r["day"], []).append(r)
        for day, items in readings.items():
            for key in ("systolic", "diastolic", "pulse"):
                if values := [i[key] for i in items if i.get(key) is not None]:
                    merged[day][key] = float(round(sum(values) / len(values)))

    @staticmethod
    def _latest(points: list[tuple[str, float]], basis: list[tuple[str, float]]) -> dict[str, Any]:
        """Newest value and its change since the oldest one of the last 60 days."""
        day, value = points[-1]
        earliest = (date.fromisoformat(day) - timedelta(days=COMPARE_DAYS)).isoformat()
        since, first = next(x for x in basis if x[0] >= earliest)
        out: dict[str, Any] = {"day": day, "value": value, "delta": None, "since": None}
        if since < day:
            out |= {"delta": round(basis[-1][1] - first, 1), "since": since}
        return out

    @staticmethod
    def _fat(
        rows: list[dict[str, Any]], merged: dict[str, dict[str, Any]], sex: str | None, height: float | None
    ) -> dict[str, list[tuple[str, float]]]:
        found: dict[str, dict[str, float]] = {}
        for r in rows:
            if r.get("fat_percent") is not None:
                found.setdefault(r.get("fat_method") or "scale", {})[r["day"]] = r["fat_percent"]
        for day, record in merged.items():
            if (value := tape_fat(record, sex, height)) is not None:
                found.setdefault("tape", {})[day] = value
        return {m: sorted(found[m].items()) for m in ("dexa", "caliper", "tape", "scale") if m in found}

    @staticmethod
    def _fat_range(fat: dict[str, list[tuple[str, float]]], today: date) -> dict[str, Any] | None:
        oldest = (today - FAT_CURRENT).isoformat()
        values = {m: p[-1][1] for m, p in fat.items() if p[-1][0] >= oldest}
        return {"low": min(values.values()), "high": max(values.values()), "methods": list(values)} if values else None
