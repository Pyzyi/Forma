"""Hevy public API client (https://api.hevyapp.com, requires Hevy Pro).

Docs: https://developers.hevy.com – authentication via the ``api-key`` header.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx

from .base import IntegrationError, as_dict, as_list, day_str, integer, num, prune, text

log = logging.getLogger(__name__)

BASE_URL = "https://api.hevyapp.com"
API_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_PAGES = 500  # hard stop against a misbehaving paginator

SET_TYPES = {"normal", "warmup", "dropset", "failure"}
ROUTINE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
MAX_ROUTINES = 300
MAX_ROUTINE_EXERCISES = 60
MAX_ROUTINE_SETS = 50


def _ts(value: Any) -> int | None:
    s = text(value, 40)
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:  # Hevy sends UTC; never interpret as server-local time
            dt = dt.replace(tzinfo=UTC)
        return int(dt.timestamp())
    except (ValueError, OverflowError):
        return None


def _routine_id(value: Any) -> str | None:
    rid = text(value, 65)
    return rid if rid and ROUTINE_ID_RE.fullmatch(rid) else None


def normalize_workout(w: dict[str, Any]) -> tuple[str, int, dict[str, Any]] | None:
    wid = text(w.get("id"), 64)
    start = _ts(w.get("start_time"))
    end = _ts(w.get("end_time"))
    if not wid or start is None:
        return None
    exercises = []
    for ex in as_list(w.get("exercises")):
        if not isinstance(ex, dict):
            continue
        sets = []
        for s in as_list(ex.get("sets")):
            if not isinstance(s, dict):
                continue
            set_type = text(s.get("type"), 16) or "normal"
            sets.append(
                prune(
                    {
                        "type": set_type if set_type in SET_TYPES else "normal",
                        "weight_kg": num(s.get("weight_kg"), 0, 1000),
                        "reps": integer(s.get("reps"), 0, 1000),
                        "distance_m": integer(s.get("distance_meters"), 0, 1_000_000),
                        "duration_s": integer(s.get("duration_seconds"), 0, 86_400),
                        "rpe": num(s.get("rpe"), 1, 10),
                    }
                )
            )
        exercises.append(
            prune(
                {
                    "title": text(ex.get("title"), 100) or "Übung",
                    "template_id": text(ex.get("exercise_template_id"), 64),
                    "superset": integer(ex.get("superset_id"), 0, 1000),
                    "sets": sets,
                }
            )
        )
    payload = prune(
        {
            "title": text(w.get("title"), 100) or "Workout",
            "routine_id": _routine_id(w.get("routine_id")),
            "end_ts": end if end and end >= start else None,
            "exercises": exercises,
        }
    )
    return f"hevy:{wid}", start, payload


def _planned_set(s: dict[str, Any]) -> dict[str, Any]:
    kind = text(s.get("type"), 16) or "normal"
    reps = integer(s.get("reps"), 0, 1000)
    span = as_dict(s.get("rep_range"))
    low, high = integer(span.get("start"), 0, 1000), integer(span.get("end"), 0, 1000)
    low, high = (low if low is not None else high), (high if high is not None else low)
    if low is None or high is None:
        low = high = reps
    return prune(
        {
            "type": kind if kind in SET_TYPES else "normal",
            "weight_kg": num(s.get("weight_kg"), 0, 1000),
            "reps_min": min(low, high) if low is not None and high is not None else None,
            "reps_max": max(low, high) if low is not None and high is not None else None,
            "distance_m": integer(s.get("distance_meters"), 0, 1_000_000),
            "duration_s": integer(s.get("duration_seconds"), 0, 86_400),
        }
    )


def normalize_routine(r: dict[str, Any], folders: dict[int, tuple[int, str]]) -> dict[str, Any] | None:
    """A routine without its notes: they are free text, not needed here, and
    therefore not even stored."""
    rid = _routine_id(r.get("id"))
    if not rid:
        return None
    folder_id = integer(r.get("folder_id"), 0, 10**15)
    exercises = [
        prune(
            {
                "title": text(ex.get("title"), 100) or "Übung",
                "template_id": text(ex.get("exercise_template_id"), 64),
                "rest_s": integer(ex.get("rest_seconds"), 0, 86_400),
                "sets": [_planned_set(s) for s in as_list(ex.get("sets"))[:MAX_ROUTINE_SETS] if isinstance(s, dict)],
            }
        )
        for ex in as_list(r.get("exercises"))[:MAX_ROUTINE_EXERCISES]
        if isinstance(ex, dict)
    ]
    return prune(
        {
            "id": rid,
            "title": text(r.get("title"), 100) or "Routine",
            "folder": folders[folder_id][1] if folder_id in folders else None,
            "exercises": exercises,
        }
    )


def normalize_template(t: dict[str, Any]) -> dict[str, Any] | None:
    tid = text(t.get("id"), 64)
    if not tid:
        return None
    secondary = [m for m in (text(x, 30) for x in as_list(t.get("secondary_muscle_groups"))) if m]
    return prune(
        {
            "id": tid,
            "title": text(t.get("title"), 100),
            "type": text(t.get("type"), 40),
            "primary": text(t.get("primary_muscle_group"), 30),
            "secondary": secondary[:8] or None,
            "equipment": text(t.get("equipment"), 30),
        }
    )


# Hevy's names for circumferences (cm) → ours. Progress pictures are not fetched.
GIRTHS = {
    "neck_cm": "neck_cm",
    "shoulder_cm": "shoulder_cm",
    "chest_cm": "chest_cm",
    "waist": "waist_cm",
    "abdomen": "abdomen_cm",
    "hips": "hips_cm",
    "left_bicep_cm": "left_arm_cm",
    "right_bicep_cm": "right_arm_cm",
    "left_forearm_cm": "left_forearm_cm",
    "right_forearm_cm": "right_forearm_cm",
    "left_thigh": "left_thigh_cm",
    "right_thigh": "right_thigh_cm",
    "left_calf": "left_calf_cm",
    "right_calf": "right_calf_cm",
}


def normalize_body(m: dict[str, Any]) -> tuple[str, str, dict[str, Any]] | None:
    day = day_str(m.get("date"))
    weight = num(m.get("weight_kg"), 20, 400)
    if not day:
        return None
    payload = prune(
        {
            "weight_kg": weight,
            "fat_percent": num(m.get("fat_percent"), 2, 70),
            "lean_mass_kg": num(m.get("lean_mass_kg"), 10, 300),
            **{key: num(m.get(field), 10, 250) for field, key in GIRTHS.items()},
        }
    )
    if not payload:
        return None
    return f"hevy:{day}", day, payload


class HevyClient:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        if not API_KEY_RE.fullmatch(api_key):
            raise IntegrationError("Der Hevy-API-Key hat ein ungültiges Format.", auth=True)
        self._http = httpx.Client(
            base_url=BASE_URL,
            headers={"api-key": api_key, "accept": "application/json"},
            timeout=httpx.Timeout(20.0, connect=10.0),
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> HevyClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        try:
            with self._http.stream("GET", path, params=params) as resp:
                raw = bytearray()
                for chunk in resp.iter_bytes():
                    raw += chunk
                    if len(raw) > MAX_RESPONSE_BYTES:
                        raise IntegrationError("Die Antwort von Hevy ist unerwartet groß.")
        except httpx.HTTPError as exc:
            raise IntegrationError("Hevy ist momentan nicht erreichbar.") from exc
        if resp.status_code in (401, 403):
            raise IntegrationError("Hevy hat den API-Key abgelehnt (Hevy Pro erforderlich).", auth=True)
        if resp.status_code == 429:
            raise IntegrationError("Hevy begrenzt gerade die Anfragen.", rate_limited=True)
        if resp.status_code == 404:
            return {}
        if resp.status_code != 200:
            raise IntegrationError(f"Hevy antwortete mit Status {resp.status_code}.")
        try:
            data = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise IntegrationError("Hevy lieferte eine ungültige Antwort.") from exc
        if not isinstance(data, dict):
            raise IntegrationError("Hevy lieferte eine ungültige Antwort.")
        return data

    def _paged(self, path: str, key: str, page_size: int, extra: dict[str, Any] | None = None) -> Iterator[Any]:
        page = 1
        while page <= MAX_PAGES:
            data = self._get(path, {"page": page, "pageSize": page_size, **(extra or {})})
            items = data.get(key) or []
            if not isinstance(items, list):
                break
            yield from items
            page_count = min(integer(data.get("page_count"), 0, 10**15) or 0, MAX_PAGES)
            if page >= page_count or not items:
                break
            page += 1

    def _paged_complete(self, path: str, key: str, limit: int) -> list[dict[str, Any]] | None:
        """Every item, or an error – for lists that replace the stored ones, where
        a missing page must not look like a deletion. None: no such list."""
        out: list[dict[str, Any]] = []
        page = 1
        page_count: int | None = None
        while len(out) < limit:
            data = self._get(path, {"page": page, "pageSize": 10})
            items = data.get(key)
            if not isinstance(items, list):
                if page == 1 and not data:
                    return None  # 404
                raise IntegrationError("Hevy lieferte eine unvollständige Liste.")
            out += [x for x in items if isinstance(x, dict)]
            page_count = integer(data.get("page_count"), 0, 10**15)
            if page_count is not None and page >= page_count:
                break
            if not items or page_count is None:
                raise IntegrationError("Hevy lieferte eine unvollständige Liste.")
            page += 1
            if page > limit:  # pages without a single usable entry
                raise IntegrationError("Hevy lieferte eine unvollständige Liste.")
        if len(out) >= limit and page_count is not None and page < page_count:
            log.warning("Hevy: only the first %d entries of %s are used", limit, key)
        return out[:limit]

    def validate(self) -> None:
        self._get("/v1/workouts/count")

    def routines(self) -> list[dict[str, Any]] | None:
        """All routines, sorted by folder as in the Hevy app; None if Hevy has no such list."""
        raw = self._paged_complete("/v1/routines", "routines", MAX_ROUTINES)
        if raw is None:
            return None
        folders: dict[int, tuple[int, str]] = {}
        if any(r.get("folder_id") is not None for r in raw):
            for f in self._paged_complete("/v1/routine_folders", "routine_folders", MAX_ROUTINES) or []:
                fid = integer(f.get("id"), 0, 10**15)
                if fid is not None:
                    folders[fid] = (integer(f.get("index"), 0, 10**6) or 0, text(f.get("title"), 60) or "Ordner")
        out: dict[str, tuple[int, dict[str, Any]]] = {}
        for r in raw:
            n = normalize_routine(r, folders)
            if n:
                fid = integer(r.get("folder_id"), 0, 10**15)
                out.setdefault(n["id"], (folders[fid][0] if fid in folders else -1, n))
        return [n for _, n in sorted(out.values(), key=lambda x: x[0])]

    def workouts(self) -> Iterator[tuple[str, int, dict[str, Any]]]:
        for w in self._paged("/v1/workouts", "workouts", 10):
            if isinstance(w, dict) and (n := normalize_workout(w)):
                yield n

    def workout_events(self, since_iso: str) -> tuple[list[tuple[str, int, dict[str, Any]]], list[str]]:
        updated, deleted = [], []
        for ev in self._paged("/v1/workouts/events", "events", 10, {"since": since_iso}):
            if not isinstance(ev, dict):
                continue
            if ev.get("type") == "deleted":
                wid = text(ev.get("id"), 64)
                if wid:
                    deleted.append(f"hevy:{wid}")
            elif isinstance(ev.get("workout"), dict) and (n := normalize_workout(ev["workout"])):
                updated.append(n)
        return updated, deleted

    def templates(self) -> list[dict[str, Any]]:
        return [
            n
            for t in self._paged("/v1/exercise_templates", "exercise_templates", 100)
            if isinstance(t, dict) and (n := normalize_template(t))
        ]

    def body_measurements(self) -> list[tuple[str, str, dict[str, Any]]]:
        return [
            n for m in self._paged("/v1/body_measurements", "body_measurements", 10) if isinstance(m, dict) and (n := normalize_body(m))
        ]
