"""Garmin Personal API client against a mocked transport (no network)."""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.integrations import garmin
from app.integrations.base import IntegrationError
from app.integrations.garmin import GarminConnector

KEY = "gpk_" + "A1b2C3d4" * 6
NOW = 1_800_000_000.0

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def _no_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(garmin, "CALL_DELAY_S", 0)


def jwt(exp: float | None, jti: int = 0) -> str:
    claims: dict[str, int] = {"jti": jti} if exp is None else {"exp": int(exp), "jti": jti}
    part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
    return f"eyJhbGciOiJSUzI1NiJ9.{part}.c2lnbmF0dXJl"


class FakeGarminServer:
    """Minimal stand-in for personal.connectapi.garmin.com."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.tokens_issued = 0
        self.token_lifetime = 24 * 3600.0
        self.token_status = 200
        self.revoked: set[str] = set()
        self.routes: dict[str, Callable[[httpx.Request], httpx.Response]] = {}
        self.clock = NOW

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.url.path == garmin.TOKEN_PATH:
            assert req.method == "POST"
            if self.token_status != 200:
                return httpx.Response(self.token_status, text="nope")
            if req.headers.get("authorization") != f"ApiKey {KEY}":
                return httpx.Response(401)
            self.tokens_issued += 1
            return httpx.Response(200, text=jwt(self.clock + self.token_lifetime, self.tokens_issued) + "\n")
        auth = req.headers.get("authorization", "")
        if not auth.startswith("Bearer ") or auth.removeprefix("Bearer ") in self.revoked:
            return httpx.Response(401)
        for prefix, fn in self.routes.items():
            if req.url.path.startswith(prefix):
                return fn(req)
        return httpx.Response(404)


@pytest.fixture
def server() -> FakeGarminServer:
    return FakeGarminServer()


@pytest.fixture
def connector(server: FakeGarminServer) -> GarminConnector:
    return GarminConnector(transport=httpx.MockTransport(server), clock=lambda: server.clock)


# -- key & token -------------------------------------------------------------------


@pytest.mark.parametrize("key", ["", "short", "has space in the key 123456", "line\nbreak-1234567890", "ä" * 20, "a" * 1025])
def test_malformed_key_never_reaches_garmin(key: str, connector: GarminConnector, server: FakeGarminServer) -> None:
    with pytest.raises(IntegrationError) as exc:
        connector.validate(key)
    assert exc.value.auth
    assert server.requests == []


def test_token_exchange_uses_apikey_header_and_official_host(connector: GarminConnector, server: FakeGarminServer) -> None:
    connector.validate(KEY)
    req = server.requests[0]
    assert req.method == "POST"
    assert req.url.host == "personal.connectapi.garmin.com"
    assert req.url.scheme == "https"
    assert req.headers["authorization"] == f"ApiKey {KEY}"


def test_china_region_uses_its_own_host(server: FakeGarminServer) -> None:
    c = GarminConnector("cn", transport=httpx.MockTransport(server), clock=lambda: server.clock)
    c.validate(KEY)
    assert server.requests[0].url.host == "personal.connectapi.garmin.cn"
    with pytest.raises(ValueError):
        GarminConnector("https://evil.example")


@pytest.mark.parametrize("status", [400, 401, 403])
def test_rejected_key_is_an_auth_error(status: int, connector: GarminConnector, server: FakeGarminServer) -> None:
    server.token_status = status
    with pytest.raises(IntegrationError) as exc:
        connector.validate(KEY)
    assert exc.value.auth and "neuen Schlüssel" in str(exc.value)


def test_rate_limited_token_endpoint(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.token_status = 429
    with pytest.raises(IntegrationError) as exc:
        connector.validate(KEY)
    assert exc.value.rate_limited


@pytest.mark.parametrize("body", ["<html>login</html>", "a.b", "x" * 20_000, "eyJ.eyJ.sig\r\nX-Injected: 1"])
def test_unexpected_token_is_refused(body: str, server: FakeGarminServer) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=body)

    c = GarminConnector(transport=httpx.MockTransport(handler))
    with pytest.raises(IntegrationError):
        c.validate(KEY)


def test_token_is_cached_and_reissued_before_expiry(connector: GarminConnector, server: FakeGarminServer) -> None:
    t1 = connector.token(KEY)
    assert connector.token(KEY) == t1 and server.tokens_issued == 1
    server.clock += 22 * 3600  # still > 1 h left
    assert connector.token(KEY) == t1 and server.tokens_issued == 1
    server.clock += 1.5 * 3600  # < 1 h left → re-issue
    connector.token(KEY)
    assert server.tokens_issued == 2


def test_other_key_gets_its_own_token(connector: GarminConnector, server: FakeGarminServer) -> None:
    connector.token(KEY)
    with pytest.raises(IntegrationError):
        connector.token(KEY[:-1] + "Z")  # unknown key → Garmin answers 401
    assert server.tokens_issued == 1


def test_token_lifetime_is_capped_and_unknown_expiry_is_short(server: FakeGarminServer) -> None:
    server.token_lifetime = 400 * 86400.0  # absurd claim
    c = GarminConnector(transport=httpx.MockTransport(server), clock=lambda: server.clock)
    c.token(KEY)
    server.clock += 23.5 * 3600
    c.token(KEY)
    assert server.tokens_issued == 2

    exchanges: list[int] = []

    def no_exp(req: httpx.Request) -> httpx.Response:
        exchanges.append(1)
        return httpx.Response(200, text=jwt(None))

    clock = [NOW]
    c2 = GarminConnector(transport=httpx.MockTransport(no_exp), clock=lambda: clock[0])
    c2.token(KEY)
    clock[0] += 0.5 * 3600
    c2.token(KEY)
    assert len(exchanges) == 1
    clock[0] += 1.0 * 3600  # unknown lifetime → re-issued within two hours
    c2.token(KEY)
    assert len(exchanges) == 2
    assert c2.key_expires_at(KEY) is None  # an unknown lifetime says nothing about the key


def test_short_lived_token_reveals_key_expiry_without_hammering(connector: GarminConnector, server: FakeGarminServer) -> None:
    connector.token(KEY)
    assert connector.key_expires_at(KEY) is None  # normal 24 h token
    server.token_lifetime = 1800  # key expires in 30 minutes
    connector.token(KEY, force=True)
    assert connector.key_expires_at(KEY) == int(NOW + 1800)
    issued = server.tokens_issued
    for _ in range(20):
        connector.token(KEY)
    assert server.tokens_issued == issued  # not re-issued on every request
    connector.forget_token()
    assert connector.key_expires_at(KEY) is None


# -- data calls ---------------------------------------------------------------------


def _json(data: Any) -> Callable[[httpx.Request], httpx.Response]:
    return lambda req: httpx.Response(200, json=data)


def test_days_maps_all_range_endpoints(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {
        "/usersummary-service/v2/dailysummaries": _json(
            {
                "data": [
                    {"calendarDate": "2026-08-01", "heartRate": {"restingValue": 50}, "movement": {"steps": {"value": 9000}}},
                    {"calendarDate": "2026-07-01", "heartRate": {"restingValue": 99}},  # outside the range
                ]
            }
        ),
        "/sleep-service/sleep/dailySleepSummariesByDate": _json([{"calendarDate": "2026-08-02", "sleepTimeSeconds": 25000}]),
        "/hrv-service/hrv/daily/": _json({"hrvSummaries": [{"calendarDate": "2026-08-01", "lastNightAvg": 61}]}),
        "/metrics-service/metrics/maxmet/daily/": _json([{"generic": {"calendarDate": "2026-08-02", "vo2MaxPreciseValue": 50.04}}]),
    }
    session = connector.session(KEY)
    days, complete = session.days("2026-08-01", "2026-08-02")
    session.close()
    assert complete
    assert days == {
        "2026-08-01": {"resting_hr": 50, "steps": 9000, "hrv": {"last_night": 61}},
        "2026-08-02": {"sleep": {"total_s": 25000}, "vo2max": 50.0},
    }
    data_reqs = [r for r in server.requests if r.url.path != garmin.TOKEN_PATH]
    assert all(r.headers["authorization"].startswith("Bearer ") for r in data_reqs)
    summary = next(r for r in data_reqs if "dailysummaries" in r.url.path)
    assert summary.url.params["startDate"] == "2026-08-01" and summary.url.params["endDate"] == "2026-08-02"
    assert server.tokens_issued == 1


def test_failed_call_marks_range_incomplete_but_keeps_the_rest(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {
        "/usersummary-service/v2/dailysummaries": lambda r: httpx.Response(500),
        "/sleep-service/sleep/dailySleepSummariesByDate": _json([{"calendarDate": "2026-08-01", "sleepTimeSeconds": 25000}]),
        "/hrv-service/hrv/daily/": lambda r: httpx.Response(204),
        "/metrics-service/metrics/maxmet/daily/": lambda r: httpx.Response(200, content=b"{not json"),
    }
    days, complete = connector.session(KEY).days("2026-08-01", "2026-08-01")
    assert not complete
    assert days == {"2026-08-01": {"sleep": {"total_s": 25000}}}


def test_no_data_is_not_a_failure(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {"/hrv-service/hrv/daily/": lambda r: httpx.Response(204)}  # everything else 404
    days, complete = connector.session(KEY).days("2026-08-01", "2026-08-01")
    assert complete and days == {}


def test_revoked_token_is_reissued_once(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {"/usersummary-service/v2/dailysummaries": _json({"data": []})}
    session = connector.session(KEY)
    session.days("2026-08-01", "2026-08-01")
    server.revoked.add(connector.token(KEY))
    session.days("2026-08-01", "2026-08-01")
    assert server.tokens_issued == 2


def test_revoked_key_is_an_auth_error(connector: GarminConnector, server: FakeGarminServer) -> None:
    session = connector.session(KEY)
    connector.token(KEY)

    def always_401(req: httpx.Request) -> httpx.Response:
        return httpx.Response(401)

    server.routes = {"/": always_401}
    with pytest.raises(IntegrationError) as exc:
        session.days("2026-08-01", "2026-08-01")
    assert exc.value.auth


def test_rate_limit_aborts(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {"/": lambda r: httpx.Response(429)}
    with pytest.raises(IntegrationError) as exc:
        connector.session(KEY).days("2026-08-01", "2026-08-01")
    assert exc.value.rate_limited


def test_network_failure_aborts(server: FakeGarminServer) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path == garmin.TOKEN_PATH:
            return server(req)
        raise httpx.ConnectError("down")

    c = GarminConnector(transport=httpx.MockTransport(handler), clock=lambda: server.clock)
    with pytest.raises(IntegrationError):
        c.session(KEY).days("2026-08-01", "2026-08-01")


def test_oversized_response_is_dropped(connector: GarminConnector, server: FakeGarminServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(garmin, "MAX_RESPONSE_BYTES", 1000)
    server.routes = {"/usersummary-service/v2/dailysummaries": _json({"data": [{"calendarDate": "2026-08-01", "x": "y" * 5000}]})}
    days, complete = connector.session(KEY).days("2026-08-01", "2026-08-01")
    assert days == {} and not complete


def test_redirects_are_not_followed(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {"/": lambda r: httpx.Response(302, headers={"location": "https://evil.example/steal"})}
    connector.session(KEY).days("2026-08-01", "2026-08-01")
    assert all(r.url.host == "personal.connectapi.garmin.com" for r in server.requests)


@pytest.mark.parametrize("bad", ["2026-08-01/../../x", "2026-13-01", "../token", "2026-08-01?x=1"])
def test_only_calendar_dates_reach_url_paths(bad: str, connector: GarminConnector, server: FakeGarminServer) -> None:
    session = connector.session(KEY)
    with pytest.raises(ValueError):
        session.days(bad, "2026-08-01")
    with pytest.raises(ValueError):
        session.weighins("2026-08-01", bad)
    assert server.requests == []


def test_activities_are_paged_and_minimised(connector: GarminConnector, server: FakeGarminServer, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(garmin, "ACTIVITY_PAGE_SIZE", 2)
    pages: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        start = int(req.url.params["start"])
        pages.append(req.url.params["start"])
        items = [
            {"activityId": 100 + i, "startTimeGMT": "2026-08-01 10:00:00", "startLatitude": 1.0} for i in range(start, min(start + 2, 5))
        ]
        return httpx.Response(200, json=items)

    server.routes = {"/activitylist-service/activities/search/activities": handler}
    out = connector.session(KEY).activities("2026-07-01", "2026-08-01")
    assert pages == ["0", "2", "4", "6"]  # until an empty page, not just a short one
    assert [a[0] for a in out] == [f"garmin:{100 + i}" for i in range(5)]
    assert all("startLatitude" not in a[2] for a in out)


def test_weighins_are_chunked_to_the_documented_maximum(connector: GarminConnector, server: FakeGarminServer) -> None:
    paths: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        paths.append(req.url.path)
        return httpx.Response(200, json=[])

    server.routes = {"/weight-service/weight/all/": handler}
    connector.session(KEY).weighins("2025-01-01", "2026-08-01")
    assert paths == [
        "/weight-service/weight/all/2025-01-01/2025-12-30",
        "/weight-service/weight/all/2025-12-31/2026-08-01",
    ]


def test_profile_uses_zones_and_latest_vo2max(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {
        "/biometric-service/heartRateZones/v2": _json(
            [{"sport": "DEFAULT", "maxHeartRateUsed": 190, "lactateThresholdHeartRateUsed": 170}]
        ),
        "/metrics-service/metrics/maxmet/daily/": _json(
            [
                {"generic": {"calendarDate": "2026-08-01", "vo2MaxPreciseValue": 52}},
                {"generic": {"calendarDate": "2026-07-01", "vo2MaxPreciseValue": 49}},
            ]
        ),
    }
    assert connector.session(KEY).profile() == {"max_hr": 190, "lactate_threshold_hr": 170, "vo2max": 52.0}
    zones = next(r for r in server.requests if "heartRateZones" in r.url.path)
    assert zones.url.params["generateDefaults"] == "false"


def test_secrets_never_reach_the_logs(connector: GarminConnector, server: FakeGarminServer, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    server.routes = {"/": lambda r: httpx.Response(500, text=f"echo {r.headers.get('authorization')}")}
    session = connector.session(KEY)
    session.days("2026-08-01", "2026-08-01")
    token = connector.token(KEY)
    assert KEY not in caplog.text and token not in caplog.text


# -- hardening (Garmin audit) --------------------------------------------------------


class _Chunks(httpx.SyncByteStream):
    """A response body that arrives in pieces, like a real network stream."""

    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks
        self.sent = 0

    def __iter__(self) -> Any:
        for c in self.chunks:
            self.sent += len(c)
            yield c


def test_gzip_bomb_is_stopped_while_decompressing(connector: GarminConnector, server: FakeGarminServer) -> None:
    import zlib

    packer = zlib.compressobj(9, zlib.DEFLATED, 31)
    bomb = packer.compress(b"[" + b"0," * (64 * 1024 * 1024)) + packer.flush()  # 128 MiB → ~130 KiB
    body = _Chunks(bomb)
    server.routes = {"/hrv-service/hrv/daily/": lambda r: httpx.Response(200, headers={"content-encoding": "gzip"}, stream=body)}
    session = connector.session(KEY)
    _, complete = session.days("2026-08-01", "2026-08-01")
    assert not complete and session.failed_calls == 1


def test_gzip_body_is_decoded(connector: GarminConnector, server: FakeGarminServer) -> None:
    import gzip

    data = gzip.compress(json.dumps({"hrvSummaries": [{"calendarDate": "2026-08-01", "lastNightAvg": 60}]}).encode())
    server.routes = {
        "/hrv-service/hrv/daily/": lambda r: httpx.Response(200, headers={"content-encoding": "gzip"}, stream=_Chunks(data[:7], data[7:]))
    }
    days, complete = connector.session(KEY).days("2026-08-01", "2026-08-01")
    assert complete and days == {"2026-08-01": {"hrv": {"last_night": 60}}}


def test_token_response_size_is_capped_while_streaming(server: FakeGarminServer) -> None:
    body = _Chunks(*([b"A" * 65536] * 200))

    def token(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, stream=body)

    c = GarminConnector(transport=httpx.MockTransport(token), clock=lambda: NOW)
    with pytest.raises(IntegrationError):
        c.token(KEY)
    assert body.sent < 200 * 65536  # stopped early, not read to the end


def test_deeply_nested_json_is_a_soft_failure(connector: GarminConnector, server: FakeGarminServer) -> None:
    deep = b"[" * 200_000 + b"]" * 200_000
    server.routes = {"/hrv-service/hrv/daily/": lambda r: httpx.Response(200, content=deep)}
    session = connector.session(KEY)
    _, complete = session.days("2026-08-01", "2026-08-01")
    assert not complete and session.failed_calls == 1


def test_denied_data_set_is_reported_not_retried(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {"/hrv-service/hrv/daily/": lambda r: httpx.Response(403)}
    session = connector.session(KEY)
    _, complete = session.days("2026-08-01", "2026-08-01")
    assert complete and session.failed_calls == 0
    assert session.denied == {"HRV"}


def test_clock_skew_neither_hammers_nor_fakes_a_key_expiry() -> None:
    issued: list[int] = []

    def token(req: httpx.Request) -> httpx.Response:
        issued.append(1)
        # Garmin's clock: a normal 24 h token. Ours runs two days ahead.
        claims = {"iat": int(NOW), "exp": int(NOW + 86400)}
        part = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip("=")
        return httpx.Response(200, text=f"eyJhbGciOiJSUzI1NiJ9.{part}.c2ln")

    clock = [NOW + 2 * 86400]
    c = GarminConnector(transport=httpx.MockTransport(token), clock=lambda: clock[0])
    for _ in range(10):
        c.token(KEY)
    assert len(issued) == 1
    assert c.key_expires_at(KEY) is None  # a 24 h token says nothing about the key


def test_expired_exp_without_iat_is_not_reissued_per_call() -> None:
    issued: list[int] = []

    def token(req: httpx.Request) -> httpx.Response:
        issued.append(1)
        return httpx.Response(200, text=jwt(NOW - 3600, len(issued)))

    c = GarminConnector(transport=httpx.MockTransport(token), clock=lambda: NOW)
    for _ in range(10):
        c.token(KEY)
    assert len(issued) == 1
    assert c.key_expires_at(KEY) is None


def test_replaced_key_keeps_its_own_token_and_expiry(connector: GarminConnector, server: FakeGarminServer) -> None:
    other = KEY[:-1] + "Z"
    server.token_lifetime = 1800
    connector.token(KEY)
    with pytest.raises(IntegrationError):
        connector.token(other)  # an old key still used by a running sync
    assert connector.key_expires_at(KEY) == int(NOW + 1800)
    assert connector.key_expires_at(other) is None
    assert connector.key_expires_at(None) is None


def test_profile_takes_the_latest_weight(connector: GarminConnector, server: FakeGarminServer) -> None:
    server.routes = {
        "/weight-service/weight/all/": _json(
            [
                {"calendarDate": "2026-07-30", "weight": 80500, "timestampGMT": 1},
                {"calendarDate": "2026-08-01", "weight": 80100, "bodyFat": 17.2, "timestampGMT": 2},
            ]
        )
    }
    assert connector.session(KEY).profile() == {"weight_kg": 80.1, "body_fat_percent": 17.2}


@pytest.mark.parametrize(("raw", "expected"), [("NONE", None), ("INVALID", None), ("LOW", "low"), ("POOR", "poor")])
def test_hrv_placeholder_statuses_are_dropped(raw: str, expected: str | None) -> None:
    assert garmin.normalize_hrv({"lastNightAvg": 50, "status": raw}).get("status") == expected
