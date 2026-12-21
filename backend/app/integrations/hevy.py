"""Hevy public API client (https://api.hevyapp.com, requires Hevy Pro).

Docs: https://developers.hevy.com – authentication via the ``api-key`` header.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx

from .base import IntegrationError, as_list, day_str, integer, num, prune, text

BASE_URL = "https://api.hevyapp.com"
API_KEY_RE = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
MAX_PAGES = 500  # hard stop against a misbehaving paginator

SET_TYPES = {"normal", "warmup", "dropset", "failure"}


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
            "end_ts": end if end and end >= start else None,
            "exercises": exercises,
        }
    )
    return f"hevy:{wid}", start, payload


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
            "waist_cm": num(m.get("waist"), 30, 250),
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

    def validate(self) -> None:
        self._get("/v1/workouts/count")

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
