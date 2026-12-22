"""Hevy and OpenRouter HTTP clients against a mocked transport (no network)."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from app.integrations.base import IntegrationError
from app.integrations.hevy import MAX_PAGES, HevyClient
from app.integrations.openrouter import OpenRouterClient, Privacy

HEVY_KEY = "abcd-efgh-ijkl-mnop-qrst"
OR_KEY = "sk-or-v1-" + "a" * 32

Handler = Callable[[httpx.Request], httpx.Response]


def hevy(handler: Handler) -> HevyClient:
    return HevyClient(HEVY_KEY, transport=httpx.MockTransport(handler))


def openrouter(handler: Handler) -> OpenRouterClient:
    return OpenRouterClient(OR_KEY, transport=httpx.MockTransport(handler))


def _workout(i: int) -> dict[str, Any]:
    return {"id": f"w{i}", "title": "W", "start_time": "2024-01-01T10:00:00Z", "end_time": "2024-01-01T11:00:00Z", "exercises": []}


# -- Hevy -----------------------------------------------------------------------


@pytest.mark.parametrize("key", ["short", "has space in it 12345", "a" * 129, "valid-looking-key-123\n", ""])
def test_hevy_rejects_malformed_key(key: str) -> None:
    with pytest.raises(IntegrationError) as exc:
        HevyClient(key)
    assert exc.value.auth


def test_hevy_sends_key_header_and_no_redirects() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"workout_count": 1})

    with hevy(handler) as c:
        c.validate()
    assert seen[0].headers["api-key"] == HEVY_KEY
    assert seen[0].url.host == "api.hevyapp.com"


def test_hevy_pagination_stops_at_page_count() -> None:
    pages: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        page = int(req.url.params["page"])
        pages.append(page)
        return httpx.Response(200, json={"page": page, "page_count": 3, "workouts": [_workout(page)]})

    with hevy(handler) as c:
        ids = [w[0] for w in c.workouts()]
    assert pages == [1, 2, 3]
    assert ids == ["hevy:w1", "hevy:w2", "hevy:w3"]


def test_hevy_pagination_stops_on_empty_page() -> None:
    pages: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        page = int(req.url.params["page"])
        pages.append(page)
        return httpx.Response(200, json={"page_count": 99, "workouts": [_workout(1)] if page == 1 else []})

    with hevy(handler) as c:
        assert len(list(c.workouts())) == 1
    assert pages == [1, 2]


def test_hevy_pagination_hard_cap() -> None:
    calls = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        calls[0] += 1
        return httpx.Response(200, json={"page_count": 10**12, "workouts": [_workout(calls[0])]})

    with hevy(handler) as c:
        list(c.workouts())
    assert calls[0] == MAX_PAGES


def test_hevy_large_page_count_is_followed() -> None:
    # Regression: a page_count above MAX_PAGES used to be treated as 0 (stop after page 1).
    calls = [0]

    def handler(req: httpx.Request) -> httpx.Response:
        calls[0] += 1
        return httpx.Response(200, json={"page_count": 600, "workouts": [_workout(1)] if calls[0] < 4 else []})

    with hevy(handler) as c:
        list(c.workouts())
    assert calls[0] == 4


@pytest.mark.parametrize("items", [None, "x", {"a": 1}, 5])
def test_hevy_pagination_wrong_item_type(items: Any) -> None:
    with hevy(lambda req: httpx.Response(200, json={"page_count": 5, "workouts": items})) as c:
        assert list(c.workouts()) == []


@pytest.mark.parametrize(
    ("status", "flag"),
    [(401, "auth"), (403, "auth"), (429, "rate_limited"), (500, None), (302, None)],
)
def test_hevy_error_statuses(status: int, flag: str | None) -> None:
    with (
        hevy(lambda req: httpx.Response(status, headers={"location": "https://evil.example"})) as c,
        pytest.raises(IntegrationError) as exc,
    ):
        c.validate()
    if flag:
        assert getattr(exc.value, flag)
    assert HEVY_KEY not in str(exc.value)


def test_hevy_404_is_empty() -> None:
    with hevy(lambda req: httpx.Response(404)) as c:
        assert c.templates() == []


@pytest.mark.parametrize("body", [b"<html>", b"[1,2]", b"null", b""])
def test_hevy_non_json_or_non_object(body: bytes) -> None:
    with hevy(lambda req: httpx.Response(200, content=body)) as c, pytest.raises(IntegrationError):
        c.validate()


def test_hevy_network_error() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("boom")

    with hevy(handler) as c, pytest.raises(IntegrationError):
        c.validate()


def test_hevy_events() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(
            200,
            json={
                "page_count": 1,
                "events": [
                    {"type": "updated", "workout": _workout(1)},
                    {"type": "deleted", "id": "w2", "deleted_at": "2024-01-02T00:00:00Z"},
                    {"type": "deleted", "id": None},
                    {"type": "updated", "workout": "garbage"},
                    "garbage",
                ],
            },
        )

    with hevy(handler) as c:
        updated, deleted = c.workout_events("2024-01-01T00:00:00Z")
    assert [u[0] for u in updated] == ["hevy:w1"]
    assert deleted == ["hevy:w2"]
    assert seen[0].url.params["since"] == "2024-01-01T00:00:00Z"


# -- OpenRouter --------------------------------------------------------------------


@pytest.mark.parametrize("key", ["sk-1234567890abcdefghij", "sk-or-short", "sk-or-" + "a" * 20 + "\n", "sk-or-" + "a" * 20 + " x"])
def test_openrouter_rejects_malformed_key(key: str) -> None:
    with pytest.raises(IntegrationError):
        OpenRouterClient(key)


def test_openrouter_request_is_privacy_preserving() -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

    with openrouter(handler) as c:
        assert c.complete("mistralai/mistral-small", [{"role": "user", "content": "hi"}], Privacy()) == "ok"
    lookup, req = seen  # the public model list, without any data, then the question
    assert lookup.method == "GET" and lookup.url.path.endswith("/models") and not lookup.content
    body = json.loads(req.content)
    assert body["provider"] == {"data_collection": "deny", "allow_fallbacks": False, "zdr": True, "only": ["mistral"]}
    assert "user" not in body
    assert "http-referer" not in req.headers and "x-title" not in req.headers
    assert req.headers["authorization"] == f"Bearer {OR_KEY}"


def test_openrouter_complete_rejects_foreign_model() -> None:
    with openrouter(lambda req: httpx.Response(200, json={})) as c, pytest.raises(IntegrationError):
        c.complete("openai/gpt-4o", [], Privacy())


@pytest.mark.parametrize(
    ("status", "flag"),
    [(401, "auth"), (403, "auth"), (429, "rate_limited"), (402, None), (404, None), (500, None)],
)
def test_openrouter_error_statuses(status: int, flag: str | None) -> None:
    with openrouter(lambda req: httpx.Response(status, json={"error": {"message": "x"}})) as c:
        for call in (c.validate, c.mistral_models, lambda: c.complete("mistralai/m", [], Privacy())):
            with pytest.raises(IntegrationError) as exc:
                call()
            if flag:
                assert getattr(exc.value, flag)


@pytest.mark.parametrize(
    "body",
    [
        b"not json",
        b"[]",
        b"null",
        b'{"choices": []}',
        b'{"choices": "x"}',
        b'{"choices": [null]}',
        b'{"choices": [{"message": {"content": 5}}]}',
        b'{"error": {"message": "boom"}}',
    ],
)
def test_openrouter_complete_malformed(body: bytes) -> None:
    with openrouter(lambda req: httpx.Response(200, content=body)) as c, pytest.raises(IntegrationError):
        c.complete("mistralai/m", [], Privacy())


def test_openrouter_models_filtered_and_sorted() -> None:
    data = {
        "data": [
            {"id": "openai/gpt-4o", "created": 9},
            {"id": "mistralai/free-one:free", "created": 8},
            {"id": "mistralai/old", "created": 1, "pricing": {"prompt": "0.000001", "completion": "0.000003"}},
            {"id": "mistralai/new", "created": 5, "pricing": "garbage"},
            {"id": "mistralai/Bad Name"},
            "garbage",
        ]
    }
    with openrouter(lambda req: httpx.Response(200, json=data)) as c:
        models = c.mistral_models()
    assert [m["id"] for m in models] == ["mistralai/new", "mistralai/old"]
    assert models[1]["price_in"] == 1.0 and models[1]["price_out"] == 3.0
    assert models[0]["price_in"] == 0


@pytest.mark.parametrize("body", [b"[]", b"null", b'{"data": "x"}', b'{"data": [null, 1]}'])
def test_openrouter_models_wrong_shape(body: bytes) -> None:
    with openrouter(lambda req: httpx.Response(200, content=body)) as c:
        assert c.mistral_models() == []


def test_openrouter_models_non_json() -> None:
    with openrouter(lambda req: httpx.Response(200, content=b"<html>")) as c, pytest.raises(IntegrationError):
        c.mistral_models()


def _sse(*lines: str) -> bytes:
    return "\n".join(lines).encode()


def test_openrouter_stream_parses_deltas_and_stops_at_done() -> None:
    body = _sse(
        ": OPENROUTER PROCESSING",
        "",
        'data: {"choices":[{"delta":{"content":"Hal"}}]}',
        'data: {"choices":[{"delta":{"content":"lo"}}]}',
        "data: not json",
        "data: 42",
        'data: {"choices":[null]}',
        'data: {"choices":[{"delta":{}}]}',
        "data: [DONE]",
        'data: {"choices":[{"delta":{"content":"after done"}}]}',
    )
    with openrouter(lambda req: httpx.Response(200, content=body)) as c:
        assert "".join(c.stream("mistralai/m", [], Privacy())) == "Hallo"


def test_openrouter_stream_error_chunk() -> None:
    body = _sse('data: {"choices":[{"delta":{"content":"Teil"}}]}', 'data: {"error":{"message":"provider died"}}')
    with openrouter(lambda req: httpx.Response(200, content=body)) as c:
        gen = c.stream("mistralai/m", [], Privacy())
        assert next(gen) == "Teil"
        with pytest.raises(IntegrationError):
            next(gen)


@pytest.mark.parametrize(("status", "flag"), [(401, "auth"), (429, "rate_limited"), (500, None)])
def test_openrouter_stream_http_error(status: int, flag: str | None) -> None:
    with openrouter(lambda req: httpx.Response(status, content=b"{}")) as c, pytest.raises(IntegrationError) as exc:
        list(c.stream("mistralai/m", [], Privacy()))
    if flag:
        assert getattr(exc.value, flag)


def test_openrouter_stream_network_error() -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with openrouter(handler) as c, pytest.raises(IntegrationError):
        list(c.stream("mistralai/m", [], Privacy()))


def test_openrouter_oversized_response_is_rejected() -> None:
    from app.integrations import openrouter as mod

    big = b'{"data": [' + b'{"id": "x"},' * 300_000 + b'{"id": "y"}]}'
    assert len(big) > mod.MAX_RESPONSE_BYTES
    client = openrouter(lambda _req: httpx.Response(200, content=big))
    with pytest.raises(IntegrationError, match="groß"):
        client.mistral_models()


def test_openrouter_stream_is_capped() -> None:
    from app.integrations import openrouter as mod

    chunk = json.dumps({"choices": [{"delta": {"content": "a" * 1000}}]})
    body = ("".join(f"data: {chunk}\n\n" for _ in range(5000))).encode()
    assert len(body) > mod.MAX_STREAM_BYTES
    client = openrouter(lambda _req: httpx.Response(200, content=body))
    with pytest.raises(IntegrationError, match="abgebrochen"):
        for _ in client.stream("mistralai/mistral-medium-3.1", [{"role": "user", "content": "x"}], Privacy()):
            pass


def test_sse_parser_caps_lines_without_newline() -> None:
    from app.integrations import openrouter as mod

    seen = [0]

    def chunks() -> Iterator[bytes]:
        while True:  # endless line without a newline
            seen[0] += 1
            yield b"x" * 65536

    with pytest.raises(IntegrationError, match="abgebrochen"):
        list(mod._sse_data(chunks()))
    assert seen[0] * 65536 <= mod.MAX_STREAM_BYTES + 65536  # stopped at the budget, not at a newline


def test_sse_parser_splits_lines_across_chunks() -> None:
    from app.integrations import openrouter as mod

    parts = [b'data: {"a"', b": 1}\r\n: keep-alive\n\nda", b"ta: [DONE]"]
    assert list(mod._sse_data(iter(parts))) == ['{"a": 1}', "[DONE]"]


def test_hevy_oversized_response_is_rejected() -> None:
    from app.integrations import hevy as mod

    big = b'{"workouts": [], "pad": "' + b"x" * (mod.MAX_RESPONSE_BYTES + 10) + b'"}'
    client = hevy(lambda _req: httpx.Response(200, content=big))
    with pytest.raises(IntegrationError, match="groß"):
        client.validate()
