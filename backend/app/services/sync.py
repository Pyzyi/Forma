"""Synchronisation engine for Garmin and Hevy, plus cross-source de-duplication.

Runs in a worker thread (blocking I/O) and is serialised by a lock so the
scheduler and a manual "sync now" can never run concurrently.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any, NamedTuple

from ..core.dates import local_day
from ..core.guard import Token, WriteGuard
from ..db.store import Store, now
from ..integrations import Integrations
from ..integrations.base import IntegrationError
from ..integrations.garmin import CHUNK_DAYS, DAILY_LABELS, STRENGTH_TYPES, GarminSession
from .profile import ProfileService

log = logging.getLogger(__name__)

RECENT_REFRESH_DAYS = 2  # days are re-fetched because sleep/HRV finalise late
LINK_START_TOLERANCE_S = 20 * 60
DEFAULT_RETENTION_DAYS = 730
GARMIN_STATE = ("garmin", "garmin_retry", "garmin_span")  # reset together on (dis)connect


@dataclass
class SyncStatus:
    running: bool = False
    phase: str = "idle"
    progress: float = 0.0
    message: str = ""
    finished_at: int | None = None
    errors: dict[str, str] = field(default_factory=dict)


def _overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def link_sessions(garmin: list[tuple[str, int, int, str]], hevy: list[tuple[str, int, int]]) -> dict[str, str]:
    """Match Hevy workouts to the Garmin strength activity recorded at the same time.

    ``garmin``: (id, start, end, type), ``hevy``: (id, start, end).
    Returns {hevy_id: garmin_id}. Each activity is used at most once; the pair
    with the largest overlap wins.
    """
    candidates: list[tuple[int, str, str]] = []
    for hid, hs, he in hevy:
        for gid, gs, ge, gtype in garmin:
            if gtype not in STRENGTH_TYPES:
                continue
            ov = _overlap(hs, he, gs, ge)
            shorter = max(1, min(he - hs, ge - gs))
            # Clock skew between watch and phone: start *and* end close together.
            # Start alone is not enough – a short Hevy log next to a separate HIIT would match.
            skewed = abs(hs - gs) <= LINK_START_TOLERANCE_S and abs(he - ge) <= LINK_START_TOLERANCE_S
            if ov >= 0.5 * shorter or skewed:
                candidates.append((ov, hid, gid))
    links: dict[str, str] = {}
    used: set[str] = set()
    for _, hid, gid in sorted(candidates, reverse=True):
        if hid not in links and gid not in used:
            links[hid] = gid
            used.add(gid)
    return links


class _Cutoff(NamedTuple):
    """Records older than this are expired; ``days`` is None without a limit."""

    day: str
    ts: int
    days: int | None


class _SourceChangedError(Exception):
    """The source was disconnected or reconnected while this sync was running."""


class SyncEngine:
    def __init__(self, store: Store, integrations: Integrations, backfill_days: int, guard: WriteGuard | None = None) -> None:
        self.store = store
        self.integrations = integrations
        self.backfill_days = backfill_days
        self.profile = ProfileService(store)
        self.status = SyncStatus()
        self.guard = guard or WriteGuard()
        self._lock = threading.Lock()
        self._tokens: dict[str, Token] = {}
        self._notices: dict[str, str] = {}

    # -- public ------------------------------------------------------------
    def run(self) -> bool:
        """Run a full sync cycle. Returns False if one is already running."""
        if not self._lock.acquire(blocking=False):
            return False
        try:
            self.status = SyncStatus(running=True, phase="start")
            if self.store.has_secret("garmin_api_key"):
                self._guard("garmin", self._sync_garmin)
            if self.store.has_secret("hevy_api_key"):
                self._guard("hevy", self._sync_hevy)
            self.status.phase = "link"
            self._apply_retention()  # first, so no link points at a purged activity
            self._relink()
            self.status.phase = "done"
            self.status.progress = 1.0
            return True
        finally:
            self.status.running = False
            self.status.finished_at = now()
            self._lock.release()

    @contextmanager
    def paused(self) -> Iterator[bool]:
        """Hold the sync lock for the duration of the block (e.g. an erase).

        Yields False – and does nothing – if a sync is running right now.
        """
        if not self._lock.acquire(blocking=False):
            yield False
            return
        try:
            yield True
        finally:
            self._lock.release()

    @property
    def is_running(self) -> bool:
        return self._lock.locked()

    # -- helpers -----------------------------------------------------------
    @contextmanager
    def _writing(self, source: str) -> Iterator[None]:
        """Write sync results only while the source is still the one this run started
        with; a disconnect or reconnect in the meantime cancels the run."""
        with self.guard.current((source,), self._tokens[source]) as ok:
            if not ok:
                raise _SourceChangedError
            yield

    def _guard(self, source: str, fn: Any) -> None:
        self._tokens[source] = self.guard.token(source)
        self._notices.pop(source, None)
        self.store.update_sync_state(source, last_attempt=now())
        error: str | None = None
        try:
            fn()
        except _SourceChangedError:
            log.info("%s sync stopped: source changed", source)
            return
        except IntegrationError as exc:
            error = ("auth:" if exc.auth else "") + str(exc)
            self.status.errors[source] = str(exc)
            log.warning("%s sync failed: %s", source, exc)
        except Exception:  # never let one source kill the scheduler
            log.exception("%s sync crashed", source)
            error = "Interner Fehler bei der Synchronisation."
            self.status.errors[source] = error
        try:
            with self._writing(source):
                if error is None:
                    # A notice (e.g. a data set Garmin refuses) is shown, but the sync counts as successful.
                    self.store.update_sync_state(source, last_success=now(), last_error=self._notices.get(source))
                else:
                    self.store.update_sync_state(source, last_error=error)
        except _SourceChangedError:
            pass

    def _sync_garmin(self) -> None:
        self.status.phase = "garmin"
        key = self.store.get_secret("garmin_api_key")
        if not key:
            return
        session = self.integrations.garmin.session(key)
        try:
            self._sync_garmin_session(session)
        finally:
            session.close()

    def _garmin_days(self, today: date) -> tuple[list[date], set[date]]:
        """Days to fetch, newest first: recent days, missing history, retries."""
        target_oldest = today - timedelta(days=self.backfill_days - 1)
        state = self.store.get_sync_state("garmin")
        last_ok = local_day(state["last_success"]) if state["last_success"] else None
        cursor = date.fromisoformat(state["cursor"]) if state["cursor"] else None

        recent_from = today - timedelta(days=RECENT_REFRESH_DAYS)
        if last_ok and cursor:
            recent_from = min(recent_from, last_ok - timedelta(days=1))
        recent_from = max(recent_from, target_oldest)
        days = [today - timedelta(days=i) for i in range((today - recent_from).days + 1)]
        if cursor is None or cursor > target_oldest:
            start = min(cursor or recent_from, recent_from) - timedelta(days=1)
            days += [start - timedelta(days=i) for i in range((start - target_oldest).days + 1)]

        # Days that were incomplete last time (a Garmin call failed) are fetched again.
        raw = self.store.get_sync_state("garmin_retry")["cursor"] or ""
        retry = {date.fromisoformat(x) for x in raw.split(",") if x}
        retry = {d for d in retry if target_oldest <= d <= today}
        days += sorted(retry - set(days), reverse=True)
        return days, retry

    @staticmethod
    def _chunks(days: list[date]) -> list[list[date]]:
        """Group consecutive days (newest first) into ranges of at most CHUNK_DAYS."""
        chunks: list[list[date]] = []
        for d in days:
            if chunks and len(chunks[-1]) < CHUNK_DAYS and chunks[-1][-1] - timedelta(days=1) == d:
                chunks[-1].append(d)
            else:
                chunks.append([d])
        return chunks

    def _sync_garmin_session(self, session: GarminSession) -> None:
        profile = session.profile()
        with self._writing("garmin"):
            self.profile.apply_synced(profile, "garmin")
        today = date.today()
        days, retry = self._garmin_days(today)
        cursor_raw = self.store.get_sync_state("garmin")["cursor"]
        cursor = date.fromisoformat(cursor_raw) if cursor_raw else None

        total, done = max(1, len(days)), 0
        refused = False
        for chunk in self._chunks(days):
            first, last = chunk[-1].isoformat(), chunk[0].isoformat()
            payloads, complete = session.days(first, last)
            if not payloads and session.denied >= DAILY_LABELS:
                # Everything refused: a block or a key without permissions, not
                # "no data". Stop before the days count as fetched; activities
                # and weight may still be available.
                refused = True
                break
            with self._writing("garmin"):
                existing = self.store.get_daily_range(first, last)
                oldest_kept = self._retention_cutoff().day
                for d in chunk:
                    iso = d.isoformat()
                    if complete:
                        retry.discard(d)
                    else:
                        retry.add(d)
                    payload = payloads.get(iso)
                    if payload and iso >= oldest_kept:
                        # Merge: a partial response must not wipe values fetched earlier.
                        self.store.upsert_daily(iso, {**(existing.get(iso) or {}), **payload})
                # Retry list first: if the process dies in between, a day is fetched
                # once too often rather than never again. Not truncated: the
                # backfill window bounds it (see ``_garmin_days``).
                self.store.update_sync_state("garmin_retry", cursor=",".join(sorted(x.isoformat() for x in retry)))
                if cursor is None or chunk[-1] < cursor:
                    cursor = chunk[-1]
                    self.store.update_sync_state("garmin", cursor=first)
            done += len(chunk)
            self.status.progress = 0.8 * done / total
            self.status.message = f"Garmin: {done}/{total} Tage"

        span_start = min(days).isoformat() if days else today.isoformat()
        # A span whose activities/weigh-ins could not be fetched completely last
        # time is fetched again until it succeeds (otherwise the backfill would
        # be lost for good after one failed call).
        pending = self.store.get_sync_state("garmin_span")["cursor"]
        if pending and pending < span_start:
            span_start = max(pending, (today - timedelta(days=self.backfill_days - 1)).isoformat())
        self.status.message = "Garmin: Aktivitäten"
        # Marked as pending before fetching: an abort in between (rate limit,
        # network, crash) leaves the marker, so the span is fetched again.
        with self._writing("garmin"):
            self.store.update_sync_state("garmin_span", cursor=span_start)
        failed_before = session.failed_calls
        activities = session.activities(span_start, today.isoformat())
        weighins = session.weighins(span_start, today.isoformat())
        if session.denied:
            self._notices["garmin"] = (
                "Garmin stellt für diesen Schlüssel nicht bereit: "
                + ", ".join(sorted(session.denied))
                + ". Nach einer Änderung bei Garmin den Schlüssel neu verbinden, dann wird der Verlauf nachgeladen."
            )
        with self._writing("garmin"):
            keep = self._retention_cutoff()  # expired records are not stored in the first place
            for aid, start_ts, payload in activities:
                if start_ts >= keep.ts:
                    self.store.upsert_activity(aid, "garmin", start_ts, payload)
            for mid, day, payload in weighins:
                if day >= keep.day:
                    self.store.upsert_body(mid, day, "garmin", payload)
            self.store.update_sync_state("garmin_span", cursor=span_start if session.failed_calls > failed_before else None)
        if refused:
            raise IntegrationError("Garmin verweigert derzeit den Zugriff auf alle Tageswerte. Forma versucht es erneut.")

    def _sync_hevy(self) -> None:
        self.status.phase = "hevy"
        self.status.message = "Hevy: Workouts"
        key = self.store.get_secret("hevy_api_key")
        if not key:
            return
        started = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.integrations.hevy(key) as client:
            tpl_state = self.store.get_sync_state("hevy_templates")
            if not tpl_state["last_success"] or now() - tpl_state["last_success"] > 7 * 86400:
                templates = client.templates()
                with self._writing("hevy"):
                    self.store.upsert_templates(templates)
                    self.store.update_sync_state("hevy_templates", last_success=now())

            cursor = self.store.get_sync_state("hevy")["cursor"]
            deleted: list[str] = []
            if cursor:
                updated, deleted = client.workout_events(cursor)
                # Deletion is final in Hevy – never resurrect a workout from an older "updated" event.
                gone = set(deleted)
                updated = [u for u in updated if u[0] not in gone]
            else:
                updated = list(client.workouts())
            measurements = list(client.body_measurements())
        with self._writing("hevy"):
            keep = self._retention_cutoff()  # expired records are not stored in the first place
            for wid in deleted:
                self.store.delete_activity(wid)
            if not cursor:
                self._drop_missing_hevy(updated)
            for wid, start_ts, payload in updated:
                if start_ts >= keep.ts:
                    self.store.upsert_activity(wid, "hevy", start_ts, payload)
            for mid, day, payload in measurements:
                if day >= keep.day:
                    self.store.upsert_body(mid, day, "hevy", payload)
            self.store.update_sync_state("hevy", cursor=started)
        self.status.progress = max(self.status.progress, 0.95)

    def _drop_missing_hevy(self, fetched: list[tuple[str, int, dict[str, Any]]]) -> None:
        """After a full fetch, remove stored Hevy workouts that no longer exist there
        (deleted while disconnected). Only the span the fetch covered is compared,
        so older workouts beyond a page limit are left alone."""
        if not fetched:
            return
        ids = {wid for wid, _, _ in fetched}
        oldest = min(ts for _, ts, _ in fetched)
        for a in self.store.get_activities(oldest, now() + 86400, "hevy"):
            if a.id not in ids:
                self.store.delete_activity(a.id)

    def _relink(self) -> None:
        since = now() - (self.backfill_days + 30) * 86400
        acts = self.store.get_activities(since, now() + 86400)
        garmin = [
            (a.id, a.start_ts, int(a.payload.get("end_ts") or a.start_ts), a.payload.get("type", "")) for a in acts if a.source == "garmin"
        ]
        hevy = [(a.id, a.start_ts, int(a.payload.get("end_ts") or a.start_ts + 3600)) for a in acts if a.source == "hevy"]
        links = link_sessions(garmin, hevy)
        reverse = {g: h for h, g in links.items()}
        for a in acts:
            target = links.get(a.id) if a.source == "hevy" else reverse.get(a.id)
            if a.linked_id != target:
                self.store.set_activity_link(a.id, target)

    def _retention_cutoff(self) -> _Cutoff:
        days = self.store.get_settings().get("retention_days", DEFAULT_RETENTION_DAYS)
        if isinstance(days, bool) or not isinstance(days, int) or days <= 0:
            return _Cutoff("", 0, None)
        return _Cutoff((date.today() - timedelta(days=days)).isoformat(), int(time.time()) - days * 86400, days)

    def _apply_retention(self) -> None:
        keep = self._retention_cutoff()
        if keep.days is None:
            return
        removed = self.store.purge_before(keep.day, keep.ts)
        if removed:
            self.store.audit("retention.purge", f"{removed} Einträge älter als {keep.days} Tage gelöscht")
