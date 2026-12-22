"""Sync engine: Garmin day planning/backfill resume, Hevy events, de-duplication, retention."""

from __future__ import annotations

import threading
import time
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.db.store import Store, now
from app.integrations.base import IntegrationError
from app.services.sync import LINK_START_TOLERANCE_S, SyncEngine, link_sessions

TODAY = date.today()


def ts(d: date, hour: int = 17, minute: int = 0) -> int:
    return int(datetime(d.year, d.month, d.day, hour, minute).timestamp())


class FakeSession:
    def __init__(self, fail_on: set[str] | None = None, activities: list[Any] | None = None) -> None:
        self.fail_on = fail_on or set()
        self.partial_on: set[str] = set()  # days where one Garmin call fails silently
        self.fetched: list[str] = []  # every day requested, in request order (newest first per range)
        self.ranges: list[tuple[str, str]] = []
        self.activity_spans: list[tuple[str, str]] = []
        self.closed = False
        self._activities = activities or []
        self.failed_calls = 0
        self.denied: set[str] = set()
        self.calls: list[str] = []
        self.steps = 1000
        self.limited = False
        self.course_days: list[str] = []
        self.fail_courses: set[str] = set()
        self.fail_battery = False
        self.early_days: set[str] = set()  # the watch has not handed over the evening yet
        self.limit_after: int | None = None  # 429 after that many course calls
        self.abort_activities = False  # raise like a 429
        self.fail_activities = 0  # number of upcoming activities() calls that fail softly

    def close(self) -> None:
        self.closed = True

    def profile(self) -> dict[str, Any]:
        return {"vo2max": 50.0, "max_hr": 190}

    def days_of(self, start: str, end: str) -> list[str]:
        s, e = date.fromisoformat(start), date.fromisoformat(end)
        return [(e - timedelta(days=i)).isoformat() for i in range((e - s).days + 1)]

    def days(self, start: str, end: str) -> tuple[dict[str, dict[str, Any]], bool]:
        requested = self.days_of(start, end)
        if self.fail_on & set(requested):
            raise IntegrationError("rate limited", rate_limited=True)
        self.ranges.append((start, end))
        self.fetched += requested
        out = {}
        for d in requested:
            out[d] = {"sleep": {"total_s": 25_000}} if d in self.partial_on else {"resting_hr": 50, "steps": 1000}
        return out, not (self.partial_on & set(requested))

    def summary(self, day: str) -> dict[str, Any]:
        self.calls.append("summary")
        if self.limited:
            raise IntegrationError("rate limited", rate_limited=True)
        return {"steps": self.steps}

    def battery(self, start: str, end: str) -> dict[str, dict[str, Any]] | None:
        return None if self.fail_battery else {}

    def course(self, day: str, with_hrv: bool = True) -> tuple[dict[str, Any], bool]:
        self.course_days.append(day)
        if self.limit_after is not None and len(self.course_days) > self.limit_after:
            raise IntegrationError("rate limited", rate_limited=True)
        if day in self.fail_courses:
            self.failed_calls += 1
            return {}, False
        end = 1000 if day in self.early_days else 1430
        return {"hr": [[60, 50], [end, 52]]}, True

    def activities(self, start: str, end: str) -> list[tuple[str, int, dict[str, Any]]]:
        self.activity_spans.append((start, end))
        if self.abort_activities:
            raise IntegrationError("rate limited", rate_limited=True)
        if self.fail_activities:
            self.fail_activities -= 1
            self.failed_calls += 1
            return []
        return self._activities

    def weighins(self, start: str, end: str) -> list[tuple[str, str, dict[str, Any]]]:
        return []


class FakeGarmin:
    def __init__(self) -> None:
        self.current = FakeSession()

    def session(self, tokens: str) -> FakeSession:
        return self.current


class FakeHevy:
    def __init__(self) -> None:
        self.workouts_list: list[tuple[str, int, dict[str, Any]]] = []
        self.events: tuple[list[Any], list[str]] = ([], [])
        self.since: list[str] = []
        self.template_calls = 0
        self.routines_list: list[dict[str, Any]] | None = []
        self.routines_error: IntegrationError | None = None

    def routines(self) -> list[dict[str, Any]] | None:
        if self.routines_error:
            raise self.routines_error
        return self.routines_list

    def __enter__(self) -> FakeHevy:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def templates(self) -> list[dict[str, Any]]:
        self.template_calls += 1
        return [{"id": "T1", "title": "Bench", "primary": "chest"}]

    def workouts(self) -> list[tuple[str, int, dict[str, Any]]]:
        return self.workouts_list

    def workout_events(self, since: str) -> tuple[list[Any], list[str]]:
        self.since.append(since)
        return self.events

    def body_measurements(self) -> list[tuple[str, str, dict[str, Any]]]:
        return []


class FakeIntegrations:
    def __init__(self) -> None:
        self.garmin = FakeGarmin()
        self.hevy_client = FakeHevy()

    def hevy(self, key: str) -> FakeHevy:
        return self.hevy_client


@pytest.fixture
def integ() -> FakeIntegrations:
    return FakeIntegrations()


def engine(store: Store, integ: FakeIntegrations, backfill: int = 10) -> SyncEngine:
    return SyncEngine(store, integ, backfill)  # type: ignore[arg-type]


def days_back(*offsets: int) -> list[str]:
    return [(TODAY - timedelta(days=o)).isoformat() for o in offsets]


# -- Garmin day planning ----------------------------------------------------------


def test_first_run_fetches_whole_backfill_once(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "{}")
    assert engine(store, integ).run()
    fetched = integ.garmin.current.fetched
    assert fetched == days_back(*range(10))
    assert len(set(fetched)) == len(fetched)
    assert store.get_sync_state("garmin")["cursor"] == days_back(9)[0]
    assert len(store.get_daily_range("1900-01-01", "2999-01-01")) == 10
    # Activities cover the whole fetched span.
    assert integ.garmin.current.activity_spans == [(days_back(9)[0], TODAY.isoformat())]
    # One range request per chunk instead of one request per day.
    assert integ.garmin.current.ranges == [(days_back(9)[0], TODAY.isoformat())]
    assert integ.garmin.current.closed


@pytest.fixture
def small_chunks(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.sync.CHUNK_DAYS", 3)


def test_days_are_fetched_in_ranges(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "k")
    assert engine(store, integ, backfill=60).run()
    assert integ.garmin.current.ranges == [
        (days_back(27)[0], days_back(0)[0]),
        (days_back(55)[0], days_back(28)[0]),
        (days_back(59)[0], days_back(56)[0]),
    ]
    assert integ.garmin.current.fetched == days_back(*range(60))


@pytest.mark.usefixtures("small_chunks")
def test_backfill_resumes_after_error(store: Store, integ: FakeIntegrations, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.sync.RECENT_REFRESH_DAYS", 2)
    store.set_secret("garmin_api_key", "{}")
    sync = engine(store, integ)
    integ.garmin.current = FakeSession(fail_on=set(days_back(6)))
    sync.run()
    assert "garmin" in sync.status.errors
    state = store.get_sync_state("garmin")
    assert state["cursor"] == days_back(5)[0]
    assert state["last_success"] is None
    assert integ.garmin.current.fetched == days_back(0, 1, 2, 3, 4, 5)

    integ.garmin.current = FakeSession()
    sync.run()
    assert integ.garmin.current.fetched == days_back(0, 1, 2, 6, 7, 8, 9)
    assert store.get_sync_state("garmin")["cursor"] == days_back(9)[0]
    assert store.get_sync_state("garmin")["last_error"] is None
    assert len(store.get_daily_range("1900-01-01", "2999-01-01")) == 10

    integ.garmin.current = FakeSession()
    sync.run()
    assert integ.garmin.current.fetched == days_back(0, 1, 2)


@pytest.mark.usefixtures("small_chunks")
def test_error_in_recent_phase_of_first_run(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "{}")
    sync = engine(store, integ)
    integ.garmin.current = FakeSession(fail_on=set(days_back(1)))
    sync.run()
    assert store.get_sync_state("garmin")["cursor"] is None  # the first range failed as a whole
    integ.garmin.current = FakeSession()
    sync.run()
    assert integ.garmin.current.fetched == days_back(*range(10))


def test_long_offline_gap_refetches_missed_days(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "{}")
    sync = engine(store, integ, backfill=90)
    store.update_sync_state("garmin", cursor=days_back(89)[0], last_success=now() - 30 * 86400)
    sync.run()
    assert integ.garmin.current.fetched == days_back(*range(32))


def test_gap_longer_than_backfill_is_bounded(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "{}")
    sync = engine(store, integ, backfill=10)
    store.update_sync_state("garmin", cursor=days_back(9)[0], last_success=now() - 400 * 86400)
    sync.run()
    assert integ.garmin.current.fetched == days_back(*range(10))


def test_increased_backfill_extends_history(store: Store, integ: FakeIntegrations, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.sync.RECENT_REFRESH_DAYS", 2)
    store.set_secret("garmin_api_key", "{}")
    store.update_sync_state("garmin", cursor=days_back(9)[0], last_success=now())
    engine(store, integ, backfill=14).run()
    assert integ.garmin.current.fetched == days_back(0, 1, 2, 10, 11, 12, 13)


def test_garmin_auth_error_is_flagged(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "{}")

    class Broken(FakeGarmin):
        def session(self, tokens: str) -> FakeSession:
            raise IntegrationError("expired", auth=True)

    integ.garmin = Broken()
    sync = engine(store, integ)
    sync.run()
    assert store.get_sync_state("garmin")["last_error"] == "auth:expired"
    assert sync.status.phase == "done"


def test_unexpected_exception_does_not_kill_run(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "{}")
    store.set_secret("hevy_api_key", "k" * 20)

    class Crashing(FakeSession):
        def profile(self) -> dict[str, Any]:
            raise RuntimeError("bug with secret detail")

    integ.garmin.current = Crashing()
    integ.hevy_client.workouts_list = [("hevy:w1", ts(TODAY), {"title": "W", "exercises": []})]
    sync = engine(store, integ)
    assert sync.run()
    assert "secret detail" not in store.get_sync_state("garmin")["last_error"]
    assert store.get_activity("hevy:w1") is not None


@pytest.mark.usefixtures("small_chunks")
def test_disconnect_during_sync_stops_fetching(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "k")
    sync = engine(store, integ)

    class Disconnecting(FakeSession):
        def days(self, start: str, end: str) -> tuple[dict[str, dict[str, Any]], bool]:
            # The user clicks "disconnect" while the first range is being fetched
            # (same steps as DELETE /api/connections/garmin).
            with sync.guard.change("garmin"):
                store.delete_secret("garmin_api_key")
                store.reset_sync_state("garmin")
                store.reset_sync_state("garmin_retry")
            return super().days(start, end)

    session = Disconnecting()
    integ.garmin.current = session
    sync.run()
    assert not store.has_secret("garmin_api_key")
    assert len(session.ranges) == 1 and session.activity_spans == []
    assert session.closed
    # Nothing fetched after the disconnect is stored, and the reset state stays reset.
    assert store.get_daily_range("2000-01-01", "2100-01-01") == {}
    st = store.get_sync_state("garmin")
    assert st["cursor"] is None and st["last_success"] is None


def test_reconnect_during_hevy_sync_keeps_new_account_clean(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("hevy_api_key", "old-key")
    sync = engine(store, integ)
    integ.hevy_client.workouts_list = [("w1", int(time.time()) - 3600, {"title": "Old account"})]

    original = integ.hevy_client.body_measurements

    def reconnect_midway() -> list[Any]:
        with sync.guard.change("hevy"):
            store.set_secret("hevy_api_key", "new-key")
            store.reset_sync_state("hevy")
        return original()

    integ.hevy_client.body_measurements = reconnect_midway  # type: ignore[method-assign]
    sync.run()
    assert store.get_activities(0, int(time.time()) + 86400, "hevy") == []
    assert store.get_sync_state("hevy")["cursor"] is None


def test_failed_activity_fetch_is_retried_for_the_whole_span(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "k")
    session = integ.garmin.current
    session.fail_activities = 1
    sync = engine(store, integ)
    sync.run()
    first_span = session.activity_spans[-1]
    assert store.get_sync_state("garmin_span")["cursor"] == first_span[0]
    sync.run()
    # The second run asks again from the start of the failed span, not just the recent days.
    assert session.activity_spans[-1][0] == first_span[0]
    assert store.get_sync_state("garmin_span")["cursor"] is None
    sync.run()
    assert session.activity_spans[-1][0] > first_span[0]


def test_retry_list_survives_a_rate_limit_in_the_next_range(store: Store, integ: FakeIntegrations, small_chunks: None) -> None:
    store.set_secret("garmin_api_key", "k")
    today = date.today()
    partial = (today - timedelta(days=4)).isoformat()
    session = integ.garmin.current
    session.partial_on = {partial}
    session.fail_on = {(today - timedelta(days=7)).isoformat()}
    engine(store, integ).run()
    assert partial in (store.get_sync_state("garmin_retry")["cursor"] or "")
    session.partial_on, session.fail_on = set(), set()
    session.fetched.clear()
    engine(store, integ).run()
    assert partial in session.fetched


def test_concurrent_run_is_rejected(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "{}")
    sync = engine(store, integ)
    entered, release = threading.Event(), threading.Event()

    class Slow(FakeSession):
        def profile(self) -> dict[str, Any]:
            entered.set()
            release.wait(5)
            return {}

    integ.garmin.current = Slow()
    t = threading.Thread(target=sync.run)
    t.start()
    assert entered.wait(5)
    assert sync.is_running
    assert sync.run() is False
    release.set()
    t.join(5)
    assert not sync.is_running
    assert sync.status.running is False


def test_no_connections_is_noop(store: Store, integ: FakeIntegrations) -> None:
    sync = engine(store, integ)
    assert sync.run()
    assert sync.status.errors == {}


# -- Hevy ---------------------------------------------------------------------------


def test_hevy_full_then_incremental(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("hevy_api_key", "k" * 20)
    hv = integ.hevy_client
    hv.workouts_list = [("hevy:w1", ts(TODAY), {"title": "A"}), ("hevy:w2", ts(TODAY - timedelta(days=1)), {"title": "B"})]
    sync = engine(store, integ)
    sync.run()
    assert store.get_activity("hevy:w1") is not None
    cursor = store.get_sync_state("hevy")["cursor"]
    assert cursor is not None
    datetime.strptime(cursor, "%Y-%m-%dT%H:%M:%SZ")  # format Hevy expects for ?since=
    assert hv.template_calls == 1

    hv.events = ([("hevy:w3", ts(TODAY), {"title": "C"}), ("hevy:w2", ts(TODAY), {"title": "stale"})], ["hevy:w2"])
    sync.run()
    assert hv.since == [cursor]
    assert store.get_activity("hevy:w2") is None  # deleted wins over an older update event
    assert store.get_activity("hevy:w3") is not None
    assert hv.template_calls == 1  # templates are cached for a week


def test_hevy_error_keeps_cursor(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("hevy_api_key", "k" * 20)

    class Failing(FakeHevy):
        def workouts(self) -> list[tuple[str, int, dict[str, Any]]]:
            raise IntegrationError("down")

    integ.hevy_client = Failing()
    sync = engine(store, integ)
    sync.run()
    assert store.get_sync_state("hevy")["cursor"] is None
    assert sync.status.errors["hevy"] == "down"


def test_hevy_delete_clears_link(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("hevy_api_key", "k" * 20)
    start = ts(TODAY)
    store.upsert_activity("garmin:1", "garmin", start + 60, {"type": "strength_training", "end_ts": start + 3600})
    integ.hevy_client.workouts_list = [("hevy:w1", start, {"title": "A", "end_ts": start + 3500})]
    sync = engine(store, integ)
    sync.run()
    g, h = store.get_activity("garmin:1"), store.get_activity("hevy:w1")
    assert g is not None and h is not None
    assert g.linked_id == "hevy:w1" and h.linked_id == "garmin:1"

    integ.hevy_client.events = ([], ["hevy:w1"])
    sync.run()
    g = store.get_activity("garmin:1")
    assert g is not None and g.linked_id is None
    assert store.get_activity("hevy:w1") is None


# -- link_sessions -----------------------------------------------------------------


def test_link_by_overlap() -> None:
    assert link_sessions([("g1", 1000, 4600, "strength_training")], [("h1", 1100, 4500)]) == {"h1": "g1"}


def test_link_ignores_cardio() -> None:
    assert link_sessions([("g1", 1000, 4600, "running")], [("h1", 1000, 4600)]) == {}


def test_link_by_start_tolerance_without_overlap() -> None:
    # Clock skew: start and end each within the tolerance, no overlap needed.
    h0 = 10_000
    tol = LINK_START_TOLERANCE_S
    garmin = [("g1", h0 + 300, h0 + 900, "strength_training")]
    assert link_sessions(garmin, [("h1", h0, h0 + 200)]) == {"h1": "g1"}
    # Start close but the end far apart: separate sessions.
    garmin = [("g1", h0 + tol - 1, h0 + tol + 60, "strength_training")]
    assert link_sessions(garmin, [("h1", h0, h0 + 10)]) == {}
    garmin = [("g1", h0 + tol + 120, h0 + tol + 200, "strength_training")]
    assert link_sessions(garmin, [("h1", h0, h0 + 10)]) == {}


def test_link_is_one_to_one_largest_overlap_wins() -> None:
    garmin = [("g1", 0, 3600, "strength_training"), ("g2", 3000, 7200, "indoor_strength")]
    hevy = [("h1", 0, 3600), ("h2", 3500, 7000)]
    assert link_sessions(garmin, hevy) == {"h1": "g1", "h2": "g2"}
    # Two Hevy workouts compete for one Garmin activity.
    assert link_sessions([("g1", 0, 3600, "strength_training")], [("h1", 0, 3600), ("h2", 100, 600)]) == {"h1": "g1"}


def test_link_handles_degenerate_durations() -> None:
    # End before start (clock skew) and zero-length activities: only start proximity can match.
    assert link_sessions([("g1", 5100, 5100, "strength_training")], [("h1", 5000, 4000)]) == {"h1": "g1"}
    assert link_sessions([("g1", 100, 100, "strength_training")], [("h1", 5000, 4000)]) == {}
    assert link_sessions([], []) == {}


# -- retention -----------------------------------------------------------------------


def test_retention_purges_old_data(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 30})
    old_day = TODAY - timedelta(days=40)
    store.upsert_daily(old_day.isoformat(), {"steps": 1})
    store.upsert_daily(TODAY.isoformat(), {"steps": 2})
    store.upsert_activity("hevy:old", "hevy", ts(old_day), {"title": "x"})
    store.upsert_activity("hevy:new", "hevy", ts(TODAY), {"title": "y"})
    store.upsert_body("hevy:old", old_day.isoformat(), "hevy", {"weight_kg": 80})
    store.set_brief(old_day.isoformat(), {"headline": "x"}, "m")
    engine(store, integ).run()
    assert list(store.get_daily_range("1900-01-01", "2999-01-01")) == [TODAY.isoformat()]
    assert store.get_activity("hevy:old") is None and store.get_activity("hevy:new") is not None
    assert store.get_body_range("1900-01-01", "2999-01-01") == []
    assert store.get_brief(old_day.isoformat()) is None
    assert any(e["event"] == "retention.purge" for e in store.get_audit())


@pytest.mark.parametrize("value", [0, -5, True, "30", None])
def test_retention_ignores_invalid_or_disabled(store: Store, integ: FakeIntegrations, value: Any) -> None:
    store.set_settings({"retention_days": value})
    store.upsert_daily((TODAY - timedelta(days=5)).isoformat(), {"steps": 1})
    engine(store, integ).run()
    assert len(store.get_daily_range("1900-01-01", "2999-01-01")) == 1


# -- incomplete days, merging, Hevy reconciliation ---------------------------------------


def test_incomplete_day_is_retried_and_merged(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "{}")
    sync = engine(store, integ)
    assert sync.run()  # complete history
    yesterday = days_back(1)[0]
    old = days_back(8)[0]

    session = FakeSession()
    session.partial_on = {yesterday, old}  # one Garmin call fails silently on these days
    integ.garmin.current = session
    assert sync.run()
    # The partial answer was merged, not written over the complete day.
    day = store.get_daily_range(yesterday, yesterday)[yesterday]
    assert day["steps"] == 1000 and day["sleep"]["total_s"] == 25_000
    assert set(store.get_sync_state("garmin_retry")["cursor"].split(",")) >= {yesterday}

    # Next run fetches the incomplete days again even though the cursor passed them.
    integ.garmin.current = FakeSession()
    assert sync.run()
    assert yesterday in integ.garmin.current.fetched
    assert store.get_sync_state("garmin_retry")["cursor"] == ""


def test_full_hevy_fetch_drops_workouts_deleted_meanwhile(store: Store, integ: FakeIntegrations) -> None:
    now_ts = int(datetime.now(UTC).timestamp())
    store.set_secret("hevy_api_key", "k")
    store.upsert_activity("gone", "hevy", now_ts - 3 * 86400, {"title": "x"})
    store.upsert_activity("ancient", "hevy", now_ts - 400 * 86400, {"title": "y"})  # outside the fetched span
    integ.hevy_client.workouts_list = [
        ("kept", now_ts - 86400, {"title": "a"}),
        ("older", now_ts - 30 * 86400, {"title": "b"}),
    ]
    assert engine(store, integ).run()
    ids = {a.id for a in store.get_activities(0, now_ts + 86400, "hevy")}
    assert ids == {"kept", "older", "ancient"}


def test_short_hevy_log_is_not_linked_to_a_separate_hiit() -> None:
    t = 1_800_000_000
    garmin = [("g", t + 15 * 60, t + 45 * 60, "hiit")]
    hevy = [("h", t, t + 10 * 60)]  # 10-minute log, over before the HIIT starts
    assert link_sessions(garmin, hevy) == {}
    # Same session with a few minutes of clock skew still links.
    assert link_sessions([("g", t + 5 * 60, t + 65 * 60, "strength_training")], [("h", t, t + 60 * 60)]) == {"h": "g"}


def test_aborted_activity_fetch_is_retried_for_the_whole_span(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "k")
    session = integ.garmin.current
    session.abort_activities = True
    sync = engine(store, integ)
    sync.run()
    first_span = session.activity_spans[-1]
    assert store.get_sync_state("garmin")["last_error"]
    session.abort_activities = False
    sync.run()
    assert session.activity_spans[-1][0] == first_span[0]
    assert store.get_sync_state("garmin_span")["cursor"] is None


def test_refused_data_set_is_shown_but_sync_succeeds(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "k")
    integ.garmin.current.denied = {"HRV"}
    sync = engine(store, integ)
    sync.run()
    state = store.get_sync_state("garmin")
    assert state["last_success"] and "HRV" in state["last_error"]
    integ.garmin.current.denied = set()
    sync.run()
    assert store.get_sync_state("garmin")["last_error"] is None


def test_blanket_refusal_does_not_mark_days_as_fetched(store: Store, integ: FakeIntegrations, monkeypatch: pytest.MonkeyPatch) -> None:
    store.set_secret("garmin_api_key", "k")
    session = integ.garmin.current
    real = session.days
    monkeypatch.setattr(session, "days", lambda start, end: ({}, True))
    session.denied = {"Tageswerte", "Schlaf", "HRV", "VO2max"}
    session._activities = [("garmin:1", int(time.time()) - 3600, {"type": "running"})]
    sync = engine(store, integ)
    sync.run()
    state = store.get_sync_state("garmin")
    assert state["cursor"] is None and state["last_success"] is None and "verweigert" in state["last_error"]
    assert len(store.get_activities(0, int(time.time()) + 86400)) == 1  # what is available still arrives
    # Garmin answers normally again: the whole history arrives.
    monkeypatch.setattr(session, "days", real)
    session.denied = set()
    sync.run()
    assert len(store.get_daily_range("1900-01-01", "2999-01-01")) == sync.backfill_days
