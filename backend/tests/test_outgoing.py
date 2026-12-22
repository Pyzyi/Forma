"""What really leaves the server: the coach against a recorded AI provider."""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.context import AppContext
from app.integrations.openrouter import OpenRouterClient

from .conftest import connect_all

KEY = "sk-or-v1-abcdefghijklmnopqrstuvwxyz"
PLAN, FOOD, FOUND = "## Trainingsplan", "## Ernährung", "## Zusammenhänge"
SECRETS = (
    "GeheimName",
    "1991-03-07",
    "GeheimKnie",
    "GeheimNotiz",
    "GeheimLabor",
    "Ferritin",
    "777.5",
    "777,5",
    "77.5",
    "77,5",
    "mfang",
    "GeheimMahl",
)
RELATIONS = [
    {"title": "Schlafdauer und Kraft", "grade": "stark", "days": 60, "text": "FundOhneEssen", "nutrition": False},
    {"title": "Eiweiß und Kraft", "grade": "stark", "days": 60, "text": "FundMitEssen", "nutrition": True},
]


@pytest.fixture
def sent(client: TestClient, ctx: AppContext, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """A filled account whose AI requests end at a recorder instead of OpenRouter."""
    out: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if request.method != "POST":
            return httpx.Response(200, json={"data": []})
        out.append(request)
        if json.loads(request.content)["stream"]:
            chunk = {"choices": [{"delta": {"content": "KiMarker"}, "finish_reason": "stop"}]}
            return httpx.Response(200, text=f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n")
        brief = {"headline": "Kopf", "status": "Text", "recommendation": "Lauf", "focus": []}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(brief)}, "finish_reason": "stop"}]})

    client.headers.update(auth)
    connect_all(client, auth)
    ctx.sync.backfill_days = 7
    ctx.sync.run()
    assert client.post("/api/connections/openrouter", json={"api_key": KEY}).status_code == 200
    values = {"nickname": "GeheimName", "birth_date": "1991-03-07", "limitations": "GeheimKnie"}
    assert client.put("/api/profile", json={"values": values}).status_code == 200
    plan = {"kind": "sequence", "sequence": ["demo-push", "demo-pull", "demo-legs"]}
    assert client.put("/api/training/plan", json=plan).status_code == 200
    body = {"day": date.today().isoformat(), "values": {"waist_cm": 77.5}, "note": "GeheimNotiz"}
    assert client.post("/api/body/entries", json=body).status_code == 200
    rows = [f"{date.today() - timedelta(days=d)},GeheimMahl,2200,70,250,150" for d in range(1, 8)]
    file = "\n".join(("Date,Meal,Calories,Fat (g),Carbohydrates (g),Protein (g)", *rows)).encode()
    r = client.post("/api/nutrition/import", content=file, headers={"content-type": "application/octet-stream"})
    assert r.status_code == 200, r.text
    lab = {"name": "Ferritin", "value": 777.5, "unit": "ng/ml"}
    r = client.post("/api/labs", json={"day": date.today().isoformat(), "note": "GeheimLabor", "values": [lab]})
    assert r.status_code == 200, r.text
    monkeypatch.setattr(ctx.coach.insights, "relations", lambda: {"found": RELATIONS})
    monkeypatch.setattr(ctx.integrations, "openrouter", lambda key: OpenRouterClient(key, transport=httpx.MockTransport(answer)))
    return out


def ask(client: TestClient, sent: list[httpx.Request], message: str = "Hallo") -> str:
    sent.clear()
    r = client.post("/api/coach/chat", json={"message": message})
    assert r.status_code == 200 and json.loads(r.text.strip().splitlines()[-1]) == {"done": True}, r.text
    assert len(sent) == 1
    return sent[0].content.decode()


def text_of(raw: str) -> str:
    return "\n".join(m["content"] for m in json.loads(raw)["messages"])


def share(client: TestClient, **what: bool | None) -> None:
    assert client.put("/api/settings", json={f"ai_{k}": v for k, v in what.items()}).status_code == 200


def test_nothing_leaves_without_consent(client: TestClient, sent: list[httpx.Request]) -> None:
    for path, body in (("chat", {"message": "Hallo"}), ("brief", None)):
        assert client.post(f"/api/coach/{path}", json=body).status_code == 403
    assert sent == []


def test_only_shared_data_leaves(client: TestClient, sent: list[httpx.Request]) -> None:
    share(client, consent=True)
    cases: list[tuple[dict[str, bool], set[str]]] = [
        ({}, set()),
        ({"share_plan": True}, {PLAN}),
        ({"share_plan": False, "share_nutrition": True}, {FOOD}),
        ({"share_nutrition": False, "share_insights": True}, {FOUND, "FundOhneEssen"}),
        ({"share_nutrition": True}, {FOOD, FOUND, "FundOhneEssen", "FundMitEssen"}),
        ({"share_nutrition": False, "share_insights": False}, set()),
    ]
    for change, expected in cases:
        if change:
            share(client, **change)
        got = text_of(ask(client, sent))
        assert {x for x in (PLAN, FOOD, FOUND, "FundOhneEssen", "FundMitEssen") if x in got} == expected, change


def test_private_data_never_leaves(client: TestClient, sent: list[httpx.Request]) -> None:
    share(client, consent=True, share_plan=True, share_nutrition=True, share_insights=True)
    chat = ask(client, sent)
    sent.clear()
    assert client.post("/api/coach/brief").status_code == 200
    for raw in (chat, sent[0].content.decode()):
        got = text_of(raw)
        assert FOOD in got  # the request does carry the shared data
        assert [x for x in SECRETS if x in got] == []


def test_withdrawal_also_covers_the_history(client: TestClient, sent: list[httpx.Request]) -> None:
    share(client, consent=True, share_nutrition=True)
    ask(client, sent, "FrageZurErnährung")
    assert "FrageZurErnährung" in text_of(ask(client, sent))
    share(client, share_nutrition=False)
    got = text_of(ask(client, sent, "Neu"))
    assert "FrageZurErnährung" not in got and "KiMarker" not in got and "Neu" in got


def test_request_forces_privacy_settings(client: TestClient, sent: list[httpx.Request]) -> None:
    share(client, consent=True)
    raw: dict[str, Any] = json.loads(ask(client, sent))
    assert str(sent[0].url) == "https://openrouter.ai/api/v1/chat/completions"
    assert raw["provider"] == {"data_collection": "deny", "allow_fallbacks": False, "zdr": True, "only": ["mistral"]}
    assert set(raw) <= {"model", "messages", "max_tokens", "temperature", "stream", "provider", "reasoning"}
    assert raw["model"].startswith("mistralai/")
    assert {k.lower() for k in sent[0].headers} & {"cookie", "referer", "x-title", "http-referer"} == set()
