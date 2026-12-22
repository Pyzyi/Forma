"""Training plan: which Hevy routine comes next, and when.

Hevy knows routines but no schedule, so the plan lives here – either fixed
weekdays or a fixed order that moves on with every completed training. Where
the user stands is always derived from the recorded workouts, never stored:
a workout added, changed or deleted later corrects the plan by itself.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from ..core.dates import day_start, local_day
from ..db.store import Store

MAX_SEQUENCE = 14
HISTORY_DAYS = 120  # where the last weights are looked up
SUGGEST_DAYS = 56
UPCOMING = 2
SAME_EXERCISES = 0.6  # share of common exercises that makes a workout this routine
MIN_TRAININGS = 8  # fewer say nothing about a fixed order
CLEAR = 0.75  # share of trainings a pattern must explain to count as recognised


class PlanError(ValueError):
    """A plan the user cannot save, with the reason in plain words."""


@dataclass(frozen=True)
class _Done:
    day: date
    start_ts: int
    routine_id: str


def _keys(exercises: list[dict[str, Any]]) -> set[str]:
    return {str(ex.get("template_id") or ex.get("title")) for ex in exercises}


def match_routine(workout: dict[str, Any], routines: list[dict[str, Any]], keys: dict[str, set[str]] | None = None) -> str | None:
    """The routine a workout was started from. Hevy names it; workouts stored
    before Forma kept that are recognised by title or exercises.
    ``keys``: exercises per routine, computed once for many workouts."""
    keys = keys if keys is not None else {r["id"]: _keys(r["exercises"]) for r in routines}
    if workout.get("routine_id") in keys:
        return str(workout["routine_id"])
    title = str(workout.get("title") or "").casefold()
    done = _keys(workout.get("exercises", []))
    best: tuple[float, str] | None = None
    for r in routines:
        planned = keys[r["id"]]
        common = len(done & planned) / len(done | planned) if done | planned else 0.0
        same_title = r["title"].casefold() == title
        if not same_title and common < SAME_EXERCISES:
            continue
        score = common + (1 if same_title else 0)
        if best is None or score > best[0]:
            best = (score, r["id"])
    return best[1] if best else None


def next_in_sequence(sequence: Sequence[str], done: Sequence[str]) -> int:
    """Index of the next routine. A routine may occur several times (A B A C):
    the position whose predecessors fit the last trainings best wins. After
    swapped or skipped days, what is still open in the current round comes first."""
    if not done:
        return 0
    n = len(sequence)
    best_len, best_pos = 0, -1
    for pos in range(n):
        length = 0
        while length < min(len(done), 2 * n) and sequence[(pos - length) % n] == done[-1 - length]:
            length += 1
        if length > best_len:
            best_len, best_pos = length, pos
    pos = (best_pos + 1) % n
    whole = Counter(sequence)
    open_ = Counter(whole)
    for rid in done:
        if not open_[rid]:  # round complete, or one repeated: a new round starts
            open_ = Counter(whole)
        open_[rid] -= 1
    if open_.total():
        while not open_[sequence[pos]]:
            pos = (pos + 1) % n
    elif n > 1:  # a new round: not with what was trained just before
        recent = Counter(done[-(n - 1) :])
        while recent[sequence[pos]] >= whole[sequence[pos]]:
            pos = (pos + 1) % n
    return pos


def _suggest_week(done: list[_Done], routines: list[dict[str, Any]]) -> tuple[float, list[str | None]]:
    """(share of trainings explained, plan). Zero unless the days repeat."""
    per_day: list[Counter[str]] = [Counter() for _ in range(7)]
    for d in done:
        per_day[d.day.weekday()][d.routine_id] += 1
    order = {r["id"]: i for i, r in enumerate(routines)}
    weeks = len({d.day.isocalendar()[:2] for d in done})
    week: list[str | None] = [None] * 7
    explained = 0
    for i, counts in enumerate(per_day):
        if not counts:
            continue
        rid, hits = min(counts.items(), key=lambda x: (-x[1], order[x[0]]))
        if hits >= 2 and 2 * hits > weeks:  # a make-up day is not a training day
            week[i] = rid
            explained += hits
    return explained / len(done), week


def _rotations(cycle: Sequence[str]) -> list[tuple[str, ...]]:
    return [tuple(cycle[i:]) + tuple(cycle[:i]) for i in range(len(cycle))]


def _suggest_sequence(done: list[str], routines: list[dict[str, Any]]) -> tuple[float, list[str]]:
    """(share of trainings explained, order) for the shortest cycle that fits best."""
    order = {r["id"]: i for i, r in enumerate(routines)}
    distinct = len(set(done))
    best: tuple[float, list[str]] = (0.0, [])
    if len(done) < MIN_TRAININGS:
        return best
    for n in range(min(distinct, 2), min(MAX_SEQUENCE, len(done) // 3) + 1):
        share = sum(done[i] == done[i - n] for i in range(n, len(done))) / (len(done) - n)
        if n > distinct and share < 0.9:
            continue  # among many long cycles one always fits by chance
        if share > best[0] + 0.05:  # a longer cycle must be clearly better
            # The usual round, not simply the last one, which may contain a slip.
            rounds = Counter(min(_rotations(done[i : i + n]), key=lambda c: [order[x] for x in c]) for i in range(len(done) - n + 1))
            best = (share, list(rounds.most_common(1)[0][0]))
    return best


class PlanService:
    def __init__(self, store: Store) -> None:
        self.store = store

    # -- what was trained ----------------------------------------------------
    def _workouts(self, today: date, days: int) -> list[Any]:
        """Hevy workouts, newest first."""
        found = self.store.get_activities(day_start(today - timedelta(days=days - 1)), day_start(today + timedelta(days=1)), "hevy")
        return sorted(found, key=lambda a: a.start_ts, reverse=True)

    @staticmethod
    def _completed(workouts: list[Any], routines: list[dict[str, Any]]) -> list[_Done]:
        """Workouts that belong to a routine, oldest first."""
        out = []
        keys = {r["id"]: _keys(r["exercises"]) for r in routines}
        for a in reversed(workouts):
            rid = match_routine(a.payload, routines, keys)
            if rid:
                out.append(_Done(local_day(a.start_ts), a.start_ts, rid))
        return out

    # -- the plan ------------------------------------------------------------
    def check(self, kind: str, week: list[str | None] | None, sequence: list[str] | None) -> dict[str, Any]:
        """A valid plan from user input, or a PlanError."""
        known = {r["id"] for r in self.store.get_routines()}
        chosen: list[str | None] = list(week or []) if kind == "week" else list(sequence or [])
        ids = [x for x in chosen if x is not None]
        if not ids:
            raise PlanError("Bitte mindestens eine Routine auswählen.")
        if not set(ids) <= known:
            raise PlanError("Eine der Routinen gibt es in Hevy nicht mehr. Bitte wähle eine andere.")
        return {"kind": "week", "week": chosen} if kind == "week" else {"kind": "sequence", "sequence": ids}

    def suggestion(self, today: date | None = None) -> dict[str, Any] | None:
        """A plan derived from the last eight weeks, None without enough trainings.
        ``clear`` says whether a real pattern was found or this is just a start."""
        today = today or date.today()
        routines = self.store.get_routines()
        done = self._completed(self._workouts(today, SUGGEST_DAYS), routines)
        # What has not been used for four weeks belongs to an earlier plan.
        recent = {d.routine_id for d in done if d.day > today - timedelta(days=28)}
        done = [d for d in done if d.routine_id in recent]
        if not done:
            return None
        ids = [d.routine_id for d in done]
        week_share, week = _suggest_week(done, routines)
        cycle_share, cycle = _suggest_sequence(ids, routines)
        if week_share >= CLEAR and week_share >= cycle_share - 0.1:
            return {"kind": "week", "week": week, "clear": True}
        if cycle_share >= CLEAR:
            return {"kind": "sequence", "sequence": cycle, "clear": True}
        last = {rid: i for i, rid in enumerate(ids)}  # least recently trained first
        return {"kind": "sequence", "sequence": sorted(last, key=lambda r: last[r])[-MAX_SEQUENCE:], "clear": False}

    # -- what comes next -----------------------------------------------------
    def upcoming(self, today: date | None = None) -> dict[str, Any] | None:
        """Today's and the next trainings with the last weights; None without routines."""
        today = today or date.today()
        routines = self.store.get_routines()
        if not routines:
            return None
        plan = self.store.get_plan()
        if plan is None:
            return {"planned": False}
        by_id = {r["id"]: r for r in routines}
        workouts = self._workouts(today, HISTORY_DAYS)
        chosen = plan["week"] if plan["kind"] == "week" else plan["sequence"]
        places = [i for i, x in enumerate(chosen) if x in by_id]  # rest days and deleted routines left out
        slots = [chosen[i] for i in places]
        # A routine outside the plan does not move it on. Of equal routines the planned one counts.
        done = [d for d in self._completed(workouts, sorted(routines, key=lambda r: r["id"] not in slots)) if d.routine_id in slots]
        done_today = [d.routine_id for d in done if d.day == today]
        entries: list[tuple[date | None, int]] = []  # (day, place in the plan)
        if plan["kind"] == "week":
            for offset in range(1 if done_today else 0, 8):
                day = today + timedelta(days=offset)
                if day.weekday() in places:
                    entries.append((day, day.weekday()))
        elif slots:
            first = next_in_sequence(slots, [d.routine_id for d in done])
            entries = [(None, places[(first + i) % len(slots)]) for i in range(min(UPCOMING, len(slots)))]
        return {
            "planned": True,
            "kind": plan["kind"],
            "rest_today": plan["kind"] == "week" and chosen[today.weekday()] is None,
            "missing": sum(x is not None for x in chosen) > len(places),  # deleted in Hevy
            "done_today": [by_id[r]["title"] for r in done_today],
            "outline": [{"weekday": i if plan["kind"] == "week" else None, "title": by_id[chosen[i]]["title"]} for i in places],
            "upcoming": [
                {
                    "date": day.isoformat() if day else None,
                    "place": place,
                    "routine_id": chosen[place],
                    "title": by_id[chosen[place]]["title"],
                    "exercises": self._with_last(by_id[chosen[place]], workouts),
                }
                for day, place in entries[:UPCOMING]
            ],
        }

    @staticmethod
    def _with_last(routine: dict[str, Any], workouts: list[Any]) -> list[dict[str, Any]]:
        """The exercises of a routine: work sets planned, and what was lifted last time."""
        out = []
        for ex in routine.get("exercises", []):
            work = [s for s in ex["sets"] if s["type"] != "warmup"]
            key = _keys([ex])
            last = None
            for a in workouts:
                sets = [
                    s
                    for done in a.payload.get("exercises", [])
                    if _keys([done]) == key
                    for s in done.get("sets", [])
                    if s.get("type", "normal") != "warmup"
                ]
                if sets:
                    top = max(sets, key=lambda s: (s.get("weight_kg") or 0, s.get("reps") or 0, s.get("duration_s") or 0))
                    last = {"date": local_day(a.start_ts).isoformat(), "sets": len(sets)} | {
                        k: top[k] for k in ("weight_kg", "reps", "duration_s", "distance_m") if k in top
                    }
                    break
            lows = [s["reps_min"] for s in work if "reps_min" in s]
            highs = [s["reps_max"] for s in work if "reps_max" in s]
            out.append(
                {
                    "title": ex["title"],
                    "sets": len(work),
                    "reps_min": min(lows, default=None),
                    "reps_max": max(highs, default=None),
                    "weight_kg": max((s["weight_kg"] for s in work if "weight_kg" in s), default=None),
                    "duration_s": max((s["duration_s"] for s in work if "duration_s" in s), default=None),
                    "distance_m": max((s["distance_m"] for s in work if "distance_m" in s), default=None),
                    "last": last,
                }
            )
        return out
