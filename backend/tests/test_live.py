"""Quick refresh, courses of a day and AI costs."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import connections, data
from app.api.deps import BACKGROUND_HEADER
from app.context import AppContext
from app.core.ratelimit import RateLimiter
from app.db.store import Store
from app.integrations import garmin
from app.integrations.base import IntegrationError
from app.integrations.fakes import FakeGarminSession, FakeOpenRouterClient
from app.integrations.garmin import GarminConnector
from app.integrations.openrouter import OpenRouterClient, Privacy
from app.services.analytics import Analytics, _closed, minutes_in_zones, steps_per_hour
from app.services.sync import BACKOFF_START_S, INTRADAY_KEEP_DAYS, _note_steps

from .conftest import PASSWORD, connect_all
from .test_sync import FakeIntegrations, engine, integ  # noqa: F401  (fixture)

# ruff: noqa: F811 - the imported fixture is also a parameter name

DAY = date(2026, 8, 3)
KEY = "gpk_" + "A1b2C3d4" * 6
ROUTER_KEY = "sk-or-v1-" + "demo" * 5
JWT = "eyJhbGciOiJSUzI1NiJ9.eyJqdGkiOjF9.c2ln"


def ms(hour: int, minute: int = 0, day: date = DAY) -> int:
    return int(datetime(day.year, day.month, day.day, hour, minute).timestamp() * 1000)


def days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


@pytest.fixture(autouse=True)
def _fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(garmin, "CALL_DELAY_S", 0)
    monkeypatch.setattr(data, "_manual_limiter", RateLimiter(limit=10, window_s=600))
    connections._usage_cache.clear()


# -- normalisers -----------------------------------------------------------------
def test_heart_rate_points_are_local_minutes() -> None:
    raw = {
        "heartRateValueDescriptors": [{"index": 1, "key": "timestamp"}, {"index": 0, "key": "heartrate"}],
        "heartRateValues": [
            [61, ms(0, 2)],
            [None, ms(0, 4)],
            [999, ms(0, 6)],
            [58, ms(0, 0)],
            ["x"],
            "y",
            [70, ms(3, day=DAY + timedelta(days=1))],
        ],
    }
    assert garmin.normalize_heart_rate(raw, DAY) == [[0, 58], [2, 61]]


def test_hrv_readings_keep_the_evening_before() -> None:
    evening = datetime.fromtimestamp(ms(23, 50, DAY - timedelta(days=1)) / 1000, tz=UTC).strftime("%Y-%m-%dT%H:%M:%S.0")
    raw = {"hrvReadings": [{"hrvValue": 64, "readingTimeGMT": evening}, {"hrvValue": 4, "readingTimeGMT": evening}, None]}
    assert garmin.normalize_hrv_readings(raw, DAY) == [[-10, 64]]


@pytest.mark.parametrize(
    "rows",
    [
        [[ms(1), 40], [ms(2), 55]],
        [[ms(1), "MEASURED", 40, 2.0], [ms(2), "MEASURED", 55, 2.0]],
    ],
)
def test_battery_report_layouts(rows: list[Any]) -> None:
    raw = {
        "date": DAY.isoformat(),
        "bodyBatteryValuesArray": rows,
        "bodyBatteryActivityEvent": [
            {"eventType": "SLEEP", "eventStartTimeGmt": ms(0), "durationInMilliseconds": 3_600_000, "bodyBatteryImpact": 40},
            {"eventType": "<script>", "eventStartTimeGmt": ms(0), "durationInMilliseconds": 1},
            {"eventType": "NAP"},
            None,
        ],
    }
    result = garmin.normalize_battery_report(raw)
    assert result == (
        DAY.isoformat(),
        {"bb": [[60, 40], [120, 55]], "events": [{"type": "sleep", "start": 0, "minutes": 60, "impact": 40}]},
    )


@pytest.mark.parametrize(
    "junk", [None, 5, "x", [], {"heartRateValues": {"a": 1}}, {"heartRateValues": [[1e400, 5]], "heartRateValueDescriptors": [3]}]
)
def test_junk_courses_are_harmless(junk: Any) -> None:
    assert garmin.normalize_heart_rate(junk, DAY) == []
    assert garmin.normalize_hrv_readings(junk, DAY) == []
    assert garmin.normalize_battery_report(junk) is None


def test_point_count_is_bounded() -> None:
    rows = [[ms(0) + i * 1000, 60] for i in range(100_000)]
    assert len(garmin.normalize_heart_rate({"heartRateValues": rows}, DAY)) <= garmin.MAX_POINTS


# -- client ----------------------------------------------------------------------
def connector(handler: Callable[[httpx.Request], httpx.Response], log: list[httpx.Request] | None = None) -> GarminConnector:
    def route(req: httpx.Request) -> httpx.Response:
        if req.url.path == garmin.TOKEN_PATH:
            return httpx.Response(200, text=JWT)
        if log is not None:
            log.append(req)
        return handler(req)

    return GarminConnector(transport=httpx.MockTransport(route))


def test_battery_falls_back_without_chunks() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "bodyBattery" in req.url.path:
            if "chunks" in req.url.params:
                return httpx.Response(400)
            return httpx.Response(200, json=[{"date": DAY.isoformat(), "bodyBatteryValuesArray": [[ms(1), 40]]}])
        return httpx.Response(204)

    session = connector(handler).session(KEY)
    assert session.battery(DAY.isoformat(), DAY.isoformat()) == {DAY.isoformat(): {"bb": [[60, 40]]}}
    assert session.failed_calls == 0 and session.denied == set()


def test_course_keeps_what_succeeded() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if "hrv" in req.url.path:
            return httpx.Response(500)
        return httpx.Response(200, json={"heartRateValues": [[{"date": "2026-08-03T10:00:00.0"}, 61]]})

    session = connector(handler).session(KEY)
    course, ok = session.course(DAY.isoformat())
    assert not ok and [v for _, v in course["hr"]] == [61]
    assert connector(lambda r: httpx.Response(500)).session(KEY).battery("2026-08-01", "2026-08-03") is None


def test_summary_is_a_single_call() -> None:
    log: list[httpx.Request] = []
    body = {
        "data": [{"calendarDate": DAY.isoformat(), "movement": {"steps": {"value": 1234}}, "stress": {"restDurationInMillis": 3_600_000}}]
    }
    session = connector(lambda r: httpx.Response(200, json=body), log).session(KEY)
    assert session.summary(DAY.isoformat()) == {"steps": 1234, "stress_rest_s": 3600}
    assert len(log) == 1


# -- quick sync --------------------------------------------------------------------
def quick(store: Store, integ: FakeIntegrations) -> Any:
    """An engine with a key whose night is already complete."""
    store.set_secret("garmin_api_key", "k")
    store.upsert_daily(days_ago(0), {"sleep": {"total_s": 1}, "hrv": {"last_night": 60}, "stress_avg": 20})
    return engine(store, integ)


def age_states(store: Store, seconds: int) -> None:
    with store.db.tx() as c:
        c.execute("UPDATE sync_state SET last_attempt = last_attempt - ?", (seconds,))


def test_live_sync_is_small_and_merges(store: Store, integ: FakeIntegrations) -> None:
    sync = quick(store, integ)
    session, today = integ.garmin.current, days_ago(0)
    assert sync.run_live()
    assert session.calls == ["summary"] and session.ranges == []  # the night is complete: one call for the totals
    assert store.get_daily_range(today, today)[today] == {
        "sleep": {"total_s": 1},
        "hrv": {"last_night": 60},
        "stress_avg": 20,
        "steps": 1000,
    }
    assert store.get_intraday(today)["hr"][0] == [60, 50]
    assert store.get_sync_state("garmin")["last_success"] is None  # the full sync must not think it is up to date
    assert len(session.activity_spans) == 1
    sync.run_live()
    assert len(session.activity_spans) == 1  # workouts at most every 15 minutes


def test_missing_night_is_asked_for_every_quarter_hour_only(store: Store, integ: FakeIntegrations) -> None:
    store.set_secret("garmin_api_key", "k")
    sync = engine(store, integ)
    for _ in range(3):
        sync.run_live()
    assert integ.garmin.current.ranges == [(days_ago(0), days_ago(0))]


def test_automatic_live_sync_waits_for_its_turn(store: Store, integ: FakeIntegrations) -> None:
    sync = quick(store, integ)
    assert sync.run_live(280)
    assert not sync.run_live(280)
    assert sync.run_live()  # asked for by the user
    age_states(store, -7200)  # clock set back: a time in the future must not block (or repeat) syncs for ever
    assert sync.run_live(280) and not sync.run_live(280)


def test_rate_limit_backs_off_and_recovers(store: Store, integ: FakeIntegrations, monkeypatch: pytest.MonkeyPatch) -> None:
    sync = quick(store, integ)
    clock = [1000.0]
    monkeypatch.setattr("app.services.sync.time.monotonic", lambda: clock[0])
    integ.garmin.current.limited = True
    sync.run_live()
    age_states(store, 7200)
    assert not sync.run_live(280)
    clock[0] += BACKOFF_START_S + 1
    assert sync.run_live(280)  # still limited: the pause doubles
    age_states(store, 7200)
    clock[0] += BACKOFF_START_S + 1
    assert not sync.run_live(280)
    integ.garmin.current.limited = False
    clock[0] += BACKOFF_START_S
    assert sync.run_live(280) and sync._backoff_s == 0


def test_garmin_trouble_does_not_stop_hevy(store: Store, integ: FakeIntegrations) -> None:
    sync = quick(store, integ)
    store.set_secret("hevy_api_key", "h")
    store.update_sync_state("garmin", last_error="auth:abgelehnt")
    assert sync.run_live(280)
    assert integ.garmin.current.calls == [] and store.get_sync_state("hevy")["last_success"]
    sync._back_off()
    assert sync.run(automatic=True)
    assert integ.garmin.current.ranges == []


def test_success_of_one_sync_outdates_errors_of_the_other(store: Store, integ: FakeIntegrations) -> None:
    sync = quick(store, integ)
    store.update_sync_state("garmin_live", last_error="auth:abgelehnt")
    sync.run()
    assert store.get_sync_state("garmin_live")["last_error"] is None and not sync._rejected()
    store.update_sync_state("garmin", last_error="nicht erreichbar")
    sync.run_live()
    assert store.get_sync_state("garmin")["last_error"] is None
    store.update_sync_state("garmin", last_error="notice:HRV fehlt")
    sync.run_live()
    assert store.get_sync_state("garmin")["last_error"] == "notice:HRV fehlt"


def test_step_notes_are_dated_by_the_watch() -> None:
    day = DAY.isoformat()
    at = ms(12, 30) // 1000
    course = {"steps": [[60, 0], [600, 3000]]}
    assert _note_steps(course, day, {"steps": 5000, "measured_until": at})[-1] == [750, 5000]
    assert _note_steps(course, day, {"steps": 3000, "measured_until": ms(9) // 1000}) == course["steps"]  # nothing new
    assert _note_steps(course, day, {"steps": 0, "measured_until": at}) == course["steps"]  # a glitch deletes nothing
    assert _note_steps({**course, "hr": [[700, 60]]}, day, {"steps": 4000})[-1] == [700, 4000]
    assert _note_steps(course, day, {"steps": 9000, "measured_until": at + 86400}) == course["steps"]  # already the next day
    assert _closed([[600, 3000]], 8000, over=True)[-1] == [1440, 8000]
    assert _closed([[600, 3000]], 8000, over=False) == [[600, 3000]]


# -- history of courses ---------------------------------------------------------------
def course_history(store: Store) -> list[str]:
    return sorted(d for d, v in store.get_intraday_range("1900-01-01", "2999-01-01").items() if v)


def test_course_history_fills_up_and_stops(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 30})
    sync = quick(store, integ)
    for _ in range(3):
        sync.run()
    assert course_history(store) == sorted(days_ago(n) for n in range(30))
    integ.garmin.current.course_days.clear()
    sync.run()
    assert integ.garmin.current.course_days == [days_ago(0)]


def test_days_missed_while_offline_are_fetched(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 20})
    for n in range(10, 20):
        store.upsert_intraday(days_ago(n), {"hr": [[1, 60]]}, complete=True)
    quick(store, integ).run()
    assert course_history(store) == sorted(days_ago(n) for n in range(20))


def test_evening_handed_over_late_is_added(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 5})
    sync = quick(store, integ)
    session = integ.garmin.current
    session.early_days = {days_ago(1), days_ago(2)}
    sync.run()
    assert store.get_intraday(days_ago(2))["hr"][-1][0] == 1000
    session.early_days = set()
    with store.db.tx() as c:
        c.execute("UPDATE intraday SET updated_at = updated_at - 86400")
    sync.run()
    assert store.get_intraday(days_ago(2))["hr"][-1][0] == 1430


def test_one_bad_day_does_not_stop_the_history(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 30})
    sync = quick(store, integ)
    session = integ.garmin.current
    session.fail_courses = {days_ago(5)}
    for _ in range(5):
        sync.run()
    assert len(course_history(store)) == 29
    assert session.course_days.count(days_ago(5)) == 3  # then only once a day
    with store.db.tx() as c:
        c.execute("UPDATE intraday SET updated_at = updated_at - 90000")
    sync.run()
    assert session.course_days.count(days_ago(5)) == 4
    store.reopen_intraday()
    session.fail_courses = set()
    for _ in range(3):
        sync.run()
    assert len(course_history(store)) == 30


def test_rate_limit_keeps_the_days_already_fetched(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 30})
    sync = quick(store, integ)
    integ.garmin.current.limit_after = 8
    sync.run()
    state = store.get_sync_state("garmin")
    assert state["last_error"] is None and state["last_success"]  # current data arrived
    assert len(course_history(store)) == 8
    assert sync._backing_off()  # Garmin gets a break
    integ.garmin.current.limit_after = None
    sync.run()
    assert len(course_history(store)) > 8


def test_failed_battery_keeps_heart_rate(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 5})
    integ.garmin.current.fail_battery = True
    quick(store, integ).run()
    assert len(course_history(store)) == 5
    assert store.intraday_status(days_ago(9))[days_ago(3)][:2] == (False, 1)  # asked for again


def test_courses_expire_after_a_year(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 0})  # daily values for ever
    store.upsert_daily(days_ago(INTRADAY_KEEP_DAYS + 5), {"steps": 1})
    for n in (INTRADAY_KEEP_DAYS + 5, INTRADAY_KEEP_DAYS - 1):
        store.upsert_intraday(days_ago(n), {"hr": [[1, 60]]})
    engine(store, integ).run()
    assert days_ago(INTRADAY_KEEP_DAYS + 5) not in store.get_intraday_range("1900-01-01", "2999-01-01")
    assert store.get_intraday(days_ago(INTRADAY_KEEP_DAYS - 1))
    assert store.get_daily_range(days_ago(INTRADAY_KEEP_DAYS + 5), days_ago(INTRADAY_KEEP_DAYS + 5))


# -- analytics ----------------------------------------------------------------------------
def test_steps_per_hour() -> None:
    assert steps_per_hour([]) == [None] * 24
    hours = steps_per_hour([[5, 0], [60, 0], [120, 600], [150, 900], [180, 1200]])
    assert hours[:4] == [0, 600, 600, None]
    late = steps_per_hour([[540, 3000], [600, 3500]])
    assert late[8] is None and late[9] == 500  # what happened before the first note stays unknown
    assert sum(h or 0 for h in steps_per_hour([[0, 0], [90, 300], [700, 9000], [1439, 9000]])) == pytest.approx(9000, abs=12)


def test_minutes_in_zones() -> None:
    points = [[0, 60], [2, 100], [4, 120], [6, 140], [8, 160], [10, 185], [12, 210], [14, 100], [600, 100]]
    assert minutes_in_zones(points, 200) == [7, 2, 2, 2, 4]


def test_damaged_course_keeps_the_day_readable(store: Store) -> None:
    today = date.today()
    store.upsert_intraday(today.isoformat(), {"hr": [[1, 60]]})
    with store.db.tx() as c:
        c.execute("UPDATE intraday SET payload_enc = zeroblob(60)")
    assert Analytics(store).day(today)["course"]["hr"] == []


# -- API ------------------------------------------------------------------------------------
def test_day_view(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    connect_all(client, auth)
    ctx.sync.run()
    d = client.get(f"/api/day/{days_ago(1)}", headers=auth).json()
    assert d["course"]["hr"] and d["course"]["bb"] and d["course"]["hrv"] and len(d["course"]["steps_hourly"]) == 24
    assert d["hr_stats"]["min"] <= d["hr_stats"]["latest"][1] <= d["hr_stats"]["max"]
    assert d["bands"][0]["kind"] == "sleep" and d["zones"]["minutes"]
    empty = client.get(f"/api/day/{days_ago(3000)}", headers=auth).json()
    assert empty["hr_stats"] is None and empty["sleep"] is None
    assert client.get("/api/dashboard", headers=auth).json()["course"]["bands"]


@pytest.mark.parametrize("day", ["2026-13-01", "abc", "../x", "9999-12-31", "0001-01-01", "2026-02-30", "２０２６-01-01"])
def test_day_view_rejects_nonsense(day: str, client: TestClient, auth: dict[str, str]) -> None:
    assert client.get(f"/api/day/{day}", headers=auth).status_code in (404, 422)


def test_live_endpoint_respects_the_interval(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    connect_all(client, auth)
    assert client.post("/api/sync/live", headers=auth).json() == {"started": True}
    for _ in range(100):
        if ctx.sync.status.finished_at and not ctx.sync.is_running:
            break
        time.sleep(0.05)
    assert client.post("/api/sync/live", headers=auth).json() == {"started": False}
    assert "sync.manual" not in [e["event"] for e in ctx.store.get_audit(20)]


def test_manual_sync_is_rate_limited(client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    connect_all(client, auth)
    monkeypatch.setattr(ctx.sync, "run", lambda: True)
    codes = [client.post("/api/sync", headers=auth).status_code for _ in range(12)]
    assert codes == [200] * 10 + [429] * 2


def test_background_requests_do_not_extend_the_session(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    def last_seen() -> int:
        return int(ctx.db.conn().execute("SELECT last_seen FROM sessions").fetchone()[0])

    with ctx.db.tx() as c:
        c.execute("UPDATE sessions SET last_seen = last_seen - 600")
    before = last_seen()
    background = {**auth, BACKGROUND_HEADER: "1"}
    assert client.get("/api/dashboard", headers=background).status_code == 200
    client.get("/api/auth/state", headers=background)
    assert last_seen() == before
    client.get("/api/dashboard", headers=auth)
    assert last_seen() > before


def test_erase_health_removes_courses(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    ctx.store.upsert_intraday(days_ago(0), {"hr": [[1, 60]]})
    assert client.post("/api/privacy/erase-health", json={"password": PASSWORD}, headers=auth).status_code == 200
    assert ctx.store.get_intraday(days_ago(0)) == {}


def test_courses_never_reach_the_coach(ctx: AppContext) -> None:
    ctx.store.upsert_intraday(days_ago(0), {"hr": [[1, 173]], "events": [{"type": "stress", "start": 1, "minutes": 777, "impact": -9}]})
    context = ctx.coach.build_context()
    assert "173" not in context and "777" not in context


# -- AI costs ---------------------------------------------------------------------------------
def test_costs_are_read_from_replies_and_stream() -> None:
    usage = {"usage": {"cost": 0.0123}}
    reply = {"choices": [{"message": {"content": "Hallo"}}], **usage}
    client = OpenRouterClient("sk-or-v1-abcdefghijklmnop", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=reply)))
    client.complete("mistralai/mistral-large", [], Privacy())
    assert client.last_cost == 0.0123
    sse = f"data: {json.dumps({'choices': [{'delta': {'content': 'Hi'}}]})}\n\ndata: {json.dumps({'choices': [], **usage})}\n\ndata: [DONE]\n\n"
    client = OpenRouterClient("sk-or-v1-abcdefghijklmnop", transport=httpx.MockTransport(lambda r: httpx.Response(200, text=sse)))
    assert list(client.stream("mistralai/mistral-large", [], Privacy())) == ["Hi"]
    assert client.last_cost == 0.0123


def test_usage_ignores_junk() -> None:
    body = {"data": {"usage": 4.2, "usage_daily": "NaN", "limit": None, "limit_reset": "<b>", "label": "sk-or-v1-abc...123"}}
    client = OpenRouterClient("sk-or-v1-abcdefghijklmnop", transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    assert client.usage() == {
        "total": 4.2, "day": None, "week": None, "month": None, "limit": None, "limit_remaining": None, "limit_reset": None,
    }  # fmt: skip


def test_cost_overview(client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    assert client.get("/api/ai/costs", headers=auth).json()["account"] is None
    assert client.post("/api/connections/openrouter", json={"api_key": ROUTER_KEY}, headers=auth).status_code == 200
    client.put("/api/settings", json={"ai_consent": True}, headers=auth)
    assert client.post("/api/coach/chat", json={"message": "Hallo"}, headers=auth).status_code == 200
    assert client.post("/api/coach/brief", headers=auth).status_code == 200
    out = client.get("/api/ai/costs", headers=auth).json()
    assert out["account"]["month"] == 1.84 and out["error"] is None
    assert out["month"]["chat"] == {"requests": 1, "usd": 0.0117} and out["month"]["brief"]["requests"] == 1
    assert out["per_day"][-1] == pytest.approx(0.0348) and len(out["days"]) == 30

    def broken(self: Any) -> dict[str, Any]:
        raise IntegrationError("OpenRouter ist nicht erreichbar.")

    monkeypatch.setattr(FakeOpenRouterClient, "usage", broken)
    assert client.get("/api/ai/costs", headers=auth).json()["account"]  # from memory
    connections._usage_cache.clear()
    out = client.get("/api/ai/costs", headers=auth).json()
    assert out["account"] is None and out["error"] and out["recorded"]
    monkeypatch.undo()
    assert client.get("/api/ai/costs", headers=auth).json()["error"]  # errors are remembered, too


def test_unusable_briefing_still_counts(client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch) -> None:
    client.post("/api/connections/openrouter", json={"api_key": ROUTER_KEY}, headers=auth)
    client.put("/api/settings", json={"ai_consent": True}, headers=auth)
    monkeypatch.setattr(FakeOpenRouterClient, "_BRIEF", "kein JSON")
    assert client.post("/api/coach/brief", headers=auth).status_code == 502
    assert ctx.store.get_ai_costs("1900-01-01")[0]["kind"] == "brief"


def test_demo_course_is_plausible() -> None:
    session = FakeGarminSession()
    course = session.course(days_ago(1))[0]
    assert len(course["hr"]) == 720 and course["steps"][0] == [0, 0]
    assert session.battery(days_ago(1), days_ago(1))[days_ago(1)]["bb"][-1][1] == session.summary(days_ago(1))["body_battery_latest"]  # type: ignore[index]


# -- findings of the security test -----------------------------------------------------------
def test_slow_openrouter_does_not_pile_up_requests(
    client: TestClient, auth: dict[str, str], ctx: AppContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx.store.set_secret("openrouter_api_key", ROUTER_KEY)
    asked, answer, calls = threading.Event(), threading.Event(), []

    def slow(self: Any) -> dict[str, Any]:
        calls.append(1)
        asked.set()
        answer.wait(5)
        return {"month": 1.0}

    monkeypatch.setattr(FakeOpenRouterClient, "usage", slow)
    first = threading.Thread(target=connections._account_usage, args=(ctx,))
    first.start()
    assert asked.wait(5)
    started = time.monotonic()
    for _ in range(5):
        assert client.get("/api/ai/costs", headers=auth).json()["error"]
    assert time.monotonic() - started < 2 and calls == [1]
    answer.set()
    first.join(5)
    assert client.get("/api/ai/costs", headers=auth).json()["account"] == {"month": 1.0}


def test_dripping_answer_hits_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    class Drip(httpx.SyncByteStream):
        def __iter__(self) -> Any:
            for _ in range(1000):
                time.sleep(0.01)
                yield b" "

    client = OpenRouterClient("sk-or-v1-abcdefghijklmnop", transport=httpx.MockTransport(lambda r: httpx.Response(200, stream=Drip())))
    with pytest.raises(IntegrationError, match="langsam"):
        client._request("GET", "/key", deadline_s=0.1)


@pytest.mark.parametrize("value", ["0001-01-01T00:00:00", "9999-12-31T23:59:59", -5, 10**17, {"date": ["x"]}])
def test_absurd_times_are_dropped(value: Any) -> None:
    assert garmin._wall_minute(value, DAY) is None
    assert garmin.normalize_sleep({"sleepStartTimestampLocal": value}) == {}
    garmin.normalize_summary({"wellnessChronology": {"endTimestampGmt": value}})


def test_broken_stored_sleep_time_does_not_break_the_day(store: Store) -> None:
    store.upsert_daily(days_ago(0), {"sleep": {"total_s": 1, "start": "1-01-01T00:00", "end": "x"}})
    assert Analytics(store).today()["course"]["bands"] == []


def test_erase_leaves_time_to_disconnect(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    connect_all(client, auth)
    client.post("/api/privacy/erase-health", json={"password": PASSWORD}, headers=auth)
    assert not ctx.sync.live_due(280) and not ctx.sync.full_due(3600)


def test_old_costs_expire(store: Store) -> None:
    store.add_ai_cost(days_ago(800), "chat", 0.1)
    store.add_ai_cost(days_ago(1), "chat", 0.1)
    store.purge_before(days_ago(730), 0)
    assert [r["day"] for r in store.get_ai_costs("1900-01-01")] == [days_ago(1)]


def test_skipped_sync_does_not_look_like_a_sync(store: Store, integ: FakeIntegrations) -> None:
    sync = quick(store, integ)
    sync.run_live()
    sync.status.finished_at = 1
    assert not sync.run_live(280) and sync.status.finished_at == 1


def test_only_one_export_at_a_time(client: TestClient, auth: dict[str, str]) -> None:
    from app.api import settings as settings_api

    with settings_api._export_lock:
        assert client.post("/api/privacy/export", json={"password": PASSWORD}, headers=auth).status_code == 429
    assert client.post("/api/privacy/export", json={"password": PASSWORD}, headers=auth).status_code == 200


# -- findings of the final review -------------------------------------------------------------
def test_outage_does_not_give_up_days(store: Store, integ: FakeIntegrations) -> None:
    store.set_settings({"retention_days": 12})
    sync = quick(store, integ)
    session = integ.garmin.current
    session.fail_courses = {days_ago(n) for n in range(12)}
    for _ in range(4):
        sync.run()
    assert course_history(store) == []
    session.fail_courses = set()
    sync.run()
    assert len(course_history(store)) == 12


@pytest.mark.parametrize("refused", ["bodyBattery", "dailyHeartRate", "one day"])
def test_partial_refusal_keeps_the_rest(refused: str, store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.integrations import Integrations
    from app.services.sync import SyncEngine

    def handler(req: httpx.Request) -> httpx.Response:
        if refused in req.url.path or (refused == "one day" and req.url.params.get("date") == days_ago(5)):
            return httpx.Response(403)
        if req.url.path.endswith("dailyHeartRate"):
            day = date.fromisoformat(req.url.params["date"])
            return httpx.Response(200, json={"heartRateValues": [[ms(1, day=day), 60], [ms(23, 58, day=day), 55]]})
        return httpx.Response(204)

    store.set_secret("garmin_api_key", KEY)
    store.set_settings({"retention_days": 25})
    integrations = Integrations(demo=False)
    integrations.garmin = connector(handler)
    sync = SyncEngine(store, integrations, 7)
    for _ in range(4):
        sync.run()
    notice = store.get_sync_state("garmin")["last_error"]
    if refused == "dailyHeartRate":
        assert "Pulsverlauf" in notice and course_history(store) == []
    elif refused == "bodyBattery":
        assert "Body-Battery-Verlauf" in notice and len(course_history(store)) == 25
    else:
        assert notice is None and len(course_history(store)) == 24


def test_quick_success_does_not_hide_a_refusal(store: Store, integ: FakeIntegrations) -> None:
    sync = quick(store, integ)
    store.update_sync_state("garmin", last_error="Garmin verweigert derzeit den Zugriff auf alle Tageswerte.")
    sync.run_live()
    assert store.get_sync_state("garmin")["last_error"]


def test_full_sync_is_made_up_for(store: Store, integ: FakeIntegrations, monkeypatch: pytest.MonkeyPatch) -> None:
    sync = quick(store, integ)
    assert sync.full_due(7200)
    sync.run()
    assert not sync.full_due(7200)
    clock = [1000.0]
    monkeypatch.setattr("app.services.sync.time.monotonic", lambda: clock[0])
    sync._back_off()
    age_states(store, 7200)
    assert not sync.full_due(7200)  # during the pause
    clock[0] += BACKOFF_START_S + 1
    assert sync.full_due(7200)  # right after it
    store.update_sync_state("full", last_attempt=int(time.time()) - 1000, last_success=int(time.time()) - 2000)
    assert sync.full_due(7200)  # cut off by a restart


# -- models that think before answering -------------------------------------------------------
THINKERS = [
    {"id": "mistralai/flash", "reasoning": {"mandatory": True, "supported_efforts": ["max", "high", "low"], "default_effort": "high"}},
    {"id": "mistralai/medium", "reasoning": {"mandatory": False, "supported_efforts": ["high", "none"]}},
    {"id": "mistralai/plain"},
]


def thinking_router(seen: list[dict[str, Any]], lookups: list[int], *, models_status: int = 200) -> OpenRouterClient:
    """Behaves like OpenRouter: thinking uses up max_tokens first."""
    needs = {"none": 0, "low": 1500, None: 3000}

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/models"):
            lookups.append(1)
            return httpx.Response(models_status, json={"data": THINKERS})
        body = json.loads(req.content)
        seen.append(body)
        thinks = body["model"] != "mistralai/plain"
        starved = thinks and needs[body.get("reasoning", {}).get("effort")] >= body["max_tokens"]
        content, finish = (None, "length") if starved else ("Hallo", "stop")
        if body["stream"]:
            chunk = {"choices": [{"delta": {"content": content}, "finish_reason": finish}]}
            return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json={"choices": [{"message": {"content": content}, "finish_reason": finish}]})

    return OpenRouterClient(ROUTER_KEY, transport=httpx.MockTransport(handler))


@pytest.mark.parametrize(("model", "effort"), [("flash", "low"), ("medium", "none"), ("plain", None)])
def test_thinking_leaves_room_for_the_answer(model: str, effort: str | None) -> None:
    seen: list[dict[str, Any]] = []
    lookups: list[int] = []
    client = thinking_router(seen, lookups)
    assert client.complete(f"mistralai/{model}", [], Privacy()) == "Hallo"
    assert list(client.stream(f"mistralai/{model}", [], Privacy())) == ["Hallo"]
    assert [b.get("reasoning", {}).get("effort") for b in seen] == [effort, effort]
    assert (seen[0]["max_tokens"] > 5000) == (model == "flash")
    assert len(lookups) == 1  # once a day, not per question


def test_unknown_model_info_still_answers() -> None:
    seen: list[dict[str, Any]] = []
    lookups: list[int] = []
    client = thinking_router(seen, lookups, models_status=500)
    for _ in range(3):
        assert client.complete("mistralai/flash", [], Privacy()) == "Hallo"
    assert len(lookups) == 1 and "effort" not in seen[0]["reasoning"]


@pytest.mark.parametrize("content", [None, "", "  ", []])
def test_empty_answers_are_explained(content: Any) -> None:
    reply = {"choices": [{"message": {"content": content}, "delta": {"content": content}, "finish_reason": "length"}]}
    client = OpenRouterClient(ROUTER_KEY, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=reply)))
    with pytest.raises(IntegrationError, match="nachgedacht"):
        client.complete("mistralai/plain", [], Privacy())
    sse = f"data: {json.dumps(reply)}\n\n"
    client = OpenRouterClient(ROUTER_KEY, transport=httpx.MockTransport(lambda r: httpx.Response(200, text=sse)))
    with pytest.raises(IntegrationError, match="nachgedacht"):
        list(client.stream("mistralai/plain", [], Privacy()))


def test_answer_in_parts() -> None:
    parts = [{"type": "thinking", "thinking": "hm"}, {"type": "text", "text": "Hal"}, {"type": "text", "text": "lo"}]
    reply = {"choices": [{"message": {"content": parts}}]}
    client = OpenRouterClient(ROUTER_KEY, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=reply)))
    assert client.complete("mistralai/plain", [], Privacy()) == "Hallo"
