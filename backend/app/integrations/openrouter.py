"""OpenRouter client restricted to Mistral models with strict privacy routing.

Every request carries provider preferences that
* only allow providers that do not train on prompts (``data_collection: deny``),
* optionally require Zero Data Retention endpoints (``zdr: true``),
* optionally pin the provider to Mistral AI itself (``only: ["mistral"]``),
* forbid silent fallbacks to other providers (``allow_fallbacks: false``).

No attribution headers (HTTP-Referer / X-Title) and no ``user`` identifier are
sent, so requests carry nothing that identifies the person.
"""

from __future__ import annotations

import base64
import contextlib
import json
import re
import time
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from .base import IntegrationError, as_dict, as_list, dig, integer, num, text

BASE_URL = "https://openrouter.ai/api/v1"
API_KEY_RE = re.compile(r"^sk-or-[A-Za-z0-9_-]{16,200}$")
MODEL_RE = re.compile(r"^mistralai/[a-z0-9._-]{1,80}$")


@dataclass(frozen=True)
class Privacy:
    zdr: bool = True
    only_mistral: bool = True

    def provider_block(self) -> dict[str, Any]:
        block: dict[str, Any] = {"data_collection": "deny", "allow_fallbacks": False}
        if self.zdr:
            block["zdr"] = True
        if self.only_mistral:
            block["only"] = ["mistral"]  # provider slug
        return block


def validate_model(model: str) -> str:
    if not MODEL_RE.fullmatch(model) or model.endswith(":free"):
        raise IntegrationError("Nur kostenpflichtige Mistral-Modelle (mistralai/…) sind erlaubt.")
    return model


def _error_message(resp: httpx.Response) -> IntegrationError:
    if resp.status_code in (401, 403):
        return IntegrationError("OpenRouter hat den API-Key abgelehnt.", auth=True)
    if resp.status_code == 402:
        return IntegrationError("Das OpenRouter-Guthaben reicht nicht aus.")
    if resp.status_code == 429:
        return IntegrationError("OpenRouter begrenzt gerade die Anfragen.", rate_limited=True)
    if resp.status_code == 404:
        return IntegrationError(
            "Kein Anbieter erfüllt die Datenschutz-Vorgaben für dieses Modell. "
            "Wähle ein anderes Mistral-Modell oder lockere die ZDR-Einstellung."
        )
    return IntegrationError(f"OpenRouter antwortete mit Status {resp.status_code}.")


MAX_RESPONSE_BYTES = 2 * 1024 * 1024  # model list / completion JSON
MAX_STREAM_BYTES = 4 * 1024 * 1024  # one streamed answer, including empty chunks while the model thinks
STREAM_DEADLINE_S = 180.0  # wall clock for a whole streamed answer

# Thinking counts against max_tokens. Models that cannot skip it get this much
# on top; otherwise nothing would be left for the answer.
THINKING_TOKENS = 8000
_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh", "max")  # least first
_MODELS_TTL_S = 24 * 3600
_RETRY_S = 600
# model -> (valid until, least thinking effort or None if it does not think); public data, shared by all clients
_effort_cache: dict[str, tuple[float, str | None]] = {}
_UNKNOWN = "unknown"
# Mistral models that accept pictures, best reader first; others follow, newest first.
_READERS = ("mistralai/mistral-large-4-0", "mistralai/mistral-medium-3-5", "mistralai/mistral-large-2512", "mistralai/mistral-small-2603")
_readers_cache: list[tuple[float, list[str]]] = []
READ_DEADLINE_S = 80.0


USAGE_FIELDS = {
    "total": "usage",
    "day": "usage_daily",
    "week": "usage_weekly",
    "month": "usage_monthly",
    "limit": "limit",
    "limit_remaining": "limit_remaining",
}


def _least_effort(model: dict[str, Any]) -> str | None:
    """The least thinking a model of the public list allows."""
    info = model.get("reasoning")
    if not isinstance(info, dict):
        return None
    offered = info.get("supported_efforts")
    efforts = [e for e in _EFFORTS if not isinstance(offered, list) or e in offered]
    if info.get("mandatory"):
        efforts = [e for e in efforts if e != "none"]
    elif "none" not in efforts:
        efforts.insert(0, "none")
    return efforts[0] if efforts else _UNKNOWN


def _answer_text(content: Any) -> str:
    """Plain text, or the text parts of a list of parts."""
    if isinstance(content, str):
        return content
    parts = [p.get("text") for p in as_list(content) if isinstance(p, dict) and p.get("type") == "text"]
    return "".join(p for p in parts if isinstance(p, str))


def _no_answer(finish: Any) -> IntegrationError:
    if finish == "length":
        return IntegrationError("Das Modell hat nur nachgedacht und nicht geantwortet. Wähle in den Einstellungen ein anderes Modell.")
    return IntegrationError("Das Modell lieferte keine Antwort. Versuche es noch einmal oder wähle ein anderes Modell.")


def _cost(reply: dict[str, Any]) -> float | None:
    return num(dig(reply, "usage", "cost"), 0, 1000)


def _json(raw: bytes) -> Any:
    try:
        return json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise IntegrationError("OpenRouter lieferte eine ungültige Antwort.") from exc


def _sse_data(chunks: Iterator[bytes]) -> Iterator[str]:
    """Yield the payload of each ``data:`` line of a server-sent event stream.

    Bytes are counted as they arrive (not per line), so a huge line without a
    newline or a slow drip cannot exceed the size or time budget.
    """
    deadline = time.monotonic() + STREAM_DEADLINE_S
    received = 0
    buf = b""
    for chunk in chunks:
        received += len(chunk)
        if received > MAX_STREAM_BYTES or time.monotonic() > deadline:
            raise IntegrationError("Die Antwort wurde wegen Länge oder Dauer abgebrochen.")
        buf += chunk
        *lines, buf = buf.split(b"\n")
        yield from _data_lines(lines)
    yield from _data_lines([buf])  # last line may lack a newline


def _data_lines(lines: list[bytes]) -> Iterator[str]:
    for raw in lines:
        line = raw.rstrip(b"\r").decode("utf-8", errors="replace")
        if line.startswith("data: "):  # everything else: SSE comments / keep-alives
            yield line[6:].strip()


class OpenRouterClient:
    def __init__(self, api_key: str, transport: httpx.BaseTransport | None = None) -> None:
        if not API_KEY_RE.fullmatch(api_key):
            raise IntegrationError("Der OpenRouter-API-Key hat ein ungültiges Format (sk-or-…).", auth=True)
        self.last_cost: float | None = None  # USD of the last completion, as reported by OpenRouter
        self._http = httpx.Client(
            base_url=BASE_URL,
            headers={"authorization": f"Bearer {api_key}", "content-type": "application/json"},
            timeout=httpx.Timeout(90.0, connect=10.0),
            transport=transport,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> OpenRouterClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _request(
        self, method: str, path: str, body: dict[str, Any] | None = None, deadline_s: float = STREAM_DEADLINE_S, read_s: float = 90.0
    ) -> bytes:
        """Non-streaming request whose response is capped in size and total time."""
        end = time.monotonic() + deadline_s
        try:
            with self._http.stream(
                method, path, json=body, timeout=httpx.Timeout(min(read_s, deadline_s), connect=min(10.0, deadline_s))
            ) as resp:
                if resp.status_code != 200:
                    raise _error_message(resp)  # the body is neither read nor needed
                buf = bytearray()
                for chunk in resp.iter_bytes():
                    buf += chunk
                    if time.monotonic() > end:
                        raise IntegrationError("OpenRouter antwortet zu langsam.")
                    if len(buf) > MAX_RESPONSE_BYTES:
                        raise IntegrationError("Die Antwort von OpenRouter ist unerwartet groß.")
                return bytes(buf)
        except httpx.HTTPError as exc:
            raise IntegrationError("OpenRouter ist nicht erreichbar.") from exc

    def validate(self) -> None:
        self._request("GET", "/key")

    def usage(self) -> dict[str, Any]:
        """Spending of this key in USD. No health data is involved."""
        d = as_dict(as_dict(_json(self._request("GET", "/key", deadline_s=8.0))).get("data"))
        out: dict[str, Any] = {k: num(d.get(f), 0, 1e6) for k, f in USAGE_FIELDS.items()}
        reset = text(d.get("limit_reset"), 20)
        out["limit_reset"] = reset if reset in ("daily", "weekly", "monthly") else None
        return out

    def mistral_models(self) -> list[dict[str, Any]]:
        raw = self._request("GET", "/models")
        models: list[dict[str, Any]] = []
        for m in as_list(as_dict(_json(raw)).get("data")):
            mid = text(m.get("id"), 100) if isinstance(m, dict) else None
            if not mid or not MODEL_RE.fullmatch(mid) or mid.endswith(":free"):
                continue
            _effort_cache[mid] = (time.monotonic() + _MODELS_TTL_S, _least_effort(m))
            pricing = as_dict(m.get("pricing"))
            models.append(
                {
                    "id": mid,
                    "name": text(m.get("name"), 100) or mid,
                    "created": integer(m.get("created"), 0, 10**11) or 0,
                    "images": "image" in as_list(dig(m, "architecture", "input_modalities")),
                    "context_length": integer(m.get("context_length"), 0, 10**8),
                    # USD per 1M tokens
                    "price_in": round((num(pricing.get("prompt"), 0, 1) or 0) * 1e6, 3),
                    "price_out": round((num(pricing.get("completion"), 0, 1) or 0) * 1e6, 3),
                }
            )
        models.sort(key=lambda x: int(x["created"]), reverse=True)
        return models

    def readers(self) -> list[str]:
        """Two models that can read a picture; looked up once a day."""
        if not _readers_cache or time.monotonic() > _readers_cache[0][0]:
            found = [m["id"] for m in self.mistral_models() if m["images"] and ":" not in m["id"]]
            found.sort(key=lambda x: _READERS.index(x) if x in _READERS else len(_READERS))
            _readers_cache[:] = [(time.monotonic() + (_MODELS_TTL_S if len(found) > 1 else _RETRY_S), found[:2])]
        return _readers_cache[0][1]

    def read_page(self, model: str, prompt: str, jpeg: bytes, privacy: Privacy) -> tuple[str | None, float | None]:
        """(text in the picture, cost); no text if it was cut off, which would hide missing values. May be called from several threads at once."""
        picture = {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()}}
        messages = [{"role": "user", "content": [{"type": "text", "text": prompt}, picture]}]
        body = self._body(model, messages, privacy, 6000, False) | {"temperature": 0}
        data = as_dict(_json(self._request("POST", "/chat/completions", body, deadline_s=READ_DEADLINE_S, read_s=READ_DEADLINE_S)))
        finish = dig(data, "choices", 0, "finish_reason")
        if data.get("error") or finish not in (None, "stop"):
            return None, _cost(data)
        copy = _answer_text(dig(data, "choices", 0, "message", "content"))
        return copy.encode("utf-8", "replace").decode(), _cost(data)

    def _effort(self, model: str) -> str | None:
        """Least thinking effort of ``model``; looked up once a day."""
        until, effort = _effort_cache.get(model, (0.0, _UNKNOWN))
        if time.monotonic() < until:
            return effort
        _effort_cache[model] = (time.monotonic() + _RETRY_S, effort)  # kept if the lookup fails
        with contextlib.suppress(IntegrationError):  # the request itself reports what is wrong
            self.mistral_models()
        return _effort_cache[model][1]

    def _body(self, model: str, messages: list[dict[str, Any]], privacy: Privacy, max_tokens: int, stream: bool) -> dict[str, Any]:
        effort = self._effort(validate_model(model))
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens if effort in (None, "none") else max_tokens + THINKING_TOKENS,
            "temperature": 0.4,
            "stream": stream,
            "provider": privacy.provider_block(),
        }
        if effort is not None:
            body["reasoning"] = {"exclude": True} if effort == _UNKNOWN else {"effort": effort, "exclude": True}
        return body

    def complete(self, model: str, messages: list[dict[str, str]], privacy: Privacy, max_tokens: int = 900) -> str:
        raw = self._request("POST", "/chat/completions", self._body(model, messages, privacy, max_tokens, False), read_s=STREAM_DEADLINE_S)
        data = as_dict(_json(raw))
        self.last_cost = _cost(data)
        if data.get("error"):
            raise IntegrationError("Das Modell hat einen Fehler gemeldet.")
        content = _answer_text(dig(data, "choices", 0, "message", "content"))
        if not content.strip():
            raise _no_answer(dig(data, "choices", 0, "finish_reason"))
        return content

    def stream(self, model: str, messages: list[dict[str, str]], privacy: Privacy, max_tokens: int = 1200) -> Iterator[str]:
        body = self._body(model, messages, privacy, max_tokens, True)
        answered, finish = False, None
        try:
            with self._http.stream("POST", "/chat/completions", json=body) as resp:
                if resp.status_code != 200:
                    raise _error_message(resp)  # the body is neither read nor needed
                for data in _sse_data(resp.iter_bytes()):
                    if data == "[DONE]":
                        break
                    try:
                        chunk = as_dict(json.loads(data))
                    except (ValueError, RecursionError):
                        continue
                    self.last_cost = _cost(chunk) if chunk.get("usage") else self.last_cost
                    if chunk.get("error"):
                        raise IntegrationError("Das Modell hat die Antwort abgebrochen.")
                    delta = dig(chunk, "choices", 0, "delta", "content")
                    finish = dig(chunk, "choices", 0, "finish_reason") or finish
                    if isinstance(delta, str) and delta:
                        answered = answered or bool(delta.strip())
                        yield delta
        except httpx.HTTPError as exc:
            raise IntegrationError("Die Verbindung zu OpenRouter wurde unterbrochen.") from exc
        if not answered:
            raise _no_answer(finish)
