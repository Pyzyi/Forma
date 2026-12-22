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
from ..integrations.garmin import CHUNK_DAYS, DAILY_LABELS, HEART_COURSE, STRENGTH_TYPES, GarminSession
from .profile import ProfileService

log = logging.getLogger(__name__)

RECENT_REFRESH_DAYS = 6  # fetched again each time: a watch may hand over its data days later (same number of calls)
LINK_START_TOLERANCE_S = 20 * 60
DEFAULT_RETENTION_DAYS = 730
INTRADAY_KEEP_DAYS = 365  # courses of a day (heart rate …) are kept this long
INTRADAY_BATCH = 15  # days fetched per full sync; the history fills up over time
INTRADAY_ATTEMPTS = 3  # then a day that keeps failing is tried once a day, after all others
INTRADAY_RECHECK_S = 6 * 3600  # days that ended early (watch not synced) are looked at again for a week
NOTICE = "notice:"  # prefix of a stored hint that is no error
LIVE_ACTIVITY_INTERVAL_S = 15 * 60  # quick syncs look for new workouts less often
MAX_STEP_POINTS = 300  # one every five minutes for a whole day
BACKOFF_START_S = 15 * 60
BACKOFF_MAX_S = 6 * 3600
PAUSE_WAIT_S = 8.0
FULL_RETRY_S = 15 * 60
# Reset together on (dis)connect.
GARMIN_STATE = ("garmin", "garmin_retry", "garmin_span", "garmin_live", "live_workouts", "full")
HEVY_STATE = ("hevy", "hevy_templates", "hevy_routines")


@dataclass
class SyncStatus:
    running: bool = False
    kind: str = "full"  # "live": the quick refresh of today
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


def _note_steps(course: dict[str, Any], day: str, totals: dict[str, Any]) -> list[list[int]]:
    """Garmin only tells the current step total; noting it at every sync yields
    the steps over the day. The note is dated when the watch last delivered
    data, not when we asked."""
    notes: list[list[int]] = course.get("steps", [])
    steps = totals["steps"]
    hr = course.get("hr")
    if totals.get("measured_until"):
        at = datetime.fromtimestamp(totals["measured_until"])
    elif hr:
        at = datetime.combine(date.fromisoformat(day), datetime.min.time()) + timedelta(minutes=hr[-1][0])
    else:
        at = datetime.now()
    minute = at.hour * 60 + at.minute
    # Nothing new, a glitch (totals never fall) or already the next day.
    if at.date().isoformat() != day or (notes and (minute <= notes[-1][0] or steps < notes[-1][1])):
        return notes
    return [*notes, [minute, steps]][-MAX_STEP_POINTS:]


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
        self._history_postponed = False
        self._backoff_s = 0
        self._backoff_until = 0.0  # monotonic; no automatic sync before

    # -- public ------------------------------------------------------------
    def run(self, *, automatic: bool = False) -> bool:
        """Run a full sync cycle. Returns False if one is already running.

        Automatic runs leave out Garmin while it asked to slow down.
        """
        if not self._lock.acquire(blocking=False):
            return False
        try:
            self.status = SyncStatus(running=True, phase="start")
            self.store.update_sync_state("full", last_attempt=now())
            skip_garmin = automatic and self._backing_off()
            if self.store.has_secret("garmin_api_key") and not skip_garmin:
                self._guard("garmin", self._sync_garmin)
            if self.store.has_secret("hevy_api_key"):
                self._guard("hevy", self._sync_hevy)
            self.status.phase = "link"
            self._apply_retention()  # first, so no link points at a purged activity
            self._relink()
            if not skip_garmin:
                self.store.update_sync_state("full", last_success=now())
            self.status.phase = "done"
            self.status.progress = 1.0
            return True
        finally:
            self.status.running = False
            self.status.finished_at = now()
            self._lock.release()

    def full_due(self, interval_s: float) -> bool:
        """After the interval; sooner if the last run was cut off (restart, update)."""
        if self._backing_off():
            return False
        state = self.store.get_sync_state("full")
        cut_off = (state["last_attempt"] or 0) > (state["last_success"] or 0)
        return self._age("full") >= (min(interval_s, FULL_RETRY_S) if cut_off else interval_s)

    def run_live(self, min_age_s: float = 0) -> bool:
        """Refresh today only: a handful of calls, so it can run every few minutes.

        Automatic callers pass ``min_age_s``: nothing happens if the last
        attempt is more recent, and Garmin is left out while it asked to slow
        down or rejects the key. Returns whether a sync ran.
        """
        if not self._lock.acquire(blocking=False):
            return False
        try:
            if not self.live_due(min_age_s):
                return False
            garmin = self.store.has_secret("garmin_api_key") and not (min_age_s and (self._backing_off() or self._rejected()))
            with_workouts = self._age("live_workouts") >= LIVE_ACTIVITY_INTERVAL_S
            hevy = with_workouts and self.store.has_secret("hevy_api_key")
            if not (garmin or hevy):
                return False
            self.status = SyncStatus(running=True, kind="live", phase="live")
            if garmin:
                self._guard("garmin", lambda: self._live_garmin(with_workouts), state="garmin_live")
            if hevy:
                self._guard("hevy", self._sync_hevy)
            if with_workouts:
                self.store.update_sync_state("live_workouts", last_attempt=now())
                self._relink()
            self.status.phase = "done"
            self.status.progress = 1.0
            self.status.finished_at = now()
            return True
        finally:
            self.status.running = False
            self._lock.release()

    def live_due(self, min_age_s: float) -> bool:
        return not min_age_s or min(self._age(s) for s in ("garmin_live", "full")) >= min_age_s

    def _age(self, state: str) -> float:
        """Seconds since the last attempt; a time in the future (clock set back) does not count."""
        age = now() - (self.store.get_sync_state(state)["last_attempt"] or 0)
        return age if age >= 0 else float("inf")

    def _backing_off(self) -> bool:
        return time.monotonic() < self._backoff_until

    def clear_backoff(self) -> None:
        """A new key starts with a clean slate."""
        self._backoff_s, self._backoff_until = 0, 0.0

    def _back_off(self) -> None:
        self._backoff_s = min(BACKOFF_MAX_S, self._backoff_s * 2 or BACKOFF_START_S)
        self._backoff_until = time.monotonic() + self._backoff_s

    def _rejected(self) -> bool:
        errors = [self.store.get_sync_state(s)["last_error"] or "" for s in ("garmin", "garmin_live")]
        return any(e.startswith("auth:") for e in errors)

    @contextmanager
    def paused(self) -> Iterator[bool]:
        """Hold the sync lock for the duration of the block (e.g. an erase).

        Waits briefly – a quick sync is over in seconds – and yields False,
        doing nothing, if a long sync is running.
        """
        if not self._lock.acquire(timeout=PAUSE_WAIT_S):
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

    def _guard(self, source: str, fn: Any, state: str | None = None) -> None:
        """Run ``fn`` for ``source``; the outcome is recorded under ``state`` (default: the source)."""
        state = state or source
        self._tokens[source] = self.guard.token(source)
        self._notices.pop(source, None)
        self._history_postponed = False
        self.store.update_sync_state(state, last_attempt=now())
        error: str | None = None
        try:
            fn()
        except _SourceChangedError:
            log.info("%s sync stopped: source changed", source)
            return
        except IntegrationError as exc:
            error = ("auth:" if exc.auth else "") + str(exc)
            self.status.errors[source] = str(exc)
            log.warning("%s sync failed: %s", state, exc)
            if exc.rate_limited and source == "garmin":
                self._back_off()
        except Exception:  # never let one source kill the scheduler
            log.exception("%s sync crashed", source)
            error = "Interner Fehler bei der Synchronisation."
            self.status.errors[source] = error
        try:
            with self._writing(source):
                if error is None:
                    # A notice (e.g. a data set Garmin refuses) is shown, but the sync counts as successful.
                    self.store.update_sync_state(state, last_success=now(), last_error=self._notices.get(source))
                    if source == "garmin":
                        self._clear_outdated_errors(state)
                    if source == "garmin" and self._history_postponed:
                        self._back_off()
                    elif source == "garmin":
                        self.clear_backoff()
                else:
                    self.store.update_sync_state(state, last_error=error)
        except _SourceChangedError:
            pass

    def _clear_outdated_errors(self, succeeded: str) -> None:
        """Full and quick sync keep separate records. A full success outdates any
        error of the quick one; a quick success only proves that key and
        connection work again."""
        if succeeded == "garmin":
            self.store.update_sync_state("garmin_live", last_error=None)
            return
        error = self.store.get_sync_state("garmin")["last_error"] or ""
        if error.startswith("auth:") or "erreichbar" in error or "begrenzt" in error:
            self.store.update_sync_state("garmin", last_error=None)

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
        with self._writing("garmin"):
            keep = self._retention_cutoff()  # expired records are not stored in the first place
            for aid, start_ts, payload in activities:
                if start_ts >= keep.ts:
                    self.store.upsert_activity(aid, "garmin", start_ts, payload)
            for mid, day, payload in weighins:
                if day >= keep.day:
                    self.store.upsert_body(mid, day, "garmin", payload)
            self.store.update_sync_state("garmin_span", cursor=span_start if session.failed_calls > failed_before else None)
        self._sync_courses(session, today)
        if session.denied:
            self._notices["garmin"] = (
                f"{NOTICE}Garmin stellt für diesen Schlüssel nicht bereit: {', '.join(sorted(session.denied))}. "
                "Nach einer Änderung bei Garmin den Schlüssel neu verbinden, dann wird der Verlauf nachgeladen."
            )
        if refused:
            raise IntegrationError("Garmin verweigert derzeit den Zugriff auf alle Tageswerte. Forma versucht es erneut.")

    # -- course of a day -----------------------------------------------------
    def _live_garmin(self, with_workouts: bool) -> None:
        """Three calls; sleep, HRV and new workouts are looked for less often."""
        self.status.message = "Garmin: heute"
        key = self.store.get_secret("garmin_api_key")
        if not key:
            return
        session = self.integrations.garmin.session(key)
        try:
            today = date.today()
            iso = today.isoformat()
            stored = self.store.get_daily_range(iso, iso).get(iso, {})
            night_missing = not (stored.get("sleep") and stored.get("hrv"))
            payload = session.days(iso, iso)[0].get(iso, {}) if night_missing and with_workouts else session.summary(iso)
            if payload:
                with self._writing("garmin"):
                    # Read again under the lock; a partial answer must not wipe earlier values.
                    self.store.upsert_daily(iso, {**(self.store.get_daily_range(iso, iso).get(iso) or {}), **payload})
            course = (session.battery(iso, iso) or {}).get(iso, {})
            course |= session.course(iso, with_hrv=with_workouts and not self.store.get_intraday(iso).get("hrv"))[0]
            with self._writing("garmin"):
                self._store_course(iso, course, totals=payload)
            if with_workouts:
                activities = session.activities((today - timedelta(days=1)).isoformat(), iso)
                with self._writing("garmin"):
                    for aid, start_ts, activity in activities:
                        self.store.upsert_activity(aid, "garmin", start_ts, activity)
            if not payload and not course and (session.failed_calls or session.denied):
                raise IntegrationError("Garmin Connect liefert gerade keine Daten. Forma versucht es erneut.")
        finally:
            session.close()

    def _store_course(self, day: str, course: dict[str, Any], *, totals: dict[str, Any] | None = None, **flags: bool) -> None:
        """Merge new points into the stored course of ``day``."""
        stored = self.store.get_intraday(day)
        merged = {**stored, **course}
        if totals and totals.get("steps") is not None:
            merged["steps"] = _note_steps(merged, day, totals)
        if merged != stored or flags:
            self.store.upsert_intraday(day, merged, **flags)

    def _sync_courses(self, session: GarminSession, today: date) -> None:
        """Today, then every day that is still open, newest first, a batch per run."""
        self.status.message = "Garmin: Tagesverläufe"
        self.status.progress = max(self.status.progress, 0.85)
        limit = min(INTRADAY_KEEP_DAYS, self._retention_cutoff().days or INTRADAY_KEEP_DAYS)
        status = self.store.intraday_status((today - timedelta(days=limit - 1)).isoformat())
        due: list[date] = []
        stubborn: list[date] = []
        for n in range(1, limit):
            day = today - timedelta(days=n)
            complete, attempts, updated = status.get(day.isoformat(), (False, 0, 0))
            age = now() - updated
            if complete:
                continue
            if attempts >= INTRADAY_ATTEMPTS:
                if not 0 <= age < 86400:
                    stubborn.append(day)
            elif n == 1 or attempts or not 0 <= age < INTRADAY_RECHECK_S:
                due.append(day)
        todo = [today, *sorted([*due, *stubborn][:INTRADAY_BATCH], reverse=True)]
        failed: list[str] = []
        try:
            delivered = [self._fetch_courses(session, chunk, today, failed) for chunk in self._chunks(todo)]
        except IntegrationError as exc:
            if exc.auth:
                raise
            # Everything fetched so far is stored; only older days have to wait.
            log.info("course history postponed: %s", exc)
            self._history_postponed = True
            return
        if any(delivered):  # otherwise it is an outage, not a problem of these days
            self.store.count_intraday_failures(failed)
            session.denied.discard(HEART_COURSE)  # refused for single days only, nothing to report

    def _fetch_courses(self, session: GarminSession, days: list[date], today: date, failed: list[str]) -> bool:
        """``days``: consecutive, newest first. Each is stored as soon as it is
        there; ``failed`` collects those with gaps. Returns whether Garmin
        delivered any heart rate."""
        battery = session.battery(days[-1].isoformat(), days[0].isoformat())
        delivered, misses = False, 0
        for day in days:
            iso = day.isoformat()
            course, ok = session.course(iso)
            last = course["hr"][-1][0] if course.get("hr") else 0
            delivered = delivered or last > 0
            course |= (battery or {}).get(iso, {})
            ok = ok and battery is not None
            # The watch may still hand over the rest of a recent day.
            final = last >= 1430 or (today - day).days > RECENT_REFRESH_DAYS
            with self._writing("garmin"):
                if ok or course:
                    self._store_course(iso, course, complete=ok and final and day < today, again=not ok)
                elif day < today and not self.store.get_intraday(iso):
                    self.store.upsert_intraday(iso, {}, again=True)  # so that attempts can be counted
            if not ok and day < today:
                failed.append(iso)
            misses = 0 if ok else misses + 1
            if misses >= 3 and not delivered and HEART_COURSE in session.denied:
                break  # refused altogether: no point in asking for the rest
        return delivered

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
            routines, routines_error = self._fetch_routines(client)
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
            if routines is not None:
                self.store.replace_routines(routines)
                self.store.update_sync_state("hevy_routines", last_success=now())
            self.store.update_sync_state("hevy_routines", last_attempt=now(), last_error=routines_error)
        self.status.progress = max(self.status.progress, 0.95)

    @staticmethod
    def _fetch_routines(client: Any) -> tuple[list[dict[str, Any]] | None, str | None]:
        """(routines, error). Extra data: if it fails, the workouts still count and
        the routines of the last run stay."""
        try:
            return client.routines(), None
        except IntegrationError as exc:
            log.warning("Hevy routines not available: %s", exc)
            return None, str(exc)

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
        limit = min(INTRADAY_KEEP_DAYS, keep.days or INTRADAY_KEEP_DAYS)
        self.store.purge_intraday_before((date.today() - timedelta(days=limit)).isoformat())
        if keep.days is None:
            return
        removed = self.store.purge_before(keep.day, keep.ts)
        if removed:
            self.store.audit("retention.purge", f"{removed} Einträge älter als {keep.days} Tage gelöscht")
