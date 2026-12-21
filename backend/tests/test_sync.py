"""Sync engine: Garmin day planning/backfill resume, Hevy events, de-duplication, retention."""

from __future__ import annotations

import threading
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest

from app.db.store import Store, now
from app.integrations.base import IntegrationError
from app.services.sync import LINK_START_TOLERANCE_S, SyncEngine, link_sessions

TODAY = date.today()


def ts(d: date, hour: int = 17, minute: int = 0) -> int:
    return int(datetime(d.year, d.month, d.day, hour, minute, tzinfo=UTC).timestamp())


class FakeSession:
    def __init__(self, fail_on: set[str] | None = None, activities: list[Any] | None = None) -> None:
        self.fail_on = fail_on or set()
        self.partial_on: set[str] = set()  # days where one Garmin call fails silently
        self.failed_calls = 0
        self.days: list[str] = []
        self.activity_spans: list[tuple[str, str]] = []
        self._activities = activities or []

    def export_tokens(self) -> str:
        return '{"refreshed": true}'

    def profile(self) -> dict[str, Any]:
        return {"height_cm": 180.0, "weight_kg": 80.0}

    def day(self, day: str, extended: bool) -> dict[str, Any]:
        if day in self.fail_on:
            raise IntegrationError("rate limited", rate_limited=True)
        self.days.append(day)
        if day in self.partial_on:
            self.failed_calls += 1
            return {"sleep": {"total_s": 25_000}}
        return {"resting_hr": 50, "steps": 1000}

    def activities(self, start: str, end: str) -> list[tuple[str, int, dict[str, Any]]]:
        self.activity_spans.append((start, end))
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
    store.set_secret("garmin_tokens", "{}")
    assert engine(store, integ).run()
    fetched = integ.garmin.current.days
    assert fetched == days_back(*range(10))
    assert len(set(fetched)) == len(fetched)
    assert store.get_sync_state("garmin")["cursor"] == days_back(9)[0]
    assert len(store.get_daily_range("1900-01-01", "2999-01-01")) == 10
    # Activities cover the whole fetched span.
    assert integ.garmin.current.activity_spans == [(days_back(9)[0], TODAY.isoformat())]
    # Refreshed tokens are persisted, encrypted.
    assert store.get_secret("garmin_tokens") == '{"refreshed": true}'


def test_backfill_resumes_after_error(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")
    sync = engine(store, integ)
    integ.garmin.current = FakeSession(fail_on=set(days_back(6)))
    sync.run()
    assert "garmin" in sync.status.errors
    state = store.get_sync_state("garmin")
    assert state["cursor"] == days_back(5)[0]
    assert state["last_success"] is None
    assert integ.garmin.current.days == days_back(0, 1, 2, 3, 4, 5)

    integ.garmin.current = FakeSession()
    sync.run()
    assert integ.garmin.current.days == days_back(0, 1, 2, 6, 7, 8, 9)
    assert store.get_sync_state("garmin")["cursor"] == days_back(9)[0]
    assert store.get_sync_state("garmin")["last_error"] is None
    assert len(store.get_daily_range("1900-01-01", "2999-01-01")) == 10

    integ.garmin.current = FakeSession()
    sync.run()
    assert integ.garmin.current.days == days_back(0, 1, 2)


def test_error_in_recent_phase_of_first_run(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")
    sync = engine(store, integ)
    integ.garmin.current = FakeSession(fail_on=set(days_back(1)))
    sync.run()
    assert store.get_sync_state("garmin")["cursor"] == TODAY.isoformat()
    integ.garmin.current = FakeSession()
    sync.run()
    assert integ.garmin.current.days == days_back(*range(10))


def test_long_offline_gap_refetches_missed_days(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")
    sync = engine(store, integ, backfill=90)
    store.update_sync_state("garmin", cursor=days_back(89)[0], last_success=now() - 30 * 86400)
    sync.run()
    assert integ.garmin.current.days == days_back(*range(32))


def test_gap_longer_than_backfill_is_bounded(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")
    sync = engine(store, integ, backfill=10)
    store.update_sync_state("garmin", cursor=days_back(9)[0], last_success=now() - 400 * 86400)
    sync.run()
    assert integ.garmin.current.days == days_back(*range(10))


def test_increased_backfill_extends_history(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")
    store.update_sync_state("garmin", cursor=days_back(9)[0], last_success=now())
    engine(store, integ, backfill=14).run()
    assert integ.garmin.current.days == days_back(0, 1, 2, 10, 11, 12, 13)


def test_garmin_auth_error_is_flagged(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")

    class Broken(FakeGarmin):
        def session(self, tokens: str) -> FakeSession:
            raise IntegrationError("expired", auth=True)

    integ.garmin = Broken()
    sync = engine(store, integ)
    sync.run()
    assert store.get_sync_state("garmin")["last_error"] == "auth:expired"
    assert sync.status.phase == "done"


def test_unexpected_exception_does_not_kill_run(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")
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


def test_disconnect_during_sync_does_not_resurrect_tokens(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")

    class Disconnecting(FakeSession):
        def weighins(self, start: str, end: str) -> list[tuple[str, str, dict[str, Any]]]:
            store.delete_secret("garmin_tokens")  # user clicks "disconnect" mid-sync
            return []

    integ.garmin.current = Disconnecting()
    engine(store, integ).run()
    assert not store.has_secret("garmin_tokens")


def test_concurrent_run_is_rejected(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_tokens", "{}")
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
    store.set_secret("garmin_tokens", "{}")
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
    assert yesterday in integ.garmin.current.days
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
