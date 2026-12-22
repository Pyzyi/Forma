"""Relations between sleep, recovery, stress, training and nutrition.

A fixed list of plausible questions is checked, nothing is searched for: comparing
everything with everything always finds something. Before comparing, slow trends and
the weekly rhythm are removed, the significance accounts for values that resemble
those of the day before, and it is corrected for the number of questions
(Benjamini-Hochberg). A relation is still not a cause, and the texts say so.
Laboratory values and measurements are left out: a few values a year prove nothing.
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ..core.dates import day_start, local_day
from ..db.store import Store
from .analytics import Analytics, workout_metrics
from .nutrition import NutritionService

DAYS = 365
# Days to each side that make up the usual level. Measured on simulated data: with 14,
# a rhythm of a month that two values share passed as a relation; with 7 it does not.
WINDOW = 7
MIN_AROUND = 4
WEEKS = 6  # weeks to each side that make up the usual weekday, so that a new rhythm is learned
MIN_WEEKDAYS = 3
NIGHT_ENDS = 4  # a session that starts before this hour belongs to the evening before
LAGS = 7
FALSE_SHARE = 0.05
MIN_R = 0.15
MIN_PAIRS = 45
MIN_PAIRS_STRENGTH = 30


@dataclass(frozen=True)
class Question:
    key: str
    x: str
    y: str
    lag: int = 0  # 1: y belongs to the following day (or the night in between)

    @property
    def title(self) -> str:
        return f"{_LABEL[self.x]} und {_LABEL[self.y]}"

    @property
    def needed(self) -> int:
        return MIN_PAIRS_STRENGTH if "strength" in (self.x, self.y) else MIN_PAIRS


QUESTIONS = tuple(
    Question(f"{x}-{y}", x, y, lag)
    for x, y, lag in (
        ("sleep_h", "stress", 0),
        ("sleep_h", "strength", 0),
        ("sleep_h", "kcal", 0),
        ("hrv", "strength", 0),
        ("load", "hrv", 1),
        ("load", "resting_hr", 1),
        ("load", "sleep_score", 1),
        ("late", "sleep_score", 1),
        ("late", "resting_hr", 1),
        ("steps", "sleep_score", 1),
        ("stress", "hrv", 1),
        ("stress", "sleep_score", 1),
        ("kcal", "sleep_score", 1),
        ("kcal", "strength", 1),
        ("carbs", "strength", 1),
    )
)

Series = list[float | None]

_LABEL = {
    "sleep_h": "Schlafdauer",
    "sleep_score": "Schlafscore",
    "hrv": "HRV",
    "resting_hr": "Ruhepuls",
    "stress": "Stress",
    "steps": "Schritte",
    "load": "Trainingsbelastung",
    "late": "Uhrzeit des Trainings",
    "strength": "Kraft",
    "kcal": "Gegessene Kalorien",
    "carbs": "Kohlenhydrate",
}
# How days with a high and with a low value are called.
_HIGH_LOW = {
    "sleep_h": ("Nach langen Nächten", "nach kurzen Nächten"),
    "hrv": ("Bei hoher HRV", "bei niedriger HRV"),
    "stress": ("Nach stressigen Tagen", "nach ruhigen Tagen"),
    "steps": ("Nach Tagen mit vielen Schritten", "nach Tagen mit wenigen Schritten"),
    "load": ("Nach Tagen mit mehr Belastung als üblich", "nach Tagen mit weniger Belastung als üblich"),
    "late": ("Nach spätem Training", "nach frühem Training"),
    "kcal": ("Nach Tagen mit viel Essen", "nach Tagen mit wenig Essen"),
    "carbs": ("Nach Tagen mit vielen Kohlenhydraten", "nach Tagen mit wenigen Kohlenhydraten"),
}
_RESULT = {
    "sleep_score": "dein Schlafscore",
    "hrv": "deine HRV in der Nacht",
    "resting_hr": "dein Ruhepuls",
    "stress": "dein Anteil stressiger Stunden",
    "strength": "deine Kraft gegenüber deinem Üblichen",
    "kcal": "deine Kalorienmenge",
}
MIN_STRESS_S = 10 * 3600  # less measured: the watch was not worn
NUTRITION = {"kcal", "carbs"}


def show(key: str, value: float) -> str:
    """A value with its unit, written the German way."""
    if key == "late":
        minutes = round(value * 4) * 15 % (24 * 60)
        return f"{minutes // 60}:{minutes % 60:02d} Uhr"
    digits = 1 if key in ("sleep_h", "strength", "hrv", "resting_hr", "stress", "sleep_score") else 0
    value = round(value, digits) + 0.0  # no negative zero
    out = f"{value:+,.{digits}f}" if key == "strength" else f"{value:,.{digits}f}"
    unit = {"sleep_h": " h", "hrv": " ms", "resting_hr": " bpm", "strength": " %", "stress": " %", "kcal": " kcal", "carbs": " g"}.get(
        key, ""
    )
    return out.replace(",", "_").replace(".", ",").replace("_", ".").replace("-", "−") + unit.replace(" ", "\u00a0")


# -- statistics ------------------------------------------------------------------


def adjust(values: Series) -> Series:
    """Deviation from the surrounding two weeks and from the usual weekday."""
    n = len(values)
    out: Series = [None] * n
    total, count = [0.0], [0]
    for v in values:
        total.append(total[-1] + (v or 0.0))
        count.append(count[-1] + (v is not None))
    for i, v in enumerate(values):
        a, b = max(0, i - WINDOW), min(n, i + WINDOW + 1)
        if v is not None and count[b] - count[a] >= MIN_AROUND:
            out[i] = v - (total[b] - total[a]) / (count[b] - count[a])
    final: Series = [None] * n
    for i, r in enumerate(out):
        same = [v for v in out[max(i % 7, i - 7 * WEEKS) : i + 7 * WEEKS + 1 : 7] if v is not None]
        if r is not None and len(same) >= MIN_WEEKDAYS:
            final[i] = r - statistics.fmean(same)
    return final


def ranks(values: list[float]) -> list[float]:
    order = sorted(range(len(values)), key=values.__getitem__)
    out = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in order[i : j + 1]:
            out[k] = (i + j) / 2
        i = j + 1
    return out


def pearson(a: list[float], b: list[float]) -> float:
    ma, mb = statistics.fmean(a), statistics.fmean(b)
    saa = sum((x - ma) ** 2 for x in a)
    sbb = sum((y - mb) ** 2 for y in b)
    if saa < 1e-12 or sbb < 1e-12:
        return 0.0
    return sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True)) / math.sqrt(saa * sbb)


def _own_echo(days: list[int], values: list[float], lag: int) -> float:
    at = dict(zip(days, values, strict=True))
    pairs = [(v, at[d + lag]) for d, v in at.items() if d + lag in at]
    return pearson([p[0] for p in pairs], [p[1] for p in pairs]) if len(pairs) >= 15 else 0.0


def relation(x: Series, y: Series, lag: int) -> dict[str, Any] | None:
    """Rank correlation of two adjusted series and its p-value."""
    pairs = [(i, a, b) for i, a in enumerate(x) if a is not None and i + lag < len(y) and (b := y[i + lag]) is not None]
    if len(pairs) < 12:
        return None
    days = [p[0] for p in pairs]
    ra, rb = ranks([p[1] for p in pairs]), ranks([p[2] for p in pairs])
    r = pearson(ra, rb)
    # Values that resemble their neighbours count for less than independent ones.
    echo = sum(_own_echo(days, ra, k) * _own_echo(days, rb, k) for k in range(1, LAGS + 1))
    size = min(len(pairs), len(pairs) / max(0.5, 1 + 2 * echo))
    z = math.atanh(max(-0.999, min(0.999, r))) * math.sqrt(max(1.0, size - max(10, 0.08 * size)) / 1.06)  # taken up by weekdays and trend
    return {"pairs": pairs, "r": r, "p": math.erfc(abs(z) / math.sqrt(2))}


def accepted(p_values: dict[str, float]) -> set[str]:
    """Benjamini-Hochberg: at most ``FALSE_SHARE`` of the accepted ones are expected to be chance."""
    order = sorted(p_values, key=p_values.__getitem__)
    last = max((i for i, k in enumerate(order, 1) if p_values[k] <= FALSE_SHARE * i / len(order)), default=0)
    return set(order[:last])


# -- data -------------------------------------------------------------------------


def number(value: Any) -> float | None:
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None


def sleep_s(day: dict[str, Any]) -> float:
    sleep = day.get("sleep")
    return (number(sleep.get("total_s")) or 0.0) if isinstance(sleep, dict) else 0.0


def stressed_share(day: dict[str, Any]) -> float | None:
    """Percent of the waking day under medium or high stress. Not the daily average:
    that includes the calm night, so sleeping longer alone would lower it."""
    parts = [number(day.get(f"stress_{k}_s")) or 0.0 for k in ("rest", "low", "medium", "high")]
    asleep = sleep_s(day)
    if not asleep or sum(parts) < MIN_STRESS_S:
        return None
    return 100 * (parts[2] + parts[3]) / (24 * 3600 - asleep)


class InsightService:
    def __init__(self, store: Store, analytics: Analytics) -> None:
        self.store = store
        self.analytics = analytics
        self.nutrition = NutritionService(store)

    def _series(self, start: date, end: date) -> dict[str, Series]:
        daily = self.store.get_daily_range(start.isoformat(), end.isoformat())
        food = {d: x for d, x in self.nutrition.days(start, end).items() if x["state"] == "ok"}
        days = [(start + timedelta(days=i)).isoformat() for i in range((end - start).days + 1)]
        load, unknown, late, strength = self._training(start, end)

        def col(fn: Callable[[dict[str, Any]], Any]) -> Series:
            return [number(fn(daily.get(d) or {})) for d in days]

        return {
            "sleep_h": col(lambda x: sleep_s(x) / 3600 or None),
            "sleep_score": col(lambda x: (x.get("sleep") or {}).get("score")),
            "hrv": col(lambda x: (x.get("hrv") or {}).get("last_night")),
            "resting_hr": col(lambda x: x.get("resting_hr")),
            "stress": col(stressed_share),
            "steps": col(lambda x: x.get("steps")),
            # A day without training counts as 0; one without data or with training of unknown load does not count.
            "load": [None if d in unknown or (d not in load and d not in daily) else load.get(d, 0.0) for d in days]
            if load
            else [None] * len(days),
            "late": [late.get(d) for d in days],
            "strength": [strength.get(d) for d in days],
            "kcal": [(food.get(d) or {}).get("kcal") for d in days],
            "carbs": [(food.get(d) or {}).get("carbs_g") for d in days],
        }

    def _training(self, start: date, end: date) -> tuple[dict[str, float], set[str], dict[str, float], dict[str, float]]:
        """Per day: load, whether some of it is unknown, hour the last session ended, strength in % of the usual."""
        load: dict[str, float] = defaultdict(float)
        unknown: set[str] = set()
        late: dict[str, float] = {}
        strength: dict[str, list[float]] = defaultdict(list)
        history: dict[str, list[float]] = defaultdict(list)
        # Some weeks more, so that "usual" is known from the first day on.
        acts = self.store.get_activities(day_start(start - timedelta(days=60)), day_start(end + timedelta(days=1)))
        for a in sorted(acts, key=lambda a: a.start_ts):
            began = local_day(a.start_ts)
            day = began.isoformat()
            if a.source == "garmin" and a.payload.get("training_load"):
                load[day] += a.payload["training_load"]
            elif a.source == "garmin" or not a.linked_id:  # a linked Hevy workout is known through Garmin
                unknown.add(day)
            stop = a.payload.get("end_ts") or a.start_ts + (a.payload.get("duration_s") or 0)
            if a.start_ts <= stop < a.start_ts + 6 * 3600:
                start_at, stop_at = datetime.fromtimestamp(a.start_ts), datetime.fromtimestamp(stop)
                evening = began - timedelta(days=1) if start_at.hour < NIGHT_ENDS else began
                hour = 24 * (stop_at.date() - evening).days + stop_at.hour + stop_at.minute / 60
                late[evening.isoformat()] = max(late.get(evening.isoformat(), 0.0), hour)
            if a.source == "hevy":
                for title, best in workout_metrics(a.payload)["best_e1rm"].items():
                    before = history[title][-6:]
                    if len(before) >= 3:
                        strength[day].append((best / statistics.median(before) - 1) * 100)
                    history[title].append(best)
        return dict(load), unknown, late, {d: statistics.fmean(v) for d, v in strength.items()}

    # -- view ----------------------------------------------------------------------
    def relations(self) -> dict[str, Any]:
        end = date.today() - timedelta(days=1)  # today is not finished
        start = end - timedelta(days=DAYS - 1)
        raw = self._series(start, end)
        flat = {k: adjust(v) for k, v in raw.items()}
        found: dict[str, dict[str, Any]] = {}
        waiting = []
        for q in QUESTIONS:
            res = relation(flat[q.x], flat[q.y], q.lag)
            n = len(res["pairs"]) if res else 0
            if res is None or n < q.needed:
                waiting.append({"key": q.key, "title": q.title, "days": n, "needed": q.needed})
            else:
                found[q.key] = res
        sure = accepted({k: v["p"] for k, v in found.items()})
        shown, none = [], []
        for q in QUESTIONS:
            if q.key not in found:
                continue
            res = found[q.key]
            effect = self._effect(res, raw[q.x], raw[q.y], q.lag)
            same_way = (effect["y_high"] - effect["y_low"]) * res["r"] > 0
            if q.key in sure and abs(res["r"]) >= MIN_R and same_way:
                shown.append(self._describe(q, abs(res["r"]), effect))
            else:
                none.append({"key": q.key, "title": q.title, "days": len(res["pairs"])})
        shown.sort(key=lambda s: -s["r"])
        return {"found": shown, "none": none, "waiting": waiting}

    def for_coach(self, with_nutrition: bool) -> list[dict[str, Any]]:
        return [x for x in self.relations()["found"] if with_nutrition or not x["nutrition"]]

    @staticmethod
    def _effect(res: dict[str, Any], x: Series, y: Series, lag: int) -> dict[str, Any]:
        """The third of days with the lowest x compared with the third with the highest."""
        pairs = sorted(res["pairs"], key=lambda p: p[1])
        third = len(pairs) // 3
        low, high = pairs[:third], pairs[-third:]

        def mean(values: Any) -> float:
            return statistics.fmean(v for v in values if v is not None)

        def around(series: Series, at: int, shift: int) -> tuple[float, float]:
            """Adjusted means, moved to the real level so that they read naturally."""
            level = mean(series[p[0] + shift] for p in pairs) - mean(p[at] for p in pairs)
            return level + mean(p[at] for p in low), level + mean(p[at] for p in high)

        x_low, x_high = around(x, 1, 0)
        y_low, y_high = around(y, 2, lag)
        return {"days": len(pairs), "x_low": x_low, "x_high": x_high, "y_low": y_low, "y_high": y_high}

    @staticmethod
    def _describe(q: Question, r: float, e: dict[str, Any]) -> dict[str, Any]:
        high, low = _HIGH_LOW[q.x]
        # The load of a day without training is 0; an average over such days says little.
        x_high, x_low = ("", "") if q.x == "load" else (f" (Ø\u00a0{show(q.x, e['x_high'])})", f" (Ø\u00a0{show(q.x, e['x_low'])})")
        return {
            "key": q.key,
            "title": q.title,
            "result": {
                "strength": "Kraft gegenüber deinem Üblichen",
                "stress": "Anteil der wachen Zeit mit mittlerem oder hohem Stress",
            }.get(q.y, _LABEL[q.y]),
            "text": f"{high}{x_high} lag {_RESULT[q.y]} im Schnitt bei {show(q.y, e['y_high'])}, {low}{x_low} bei {show(q.y, e['y_low'])}.",
            "high": {"label": high + x_high, "value": round(e["y_high"], 2), "shown": show(q.y, e["y_high"])},
            "low": {"label": low[0].upper() + low[1:] + x_low, "value": round(e["y_low"], 2), "shown": show(q.y, e["y_low"])},
            "grade": "stark" if r >= 0.5 else "mittel" if r >= 0.3 else "schwach",
            "r": round(r, 2),
            "days": e["days"],
            "nutrition": bool({q.x, q.y} & NUTRITION),
        }
