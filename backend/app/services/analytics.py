"""Derived metrics: recovery, training load and strength progression.

All formulas are deliberately simple and transparent so the user (and the
coach) can understand every number:

* Recovery (0–100): HRV and resting HR compared to the personal 30-day
  baseline (z-scores), plus sleep quality. Missing inputs are re-weighted.
* Load: Garmin training load per day; acute (7 d) vs. chronic (28 d) ratio.
* Strength: tonnage, hard sets per muscle group, estimated 1RM (Epley).
"""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from datetime import date, datetime, timedelta
from itertools import pairwise
from typing import Any

from ..core.dates import day_start, local_day
from ..db.store import Activity, Store
from ..integrations.garmin import STRENGTH_TYPES
from .profile import ProfileService

WORK_SET_TYPES = {"normal", "failure", "dropset"}
BASELINE_DAYS = 30
MIN_BASELINE = 7

CARDIO_LABELS = {
    "running": "Laufen",
    "trail_running": "Trailrun",
    "treadmill_running": "Laufband",
    "cycling": "Radfahren",
    "indoor_cycling": "Indoor-Cycling",
    "road_biking": "Rennrad",
    "mountain_biking": "Mountainbike",
    "swimming": "Schwimmen",
    "lap_swimming": "Schwimmen",
    "open_water_swimming": "Freiwasser",
    "walking": "Gehen",
    "hiking": "Wandern",
    "strength_training": "Krafttraining",
    "hiit": "HIIT",
    "yoga": "Yoga",
    "rowing": "Rudern",
    "indoor_rowing": "Rudergerät",
    "elliptical": "Crosstrainer",
}


def _minute_of(moment: datetime, day: date) -> int:
    return (moment.date() - day).days * 1440 + moment.hour * 60 + moment.minute


def _thin(points: list[list[int]], step: int) -> list[list[int]]:
    """Average per ``step`` minutes – enough for a small preview."""
    buckets: dict[int, list[int]] = defaultdict(list)
    for minute, value in points:
        buckets[minute // step].append(value)
    return [[b * step + step // 2, round(statistics.fmean(v))] for b, v in sorted(buckets.items())]


def minutes_in_zones(points: list[list[int]], max_hr: float) -> list[int]:
    """Minutes in the five zones 50–60–70–80–90–100 % of the maximum heart rate.

    A reading counts until the next one, at most five minutes (gaps: watch off).
    """
    zones = [0.0] * 5
    for i, (minute, bpm) in enumerate(points):
        length = min(5, points[i + 1][0] - minute) if i + 1 < len(points) else 0
        share = bpm / max_hr
        if share >= 0.5:
            zones[min(4, int(share * 10 + 1e-9) - 5)] += length
    return [round(z) for z in zones]


def _closed(notes: list[list[int]], total: int | None, *, over: bool) -> list[list[int]]:
    """A past day ends with its final total, whenever the last sync was."""
    if over and notes and total is not None and total >= notes[-1][1] and notes[-1][0] < 1440:
        return [*notes, [1440, total]]
    return notes


def steps_per_hour(snapshots: list[list[int]]) -> list[int | None]:
    """Steps per hour from the totals noted at each sync.

    Between two syncs the steps are spread evenly. Hours before the first or
    after the last note stay None (unknown), except that the count starts at 0
    at midnight if the first note is from the first hour.
    """
    if not snapshots:
        return [None] * 24
    points = [[0, 0], *snapshots] if snapshots[0][0] < 60 else snapshots
    hours: list[float | None] = [None] * 24
    for (m0, s0), (m1, s1) in pairwise(points):
        if m1 <= m0:
            continue
        rate = max(0, s1 - s0) / (m1 - m0)
        for h in range(m0 // 60, min(23, (m1 - 1) // 60) + 1):
            overlap = min(m1, (h + 1) * 60) - max(m0, h * 60)
            hours[h] = (hours[h] or 0) + rate * overlap
    return [None if h is None else round(h) for h in hours]


def clamp(v: float, lo: float = 0, hi: float = 100) -> float:
    return max(lo, min(hi, v))


def _z(value: float, history: list[float]) -> float | None:
    if len(history) < MIN_BASELINE:
        return None
    mean = statistics.fmean(history)
    sd = math.sqrt(statistics.fmean((x - mean) ** 2 for x in history)) or 1.0  # pstdev is exact, but far slower
    return (value - mean) / max(sd, mean * 0.03)


def recovery_score(day: dict[str, Any], history: list[dict[str, Any]], sleep_goal_h: float) -> dict[str, Any] | None:
    """Score for one day given the previous days (oldest first)."""
    comps: dict[str, float] = {}
    weights = {"hrv": 0.45, "rhr": 0.2, "sleep": 0.35}

    hrv = (day.get("hrv") or {}).get("last_night")
    if hrv is not None:
        z = _z(hrv, [h["hrv"]["last_night"] for h in history if (h.get("hrv") or {}).get("last_night") is not None])
        if z is not None:
            comps["hrv"] = clamp(60 + 20 * z)

    rhr = day.get("resting_hr")
    if rhr is not None:
        z = _z(rhr, [h["resting_hr"] for h in history if h.get("resting_hr") is not None])
        if z is not None:
            comps["rhr"] = clamp(60 - 20 * z)

    sleep = day.get("sleep") or {}
    if sleep.get("score") is not None:
        comps["sleep"] = float(sleep["score"])
    elif sleep.get("total_s"):
        comps["sleep"] = clamp(sleep["total_s"] / 3600 / sleep_goal_h * 85)

    if not comps:
        return None
    total_w = sum(weights[k] for k in comps)
    score = sum(comps[k] * weights[k] for k in comps) / total_w
    return {"score": round(score), "components": {k: round(v) for k, v in comps.items()}, "zone": zone(score)}


def zone(score: float) -> str:
    return "high" if score >= 67 else "medium" if score >= 34 else "low"


def e1rm(weight: float | None, reps: int | None) -> float | None:
    if not weight or not reps or reps <= 0 or reps > 12:
        return None
    return round(weight * (1 + reps / 30) if reps > 1 else weight, 1)


CHRONIC_DAYS = 28
MIN_LOAD_HISTORY_DAYS = 14


def _day_of(ts: int) -> str:
    return local_day(ts).isoformat()


def workout_metrics(payload: dict[str, Any]) -> dict[str, Any]:
    tonnage = 0.0
    sets = 0
    best: dict[str, float] = {}
    for ex in payload.get("exercises", []):
        for s in ex.get("sets", []):
            if s.get("type", "normal") not in WORK_SET_TYPES:
                continue
            sets += 1
            if s.get("weight_kg") and s.get("reps"):
                tonnage += s["weight_kg"] * s["reps"]
            est = e1rm(s.get("weight_kg"), s.get("reps"))
            if est and est > best.get(ex["title"], 0):
                best[ex["title"]] = est
    return {"tonnage_kg": round(tonnage), "work_sets": sets, "exercise_count": len(payload.get("exercises", [])), "best_e1rm": best}


def by_day(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Measurements of one day as one record; per value the last one counts
    (rows are ordered garmin, hevy, manual), so an own entry of the waist does
    not hide the scale's weight."""
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        day = out.setdefault(r["day"], {})
        day.update({k: v for k, v in r.items() if v is not None})
    return out


def entered_at(entry_id: str) -> int:
    """Own entries carry the time they were made in the first 11 digits of their id (see body.py)."""
    return int(entry_id.removeprefix("manual:")[:11], 16) // 1000


class Analytics:
    def __init__(self, store: Store) -> None:
        self.store = store

    # -- helpers -----------------------------------------------------------
    def _daily(self, start: date, end: date) -> dict[str, dict[str, Any]]:
        return self.store.get_daily_range(start.isoformat(), end.isoformat())

    def latest_body(self) -> dict[str, Any] | None:
        """Newest weight and newest body fat, each with its own source.

        ``own`` holds when the user last entered each of them as a measurement:
        such an entry replaces an older value typed into the profile."""
        today = date.today()
        rows = self.store.get_body_range((today - timedelta(days=365)).isoformat(), today.isoformat())
        if not all(any(r.get(k) is not None for r in rows) for k in ("weight_kg", "fat_percent")):
            # Own entries never expire, however old they are.
            older = self.store.get_body_range("1900-01-01", (today - timedelta(days=366)).isoformat())
            rows = [r for r in older if r["source"] == "manual"] + rows
        out: dict[str, Any] = {"own": {}}
        for key, source in (("weight_kg", "source"), ("fat_percent", "fat_source")):
            found = [r for r in rows if r.get(key) is not None]
            if found:
                out |= {key: found[-1][key], source: found[-1]["source"]}
            if own := [r for r in found if r["source"] == "manual"]:
                out["own"][key] = (own[-1]["day"], entered_at(own[-1]["id"]))
        return out if "weight_kg" in out or "fat_percent" in out else None

    def _sleep_goal(self) -> float:
        rows = self.store.get_profile()
        manual = rows.get("manual:sleep_goal_h")
        return float(manual.value) if manual else 8.0

    def _latest_vo2max(self, daily: dict[str, dict[str, Any]], day: date) -> float | None:
        """A manual value wins (as everywhere), then the latest device estimate, then the synced profile value."""
        rows = self.store.get_profile()
        field = rows.get("manual:vo2max")
        if field is None:
            for d in sorted(daily, reverse=True):
                if d <= day.isoformat() and isinstance(daily[d].get("vo2max"), (int, float)):
                    return float(daily[d]["vo2max"])
            field = rows.get("sync:vo2max")
        return float(field.value) if field and isinstance(field.value, (int, float)) else None

    def recovery_series(self, start: date, end: date) -> dict[str, dict[str, Any]]:
        daily = self._daily(start - timedelta(days=BASELINE_DAYS), end)
        days = sorted(daily)
        goal = self._sleep_goal()
        out = {}
        for i, d in enumerate(days):
            if d < start.isoformat():
                continue
            history = [daily[x] for x in days[max(0, i - BASELINE_DAYS) : i]]
            score = recovery_score(daily[d], history, goal)
            if score:
                out[d] = score
        return out

    def _load_by_day(self, start: date, end: date) -> dict[str, float]:
        acts = self.store.get_activities(self._ts(start), self._ts(end + timedelta(days=1)), "garmin")
        load: dict[str, float] = defaultdict(float)
        for a in acts:
            if a.payload.get("training_load"):
                load[_day_of(a.start_ts)] += a.payload["training_load"]
        return load

    @staticmethod
    def _ts(d: date) -> int:
        return day_start(d)

    def load_summary(self, end: date) -> dict[str, Any]:
        start = end - timedelta(days=CHRONIC_DAYS - 1)
        load = self._load_by_day(start, end)
        acute = sum(v for k, v in load.items() if k > (end - timedelta(days=7)).isoformat())
        # Chronic load = weekly average over the days actually covered by data, so a
        # short history (new watch, after an erase) does not inflate the ratio.
        seen = [*self._daily(start, end), *load]
        covered = (end - date.fromisoformat(min(seen))).days + 1 if seen else 0
        chronic = sum(load.values()) * 7 / covered if covered else 0.0
        ratio = round(acute / chronic, 2) if chronic > 0 and covered >= MIN_LOAD_HISTORY_DAYS else None
        if ratio is None:
            state = "unknown"
        elif ratio < 0.8:
            state = "detraining"
        elif ratio <= 1.3:
            state = "optimal"
        elif ratio <= 1.5:
            state = "high"
        else:
            state = "very_high"
        return {
            "acute": round(acute),
            "chronic": round(chronic),
            "ratio": ratio,
            "state": state,
            "today": round(load.get(end.isoformat(), 0)),
        }

    # -- views -------------------------------------------------------------
    def today(self, day: date | None = None) -> dict[str, Any]:
        day = day or date.today()
        daily = self._daily(day - timedelta(days=13), day)
        current = daily.get(day.isoformat()) or {}
        recovery = self.recovery_series(day - timedelta(days=13), day)
        week_start = day - timedelta(days=6)
        week = [daily.get((week_start + timedelta(days=i)).isoformat()) or {} for i in range(7)]
        intensity = sum((d.get("intensity_min_moderate") or 0) + 2 * (d.get("intensity_min_vigorous") or 0) for d in week)
        series_days = [(day - timedelta(days=13 - i)).isoformat() for i in range(14)]

        def series(fn: Any) -> list[float | None]:
            return [fn(daily.get(d) or {}) for d in series_days]

        sessions = self.sessions(day - timedelta(days=13), day)[:4]
        return {
            "date": day.isoformat(),
            "recovery": recovery.get(day.isoformat()),
            "recovery_series": [(recovery.get(d) or {}).get("score") for d in series_days],
            "vo2max": self._latest_vo2max(daily, day),
            "load": self.load_summary(day),
            "sleep": current.get("sleep"),
            "sleep_goal_h": self._sleep_goal(),
            "hrv": current.get("hrv"),
            "resting_hr": current.get("resting_hr"),
            "steps": current.get("steps"),
            "step_goal": current.get("step_goal"),
            "calories_total": current.get("calories_total"),
            "calories_active": current.get("calories_active"),
            "calories_eaten": current.get("calories_eaten") or None,
            "calories_goal": current.get("calories_goal") or None,
            "stress_avg": current.get("stress_avg"),
            "body_battery": {k: current.get(f"body_battery_{k}") for k in ("high", "low", "latest", "charged", "drained")},
            "spo2_avg": current.get("spo2_avg"),
            "respiration_avg": current.get("respiration_avg"),
            "intensity_minutes_week": intensity,
            "series_days": series_days,
            "series": {
                "hrv": series(lambda d: (d.get("hrv") or {}).get("last_night")),
                "resting_hr": series(lambda d: d.get("resting_hr")),
                "sleep_h": series(lambda d: round((d.get("sleep") or {}).get("total_s", 0) / 3600, 2) or None),
                "steps": series(lambda d: d.get("steps")),
                "stress": series(lambda d: d.get("stress_avg")),
            },
            "recent_sessions": sessions,
            "has_data": bool(daily),
            "course": self._course_preview(day),
        }

    # -- one day -------------------------------------------------------------
    def _course_preview(self, day: date) -> dict[str, Any]:
        """Heart rate and Body Battery of today in ten-minute steps for the tiles."""
        course = self.store.get_intraday(day.isoformat())
        hr = course.get("hr") or []
        return {
            "hr": _thin(hr, 10),
            "bb": _thin(course.get("bb") or [], 10),
            "hr_latest": hr[-1] if hr else None,
            "bands": self._bands(day),
        }

    def _bands(self, day: date, sleep: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Sleep and workouts as [start, end] minutes of ``day``."""
        if sleep is None:
            sleep = (self._daily(day, day).get(day.isoformat()) or {}).get("sleep") or {}
        bands = []
        if sleep.get("start") and sleep.get("end"):
            try:
                start, end = (_minute_of(datetime.fromisoformat(sleep[k]), day) for k in ("start", "end"))
            except ValueError:  # stored by an older version
                start = end = 0
            if start < end and end > 0:
                bands.append({"kind": "sleep", "title": "Schlaf", "start": start, "end": min(end, 1440)})
        for s in reversed(self.sessions(day, day)):
            start = _minute_of(datetime.fromtimestamp(s["start_ts"]), day)
            end = start + round((s.get("duration_s") or 0) / 60)
            bands.append({"kind": s["kind"], "title": s["title"], "id": s["id"], "start": start, "end": min(end, 1440)})
        return bands

    def day(self, day: date) -> dict[str, Any]:
        iso = day.isoformat()
        d = self._daily(day, day).get(iso) or {}
        course = self.store.get_intraday(iso)
        hr = course.get("hr") or []
        week = self._daily(day - timedelta(days=7), day - timedelta(days=1)).values()
        resting = [x["resting_hr"] for x in week if x.get("resting_hr")]
        max_hr = ProfileService(self.store).values().get("max_hr")
        return {
            "date": iso,
            "summary": {k: v for k, v in d.items() if k not in ("sleep", "hrv", "measured_until")},
            "sleep": d.get("sleep"),
            "sleep_goal_h": self._sleep_goal(),
            "hrv": d.get("hrv"),
            "recovery": self.recovery_series(day, day).get(iso),
            "course": {
                "hr": hr,
                "bb": course.get("bb") or [],
                "hrv": course.get("hrv") or [],
                "steps_hourly": steps_per_hour(_closed(course.get("steps") or [], d.get("steps"), over=day < date.today())),
            },
            "events": course.get("events") or [],
            "bands": self._bands(day, d.get("sleep") or {}),
            "hr_stats": {"min": min(v for _, v in hr), "max": max(v for _, v in hr), "latest": hr[-1]} if hr else None,
            "resting_hr_week": round(statistics.fmean(resting), 1) if resting else None,
            "zones": {"max_hr": max_hr, "minutes": minutes_in_zones(hr, max_hr)} if hr and max_hr else None,
        }

    def trends(self, days: int) -> dict[str, Any]:
        end = date.today()
        start = end - timedelta(days=days - 1)
        daily = self._daily(start, end)
        recovery = self.recovery_series(start, end)
        load = self._load_by_day(start, end)
        body = by_day(self.store.get_body_range(start.isoformat(), end.isoformat()))
        labels = [(start + timedelta(days=i)).isoformat() for i in range(days)]

        def col(fn: Any) -> list[Any]:
            return [fn(daily.get(d) or {}) for d in labels]

        return {
            "days": labels,
            "recovery": [(recovery.get(d) or {}).get("score") for d in labels],
            "hrv": col(lambda d: (d.get("hrv") or {}).get("last_night")),
            "resting_hr": col(lambda d: d.get("resting_hr")),
            "sleep_h": col(lambda d: round(d["sleep"]["total_s"] / 3600, 2) if (d.get("sleep") or {}).get("total_s") else None),
            "sleep_score": col(lambda d: (d.get("sleep") or {}).get("score")),
            "steps": col(lambda d: d.get("steps")),
            "stress": col(lambda d: d.get("stress_avg")),
            "body_battery": col(lambda d: d.get("body_battery_high")),
            "vo2max": col(lambda d: d.get("vo2max")),
            "load": [round(load[d]) if d in load else None for d in labels],
            "weight": [(body.get(d) or {}).get("weight_kg") for d in labels],
        }

    # -- training ----------------------------------------------------------
    def _session_summary(self, a: Activity, linked: Activity | None) -> dict[str, Any]:
        p = a.payload
        if a.source == "hevy":
            m = workout_metrics(p)
            g = linked.payload if linked else {}
            end = p.get("end_ts") or a.start_ts
            return {
                "id": a.id,
                "kind": "strength",
                "sources": ["hevy", "garmin"] if linked else ["hevy"],
                "title": p.get("title", "Workout"),
                "start_ts": a.start_ts,
                "duration_s": max(0, end - a.start_ts),
                "tonnage_kg": m["tonnage_kg"],
                "work_sets": m["work_sets"],
                "exercise_count": m["exercise_count"],
                "avg_hr": g.get("avg_hr"),
                "max_hr": g.get("max_hr"),
                "calories": g.get("calories"),
                "training_load": g.get("training_load"),
            }
        type_key = p.get("type", "other")
        return {
            "id": a.id,
            "kind": "strength" if type_key in STRENGTH_TYPES else "cardio",
            "sources": ["garmin"],
            "title": CARDIO_LABELS.get(type_key, type_key.replace("_", " ").title()),
            "activity_type": type_key,
            "start_ts": a.start_ts,
            "duration_s": p.get("duration_s"),
            "distance_m": p.get("distance_m"),
            "avg_hr": p.get("avg_hr"),
            "max_hr": p.get("max_hr"),
            "calories": p.get("calories"),
            "training_load": p.get("training_load"),
            "aerobic_te": p.get("aerobic_te"),
            "anaerobic_te": p.get("anaerobic_te"),
            "elevation_gain_m": p.get("elevation_gain_m"),
            "avg_speed_mps": p.get("avg_speed_mps"),
        }

    def sessions(self, start: date, end: date) -> list[dict[str, Any]]:
        acts = self.store.get_activities(self._ts(start), self._ts(end + timedelta(days=1)))
        by_id = {a.id: a for a in acts}
        out = []
        for a in acts:
            if a.source == "garmin" and a.linked_id:
                continue  # represented by the linked Hevy workout
            linked = by_id.get(a.linked_id) if a.linked_id else None
            if a.linked_id and linked is None:
                linked = self.store.get_activity(a.linked_id)
            out.append(self._session_summary(a, linked))
        return out

    def session_detail(self, session_id: str) -> dict[str, Any] | None:
        a = self.store.get_activity(session_id)
        if a is None:
            return None
        linked = self.store.get_activity(a.linked_id) if a.linked_id else None
        detail = self._session_summary(a, linked)
        if a.source == "hevy":
            templates = self.store.get_templates()
            exercises = []
            for ex in a.payload.get("exercises", []):
                t = templates.get(ex.get("template_id") or "", {})
                vol = sum(
                    (s.get("weight_kg") or 0) * (s.get("reps") or 0)
                    for s in ex.get("sets", [])
                    if s.get("type", "normal") in WORK_SET_TYPES
                )
                best = max(
                    (e1rm(s.get("weight_kg"), s.get("reps")) or 0 for s in ex.get("sets", []) if s.get("type", "normal") in WORK_SET_TYPES),
                    default=0,
                )
                exercises.append(
                    {
                        "title": ex.get("title"),
                        "muscle": t.get("primary"),
                        "sets": ex.get("sets", []),
                        "volume_kg": round(vol),
                        "best_e1rm": best or None,
                    }
                )
            detail["exercises"] = exercises
        return detail

    def strength_stats(self, weeks: int) -> dict[str, Any]:
        end = date.today()
        # Exactly ``weeks`` calendar weeks (Mon–Sun), the current one included.
        start = end - timedelta(days=end.weekday() + 7 * (weeks - 1))
        acts = self.store.get_activities(self._ts(start), self._ts(end + timedelta(days=1)), "hevy")
        templates = self.store.get_templates()
        week_keys = [(start + timedelta(days=7 * i)).isoformat() for i in range(weeks)]
        tonnage: dict[str, float] = {w: 0.0 for w in week_keys}
        sessions_per_week: dict[str, int] = {w: 0 for w in week_keys}
        muscle_sets: dict[str, float] = defaultdict(float)
        prs: dict[str, dict[str, Any]] = {}
        frequency: dict[str, int] = defaultdict(int)
        last7 = end - timedelta(days=6)
        for a in acts:
            d = local_day(a.start_ts)
            wk = (d - timedelta(days=d.weekday())).isoformat()
            m = workout_metrics(a.payload)
            if wk in tonnage:
                tonnage[wk] += m["tonnage_kg"]
                sessions_per_week[wk] += 1
            for ex in a.payload.get("exercises", []):
                work = [s for s in ex.get("sets", []) if s.get("type", "normal") in WORK_SET_TYPES]
                if not work:
                    continue
                frequency[ex["title"]] += 1
                if d >= last7:
                    t = templates.get(ex.get("template_id") or "", {})
                    if t.get("primary"):
                        muscle_sets[t["primary"]] += len(work)
                    for sec in t.get("secondary") or []:
                        muscle_sets[sec] += 0.5 * len(work)
                for s in work:
                    est = e1rm(s.get("weight_kg"), s.get("reps"))
                    if est and est > prs.get(ex["title"], {}).get("e1rm", 0):
                        prs[ex["title"]] = {
                            "exercise": ex["title"],
                            "e1rm": est,
                            "weight_kg": s["weight_kg"],
                            "reps": s["reps"],
                            "date": d.isoformat(),
                        }
        top = sorted(frequency, key=lambda k: frequency[k], reverse=True)[:8]
        return {
            "weeks": week_keys,
            "tonnage": [round(tonnage[w]) for w in week_keys],
            "sessions": [sessions_per_week[w] for w in week_keys],
            "muscle_sets_7d": dict(sorted(((k, round(v, 1)) for k, v in muscle_sets.items()), key=lambda kv: -kv[1])),
            "prs": [prs[t] for t in top if t in prs],
            "exercise_history": {t: self._exercise_history(acts, t) for t in top[:4]},
        }

    @staticmethod
    def _exercise_history(acts: list[Activity], title: str) -> list[dict[str, Any]]:
        points = []
        for a in sorted(acts, key=lambda x: x.start_ts):
            best = 0.0
            for ex in a.payload.get("exercises", []):
                if ex.get("title") != title:
                    continue
                for s in ex.get("sets", []):
                    if s.get("type", "normal") in WORK_SET_TYPES:
                        best = max(best, e1rm(s.get("weight_kg"), s.get("reps")) or 0)
            if best:
                points.append({"date": _day_of(a.start_ts), "e1rm": best})
        return points
