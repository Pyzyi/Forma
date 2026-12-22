"""Scanned and photographed laboratory reports."""

from __future__ import annotations

import base64
import json
import struct
import zlib
from collections.abc import Iterator
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from app.api import labs as labs_api
from app.context import AppContext
from app.integrations import openrouter
from app.integrations.base import IntegrationError
from app.integrations.openrouter import OpenRouterClient, Privacy
from app.services import labs
from app.services.lab_parser import MAX_VALUES, parse
from app.services.labs import MAX_JPEG_BYTES, PdfError, clean_jpeg, compare, read_pdf, read_pictures, transcript_lines

from .pdf import make_jpeg, make_pdf, make_scan

OR_KEY = "sk-or-v1-abcdefghijklmnopqrstuvwxyz"
EXIF = b"\xff\xe1\x00\x12Exif\x00\x00GPS-ORT!!!"
COMMENT = b"\xff\xfe\x00\x08Praxis"
TABLE = "Leukozyten   6,1   /nl   4,0 - 10,0\nFerritin   91   ng/ml   30 - 400"


@pytest.fixture(autouse=True)
def _fresh() -> Iterator[None]:
    for limiter in (labs_api._read_limiter, labs_api._scan_limiter):
        limiter._hits.clear()
    openrouter._readers_cache.clear()
    yield
    openrouter._readers_cache.clear()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


# -- scanned PDFs ----------------------------------------------------------------


def test_scan_returns_the_pictures() -> None:
    photo = make_jpeg()
    gray = zlib.compress(bytes(range(200)) * 5 * 600)
    entries = b"/Width %d /Height %d /BitsPerComponent %d /ColorSpace %s /Filter %s"
    found = read_pdf(
        make_scan(
            [
                (entries % (800, 600, 8, b"/DeviceRGB", b"/DCTDecode"), photo),
                (entries % (1000, 600, 8, b"/DeviceGray", b"/FlateDecode"), gray),
                (entries % (1000, 600, 1, b"/DeviceGray", b"/CCITTFaxDecode"), b"fax"),
                (entries % (100, 60, 8, b"/DeviceGray", b"/FlateDecode"), gray),
                (entries % (1000, 900, 8, b"/DeviceGray", b"/FlateDecode"), gray),  # too few pixels
            ]
        )
    )
    assert found["values"] == []
    first, second = found["scans"]
    assert first == {"type": "image/jpeg", "data": _b64(photo), "rotate": 90}
    png = base64.b64decode(second["data"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">IIBB", png[16:26]) == (1000, 600, 8, 0)
    at = png.index(b"IDAT")
    pixels = zlib.decompress(png[at + 4 : at + 4 + int.from_bytes(png[at - 4 : at])])
    assert pixels == (b"\x00" + bytes(range(200)) * 5) * 600


def test_palette_mask_and_inverted_pictures() -> None:
    size = b"/Width 1000 /Height 600 /Filter /FlateDecode "
    bits = zlib.compress(b"\xf0" * 125 * 600)
    found = read_pdf(
        make_scan(
            [
                (size + b"/BitsPerComponent 8 /ColorSpace [/Indexed /DeviceRGB 1 <000000FFFFFF>]", zlib.compress(bytes([0, 1]) * 300_000)),
                (size + b"/ImageMask true /Decode [1 0]", bits),
                (size + b"/BitsPerComponent 8 /ColorSpace /DeviceCMYK", zlib.compress(bytes(2_400_000))),
            ]
        )
    )
    palette, mask = (base64.b64decode(s["data"]) for s in found["scans"])
    assert b"PLTE\x00\x00\x00\xff\xff\xff" in palette
    assert struct.unpack(">IIBB", mask[16:26]) == (1000, 600, 1, 0)
    at = mask.index(b"IDAT")
    assert zlib.decompress(mask[at + 4 : at + 4 + int.from_bytes(mask[at - 4 : at])])[:3] == b"\x00\x0f\x0f"


def test_many_large_pages_and_odd_ones() -> None:
    """Ten colour pages of 300 dpi: pixels must not pile up in memory."""
    size = b"/Width 2480 /Height 3508 /BitsPerComponent 8 /ColorSpace /DeviceRGB /Filter /FlateDecode"
    page = (size, zlib.compress(b"\xfe" * (2480 * 3508 * 3), 1))
    pdf = make_scan([page] * 6).replace(b"/Rotate 90", b"/Rotate /N", 1)
    found = read_pdf(pdf)
    assert [s["rotate"] for s in found["scans"]] == [0, 90, 90, 90, 90, 90]
    assert not found["truncated"]
    fax = (b"/Width 1000 /Height 1000 /BitsPerComponent 1 /ColorSpace /DeviceGray /Filter /CCITTFaxDecode", b"fax")
    found = read_pdf(make_scan([page, fax]))
    assert len(found["scans"]) == 1
    assert found["truncated"]


def test_huge_picture_is_skipped() -> None:
    entries = b"/Width 60000 /Height 60000 /BitsPerComponent 8 /ColorSpace /DeviceGray /Filter /FlateDecode"
    with pytest.raises(PdfError, match="Fotografiere"):
        read_pdf(make_scan([(entries, zlib.compress(bytes(1000)))]))


def test_long_report_says_so() -> None:
    line = "Test{}   5,0   mg/l   1 - 9"
    names = [line.format("".join(chr(97 + int(d)) for d in f"{i:03}")) for i in range(MAX_VALUES + 5)]
    pages = [names[i : i + 40] for i in range(0, len(names), 40)]
    assert parse(names)["truncated"]
    assert read_pdf(make_pdf(pages))["truncated"]


# -- pictures ---------------------------------------------------------------------


def test_jpeg_loses_everything_but_the_picture() -> None:
    assert clean_jpeg(make_jpeg(extra=EXIF + COMMENT) + b"TRAILER") == make_jpeg()


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"\xff\xd8",
        b"\x89PNG\r\n\x1a\n",
        make_jpeg()[:-2],
        make_jpeg()[:12],
        make_jpeg(width=5000),
        make_jpeg(height=0),
        b"\xff\xd8\xff\xe1\x00\x00" + make_jpeg()[2:],
        b"\xff\xd8\xff\xda\x00\x02\xff\xd9",
        make_jpeg() + b"\x00" * MAX_JPEG_BYTES,
    ],
)
def test_bad_jpeg(data: bytes) -> None:
    with pytest.raises(ValueError):
        clean_jpeg(data)


def test_metadata_after_the_picture_data() -> None:
    plain = make_jpeg()
    scan = plain[plain.index(b"\xff\xda") : -2]
    progressive = plain[:-2] + COMMENT + EXIF + scan + b"\xff\xd9"
    assert clean_jpeg(progressive) == plain[:-2] + scan + b"\xff\xd9"
    assert clean_jpeg(plain + make_jpeg(extra=EXIF)) == plain  # phones append a second picture
    assert clean_jpeg(make_jpeg(extra=b"\xff\xf0\x00\x06GEHE")) == plain


def _one(line: str) -> dict[str, Any]:
    row: dict[str, Any] = parse(transcript_lines(line))["values"][0]
    return row


@pytest.mark.parametrize(
    ("line", "comparator", "value", "unit"),
    [
        ("CRP &lt; 0,6 mg/l &lt; 5,0", "<", 0.6, "mg/l"),
        (r"CRP   $\lt$ 0,6   mg/l   $\lt$ 5", "<", 0.6, "mg/l"),
        (r"CRP   \(<\) 0,6   mg/l   0 - 5", "<", 0.6, "mg/l"),
        ("CRP   ⩽ 0,6   mg/l   0 - 5", "<", 0.6, "mg/l"),
        ("CRP   ‹ 0,6   mg/l   0 - 5", "<", 0.6, "mg/l"),
        (r"Ferritin   91   $\mu$g/l   30 - 400", None, 91, "µg/l"),
        ("LDL   <b>128</b>   mg/dl   < 116", None, 128, "mg/dl"),
        ("<tr><td>LDL</td><td>128</td><td>mg/dl</td><td>&lt; 116</td></tr>", None, 128, "mg/dl"),
        ("Leukozyten   6{,}1   /nl   4,0 - 10,0", None, 6.1, "/nl"),
    ],
)
def test_other_notations(line: str, comparator: str | None, value: float, unit: str) -> None:
    row = _one(line)
    assert (row["comparator"], row["value"], row["unit"]) == (comparator, value, unit)


@pytest.mark.parametrize("result", ["4,?", "4,x", "4,O", "4,", "4 ,1", "4?", r"4 \pm", "4 {x}"])
def test_half_read_numbers_are_marked(result: str) -> None:
    rows = parse(transcript_lines(f"Kalium   {result}   mmol/l   3,5 - 5,1"))["values"]
    assert all(r["hint"] for r in rows)


@pytest.mark.parametrize(
    "head",
    [
        "Urinstatus   Ergebnis   Einheit   Referenzbereich",
        "| Urin | Ergebnis | Einheit | Normbereich |",
        "Befund: Urin",
        "<b>Urin</b>",
        "Chemie im Urin",
    ],
)
@pytest.mark.parametrize("between", ["", "Blut   negativ", "Nierenepithelien   negativ", "Blut   +++", "Blut im Urin   +"])
def test_urine_never_becomes_blood(head: str, between: str) -> None:
    found = parse(
        transcript_lines(f"{head}\n{between}\nGlucose   15   mg/dl   < 20\nSerum   Ergebnis   Einheit\nGlucose   90   mg/dl   70 - 99")
    )
    urine, blood = found["values"]
    assert urine["marker"] is None and "Urin" in urine["hint"]
    assert blood["marker"] == "glucose" and blood["hint"] is None


def test_overlapping_photos() -> None:
    wrapped = "LDL/HDL-\nQuotient   2,3      < 3,5"
    lines = labs._joined([f"{TABLE}\n{wrapped}", f"{wrapped}\nTriglyceride   110   mg/dl   < 150"])
    names = [r["name"] for r in parse(lines)["values"]]
    assert names == ["Leukozyten", "Ferritin", "LDL/HDL-Quotient", "Triglyzeride"]
    blood, urine = "Kreatinin   0,9   mg/dl   0,7 - 1,2", "Urin\nKreatinin   0,9   mg/dl   0,7 - 1,2"
    assert len(parse(labs._joined([blood, urine]))["values"]) == 2


def test_wide_rows_are_not_cut_within_a_number() -> None:
    row = _one("LDL" + " " * 180 + "128   mg/dl" + " " * 104 + "< 116")
    assert row["ref_high"] == 116


def test_warnings_of_the_second_reading_count() -> None:
    assert _hints(TABLE, TABLE.replace("91", "91 97"))["Ferritin"]
    unclear = compare(parse(TABLE.splitlines()), parse([*TABLE.splitlines(), "Kalium 3,2 - 3,5 - 5,1 mmol/l"]))
    assert unclear["open_lines"] == ["Kalium 3,2 - 3,5 - 5,1 mmol/l"]


def test_markdown_answers_become_lines() -> None:
    raw = "```\n| Wert | Ergebnis | Einheit | Referenz |\n|---|:---:|---|---|\n| **Ferritin** | 91 | ng/ml | 30 - 400 |\n```"
    (row,) = parse(transcript_lines(raw))["values"]
    assert (row["marker"], row["value"], row["unit"], row["ref_low"], row["ref_high"]) == ("ferritin", 91, "ng/ml", 30, 400)


def _hints(first: str, second: str | None) -> dict[str, str | None]:
    found = compare(parse(first.splitlines()), parse(second.splitlines()) if second is not None else None)
    return {r["name"]: r["hint"] for r in found["values"]}


def test_two_readings() -> None:
    assert _hints(TABLE, TABLE) == {"Leukozyten": None, "Ferritin": None}
    assert "Zweite Lesung: 97 ng/ml (von 30 bis 400)" in str(_hints(TABLE, TABLE.replace("91", "97"))["Ferritin"])
    assert "Zweite Lesung" in str(_hints(TABLE, TABLE.replace("400", "40"))["Ferritin"])
    assert "Zweite Lesung" in str(_hints(TABLE, TABLE.replace("ng/ml", "mg/ml"))["Ferritin"])
    one = TABLE.splitlines()[0]
    assert _hints(TABLE, one)["Ferritin"] == _hints(one, TABLE)["Ferritin"] == "Nur in einer von zwei Lesungen erkannt"
    assert set(_hints(TABLE, None).values()) == {"Nur einmal gelesen"}


def test_day_only_if_both_agree() -> None:
    a, b = (parse([f"Entnahme: {d}.11.2025", *TABLE.splitlines()]) for d in (12, 13))
    assert compare(a, a)["day"] == "2025-11-12"
    assert compare(a, b)["day"] is None


# -- client ------------------------------------------------------------------------


def _model(name: str, *kinds: str) -> dict[str, Any]:
    return {"id": f"mistralai/{name}", "created": 1, "architecture": {"input_modalities": list(kinds)}}


MODELS = [
    _model("codestral", "text"),
    _model("mistral-small-2603", "text", "image"),
    _model("mistral-large-4-0", "text", "image"),
    _model("mistral-medium-3-5:batch", "text", "image"),
    _model("mistral-medium-3-5", "text", "image"),
]


def test_request_for_a_picture() -> None:
    sent: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": MODELS})
        sent.append(json.loads(req.content))
        finish = "stop" if len(sent) == 1 else "length"
        return httpx.Response(200, json={"choices": [{"message": {"content": TABLE}, "finish_reason": finish}], "usage": {"cost": 0.002}})

    with OpenRouterClient(OR_KEY, transport=httpx.MockTransport(handler)) as client:
        assert client.readers() == ["mistralai/mistral-large-4-0", "mistralai/mistral-medium-3-5"]
        assert client.read_page(client.readers()[0], "Lies", b"JPEG", Privacy()) == (TABLE, 0.002)
        assert client.read_page(client.readers()[0], "Lies", b"JPEG", Privacy()) == (None, 0.002)  # cut off, but paid for
    body = sent[0]
    assert body["provider"] == {"data_collection": "deny", "allow_fallbacks": False, "zdr": True, "only": ["mistral"]}
    assert "plugins" not in body  # the OCR plugin is exempt from zero data retention
    assert body["temperature"] == 0
    assert body["messages"][0]["content"][1]["image_url"]["url"] == "data:image/jpeg;base64," + _b64(b"JPEG")


class Readers:
    def __init__(self, answers: dict[str, str | None]) -> None:
        self.answers = answers

    def readers(self) -> list[str]:
        return list(self.answers)

    def read_page(self, model: str, prompt: str, jpeg: bytes, privacy: Any) -> tuple[str | None, float | None]:
        answer = self.answers[model]
        if answer is None:
            raise IntegrationError("kaputt")
        return answer, 0.01


def test_one_reader_may_fail() -> None:
    costs: list[float | None] = []
    found = read_pictures(Readers({"a": None, "b": TABLE}), None, [b"1", b"2"], costs.append, lambda: True)
    assert [c for c in costs if c] == [0.01, 0.01]
    assert [r["name"] for r in found["values"]] == ["Leukozyten", "Ferritin"]  # overlapping photos
    assert all(r["hint"] == "Nur einmal gelesen" for r in found["values"])
    with pytest.raises(IntegrationError, match="kaputt"):
        read_pictures(Readers({"a": None, "b": None}), None, [b"1"], costs.append, lambda: True)
    with pytest.raises(IntegrationError, match="kein Mistral-Modell"):
        read_pictures(Readers({}), None, [b"1"], costs.append, lambda: True)


def test_no_picture_is_sent_after_consent_is_withdrawn() -> None:
    with pytest.raises(IntegrationError, match="widerrufen"):
        read_pictures(Readers({"a": TABLE, "b": TABLE}), None, [b"1"] * 6, lambda _: None, lambda: False)


def test_day_needs_two_readings_and_one_date() -> None:
    text = f"Entnahme: 12.11.2025\n{TABLE}"

    def day(readers: dict[str, str | None]) -> Any:
        return read_pictures(Readers(readers), None, [b"1"], lambda _: None, lambda: True)["day"]

    assert day({"a": text, "b": text}) == "2025-11-12"
    assert day({"a": text, "b": None}) is None

    class Pages(Readers):
        def read_page(self, model: str, prompt: str, jpeg: bytes, privacy: Any) -> tuple[str | None, float | None]:
            return text.replace("2025", "2024") if jpeg == b"1" else text, 0.01

    assert read_pictures(Pages({"a": "", "b": ""}), None, [b"1", b"2"], lambda _: None, lambda: True)["day"] is None


# -- API ----------------------------------------------------------------------------


def _ready(client: TestClient, ctx: AppContext, auth: dict[str, str]) -> None:
    ctx.store.set_secret("openrouter_api_key", OR_KEY)
    client.put("/api/settings", json={"ai_consent": True, "ai_model": "mistralai/mistral-medium-3.1"}, headers=auth)


def test_scan_api(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    body = {"pictures": [_b64(make_jpeg(extra=EXIF))]}
    assert client.post("/api/labs/scan", json=body, headers=auth).status_code == 403  # no consent yet
    _ready(client, ctx, auth)
    r = client.post("/api/labs/scan", json=body, headers=auth)
    assert r.status_code == 200, r.text
    hints = {v["name"]: v["hint"] for v in r.json()["values"]}
    assert "Zweite Lesung: 97" in hints["Ferritin"]
    assert hints["TSH"] is None
    assert ctx.labs.overview()["reports"] == []  # nothing is stored
    assert any(e["event"] == "privacy.labs_pictures_sent" for e in ctx.store.get_audit())


def test_scan_api_rejects(client: TestClient, auth: dict[str, str], ctx: AppContext) -> None:
    _ready(client, ctx, auth)
    good = _b64(make_jpeg())
    bodies: tuple[Any, ...] = (
        {"pictures": [{}, {}]},
        {"pictures": []},
        {"pictures": [good] * 7},
        {"pictures": ["%%%"]},
        {"pictures": [_b64(b"GIF89a")]},
        {"x": 1},
        [],
    )
    for body in bodies:
        assert client.post("/api/labs/scan", json=body, headers=auth).status_code == 422
    labs_api._scan_limiter._hits.clear()
    assert client.post("/api/labs/scan", content=b"x", headers=auth | {"content-type": "image/jpeg"}).status_code == 415
    assert client.post("/api/labs/scan", json={"pictures": [good]}).status_code == 403
    big = b'{"pictures":["' + b"A" * (10 * 1024 * 1024) + b'"]}'
    assert client.post("/api/labs/scan", content=big, headers=auth | {"content-type": "application/json"}).status_code == 413
    with labs_api._one_at_a_time(labs_api._scanning):
        assert client.post("/api/labs/scan", json={"pictures": [good]}, headers=auth).status_code == 429


def test_scan_needs_a_session(client: TestClient) -> None:
    assert client.post("/api/labs/scan", json={"pictures": [_b64(make_jpeg())]}).status_code == 401
