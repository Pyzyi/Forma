"""Laboratory reports: parser, isolated PDF reader, API and privacy."""

from __future__ import annotations

import json
import zlib
from collections.abc import Iterator
from datetime import date, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter

from app.api import labs as labs_api
from app.context import AppContext
from app.integrations.base import IntegrationError
from app.services import labs
from app.services.lab_catalog import MARKERS, find_marker, normal, tidy_unit, unit_key
from app.services.lab_parser import find_day, parse, parse_line, shareable
from app.services.labs import PdfError, parse_assigned, read_pdf, status

from .conftest import PASSWORD, Env
from .pdf import REPORT, make_pdf

OR_KEY = "sk-or-v1-abcdefghijklmnopqrstuvwxyz"


@pytest.fixture(autouse=True)
def _fresh_limiter() -> Iterator[None]:
    labs_api._read_limiter._hits.clear()
    yield
    labs_api._read_limiter._hits.clear()


# -- catalogue ------------------------------------------------------------------


def test_no_name_means_two_markers() -> None:
    seen: dict[str, str] = {}
    for key, m in MARKERS.items():
        for name in (m.label, *m.aliases):
            assert seen.setdefault(normal(name), key) == key, name


@pytest.mark.parametrize("name", ["LDL/HDL-Quotient", "Glucose im Urin", "Non HDL Rest", "", "Leukozyten (Urin)"])
def test_similar_names_do_not_match(name: str) -> None:
    assert find_marker(name) is None


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("G/l", "/nl"),
        ("10^9/l", "Tsd/µl"),
        ("x10³/µl", "/nl"),
        ("Mio/µl", "T/l"),
        ("ng/ml", "ug/l"),
        ("pg/ml", "ng/L"),
        ("µIU/ml", "mU/l"),
        ("mg/dL", "mg/dl"),
    ],
)
def test_units_with_the_same_value(a: str, b: str) -> None:
    assert unit_key(a) == unit_key(b)


@pytest.mark.parametrize(
    ("a", "b"), [("G/l", "g/l"), ("nmol/l", "ng/ml"), ("mg/dl", "mmol/l"), ("%", "mmol/mol"), ("/µl", "/nl"), ("mg/l", "mg/dl")]
)
def test_units_that_must_stay_apart(a: str, b: str) -> None:
    assert unit_key(a) != unit_key(b)


def test_tidy_unit() -> None:
    assert [tidy_unit(u) for u in ("mg/dL", "ug/l", "U/L", "tsd/µl", "mmol/mol Hb", "G/L")] == [
        "mg/dl",
        "µg/l",
        "U/l",
        "Tsd/µl",
        "mmol/mol",
        "G/l",
    ]


# -- lines ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("Leukozyten 5.8 /nl 4.0 - 10.0", ("leukocytes", None, 5.8, "/nl", 4.0, 10.0)),
        ("Leukozyten  6.200 /µl 4.000 - 10.000", ("leukocytes", None, 6200, "/µl", 4000, 10000)),
        ("Kreatinin mg/dl 0,70-1,20 1,02", ("creatinine", None, 1.02, "mg/dl", 0.7, 1.2)),
        ("CRP <0,6 mg/l < 5,0", ("crp", "<", 0.6, "mg/l", None, 5.0)),
        ("CRP < 0,6 mg/l 0-5", ("crp", "<", 0.6, "mg/l", 0.0, 5.0)),
        ("Vitamin D3 (25-OH) i.S. 18,4 µg/l 30 – 70", ("vitamin_d", None, 18.4, "µg/l", 30, 70)),
        ("25-OH-Vitamin D 62 nmol/l 75-250", ("vitamin_d", None, 62, "nmol/l", 75, 250)),
        ("HbA1c (IFCC) 33 mmol/mol Hb < 39", ("hba1c", None, 33, "mmol/mol", None, 39)),
        ("GPT (ALAT) 28 U/L bis 50", ("alt", None, 28, "U/l", None, 50)),
        ("GOT 45 U/l H <40", ("ast", None, 45, "U/l", None, 40)),
        ("Harnstoff - 14 mg/dl 17 - 43", ("urea", None, 14, "mg/dl", 17, 43)),
        ("Neutrophile abs. 3,2 10^9/l 1,8-7,7", ("neutrophils", None, 3.2, "10^9/l", 1.8, 7.7)),
        ("Omega-3-Index 6,2 % 8 - 11", (None, None, 6.2, "%", 8, 11)),
        ("INR 1,0 0,9-1,15", ("inr", None, 1.0, "", 0.9, 1.15)),
        ("TSH 1.234 µU/ml 0.27-4.20", ("tsh", None, 1.234, "µU/ml", 0.27, 4.2)),
        ("Holo-TC 88 pmol/l > 50", ("holo_tc", None, 88, "pmol/l", 50, None)),
    ],
)
def test_clear_lines(line: str, expected: tuple[Any, ...]) -> None:
    row = parse_line(line)
    assert row is not None
    assert (row["marker"], row["comparator"], row["value"], row["unit"], row["ref_low"], row["ref_high"], row["hint"]) == (
        *expected,
        None,
    )


@pytest.mark.parametrize(
    ("line", "value"),
    [
        ("LDL mg/dl < 116 131", 131),  # range before result
        ("Glucose 95 mg/dl 74-106 88", 95),  # previous result in the last column
        ("Ferritin 74", None),  # neither unit nor range: not a result
        ("Kreatinin 102 mg/dl 0,70-1,20", 102),  # lost comma
        ("Kalium 4,1 3,5-5,1", 4.1),  # unit missing
    ],
)
def test_doubtful_lines_are_marked(line: str, value: float | None) -> None:
    row = parse_line(line)
    if value is None:
        assert row is None
    else:
        assert row and row["value"] == value and row["hint"]


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("CK MB 12 U/l < 24", "CK MB"), ("Kreatinin im Urin 120 mg/dl 40-260", "Kreatinin im Urin"), ("PSA frei 0,3 ng/ml", "PSA frei"),
        ("CA 125 22 U/ml < 35", "CA 125"), ("CA 19-9 12 U/ml < 37", "CA 19-9"), ("17-OH-Progesteron 1,2 ng/ml < 2,0", "17-OH-Progesteron"),
        ("Kreatinin Clearance 110 ml/min 95-160", "Kreatinin Clearance"), ("Tg 12,3 ng/ml < 55", "Tg"), ("TSH Rezeptor Antikörper 0,8 U/l < 1,8", "TSH Rezeptor Antikörper"),
    ],
)  # fmt: skip
def test_similar_tests_keep_their_own_name(line: str, name: str) -> None:
    row = parse_line(line)
    assert row and (row["marker"], row["name"], row["hint"]) == (None, name, None)


@pytest.mark.parametrize(
    ("line", "marker", "value"),
    [
        ("Hämoglobin A1c 5,2 % 4,0-6,0", "hba1c", 5.2), ("Cholesterin LDL 131 mg/dl < 160", "ldl", 131), ("Hämoglobin 15,1g/dl 13,5-17,2", "hemoglobin", 15.1),
        ("Leukozyten 103 /µl < 1000", "leukocytes", 103), ("Cortisol 8 Uhr 12,3 µg/dl 4,8-19,5", "cortisol", 12.3), ("TG 90 mg/dl < 150", "triglycerides", 90),
        ("HÄMOGLOBIN 151 G/L 135-172", "hemoglobin", 151), ("Glucose nüchtern 92 mg/dl 74-99", "glucose", 92),
    ],
)  # fmt: skip
def test_variants_of_known_names(line: str, marker: str, value: float) -> None:
    row = parse_line(line)
    assert row and (row["marker"], row["value"], row["hint"]) == (marker, value, None)


@pytest.mark.parametrize(
    "line",
    [
        "Hämoglobin g/dl 11,1 - 13,5 - 17,2", "CRP folgt mg/l < 5,0", "CRP mg/l < 5,0", "TSH folgt mU/l 0,27-4,20 1,85", "Base Excess -2,3 mmol/l -2,0 - 3,0",
        "Frauen > 45 mg/dl", "Zielwert < 70 mg/dl", "HbA1c ab 6,5 % Diabetes",
    ],
)  # fmt: skip
def test_lines_without_a_sure_result(line: str) -> None:
    assert parse_line(line) is None


@pytest.mark.parametrize(
    "line",
    [
        "Ferritin 220 ng/ml Frauen 13-150 Männer 30-400", "GPT 42 U/l w: < 35 m: < 50", "Beta-HCG 1.250 U/l < 5,0", "CRP 1.050 mg/l < 5,0",
        "Hämoglobin 15,1 g/dl 13,5-17,2 CRP < 0,6 mg/l < 5,0", "eGFR > 60 ml/min",
    ],
)  # fmt: skip
def test_ambiguous_ranges_and_dots_are_marked(line: str) -> None:
    row = parse_line(line)
    assert row and row["hint"]


def test_context_of_several_lines() -> None:
    def rows(*lines: str) -> list[tuple[Any, ...]]:
        return [(r["marker"], r["value"], r["hint"]) for r in parse(list(lines))["values"]]

    assert rows("LDL-", "Cholesterin 131 mg/dl < 160", "Freies", "Testosteron 8,5 pg/ml 7-20") == [
        ("ldl", 131, None),
        ("free_testosterone", 8.5, None),
    ]
    assert rows("24h-Urin", "Kreatinin 120 mg/dl 40-260", "Elektrolyte", "Kalium 4,2 mmol/l 3,5-5,1") == [
        (None, 120, "Steht im Abschnitt Urin"),
        ("potassium", 4.2, None),
    ]
    assert rows("Bitte die Urinprobe vor Abgabe beschriften.", "Glucose 92 mg/dl 74-106") == [("glucose", 92, None)]
    assert rows("Hämoglobin 13,1 g/dl m: 13,5 - 17,2", "w: 12,0 - 16,0") == [("hemoglobin", 13.1, "Mehrere Referenzbereiche")]
    assert rows("Parameter Ergebnis Einheit Referenz Vorwert", "Ferritin µg/l 30 - 400 74") == [("ferritin", 74, "Ergebnis oder Vorwert?")]
    assert rows("Parameter Referenz Einheit Ergebnis", "LDL < 116 mg/dl 131", "CRP < 5,0 mg/l < 0,6") == [
        ("ldl", 131, None),
        ("crp", 0.6, None),
    ]
    assert rows("Patient nüchtern: ja", "Glukose nüchtern 92 mg/dl 74-99") == [("glucose", 92, None)]


def test_long_reports_say_that_they_were_cut() -> None:
    out = parse([f"Wert{chr(65 + i // 26)}{chr(65 + i % 26)} 5 mg/l < 9" for i in range(170)])
    assert len(out["values"]) == 150 and out["truncated"]


@pytest.mark.parametrize(
    "line",
    [
        "Hr. Meier Kalium 6,1 mmol/l", "K. Müller Zimmer 12", "Quick, Anna 12", "Mustermann, Erika 5-6 mg/l", "Muster 01/02/1980 5-6 mg/l", "Muster *80 5-6 %",
        "Musterweg 5 5-6 %", "Kalium A123 456 789 5-6 mg/l", "Patient: Mustermann, Erika 5 mg/l", "geb. 01.02.1980 Glucose 95 mg/dl", "Musterstraße 5 12345 Musterstadt", "Dr. med. Beispiel 5 %",
        "Auftrag-Nr. 4711 5 mg/l", "Tel. 0123 456", "info@example.org 5 %", "Versichertennummer A123 5 g/l", "Seite 1", "Labornr. 77 5 mg/l",
        "Dr.Müller empfiehlt LDL mg/dl 116 - 55", "Prof.Meier: TSH-Ziel mU/l 4,2 - 0,4", "Tel.0221 4711 Hb g/dl 17 - 13", "geb.1980 Hb 13 g/dl",
        "Hauptstr. 12, Köln Hb g/dl 17 - 13", "Kontrolle am 12. November 2025 LDL mg/dl 116 - 55",
        "Glucose 95 mg/dl am 12.11.2025", "Probe 1234567 5 mg/l", "Bitte Kontrolle in 3 Monaten",
    ],
)  # fmt: skip
def test_personal_lines_are_never_offered(line: str) -> None:
    assert not shareable(line)


def test_find_day() -> None:
    assert find_day(["Geburtsdatum: 01.02.1980  Entnahme: 12.11.2025"]) == "2025-11-12"
    assert find_day(["geb. 01.02.1980 Eingang 12.11.25", "Datum: 14.11.2025"]) == "2025-11-12"
    assert find_day(["Geburtsdatum: 01.02.1980"]) is None
    assert find_day(["Entnahme:   geb. 01.02.1980"]) is None
    assert find_day([f"Entnahme: {date.today() + timedelta(days=40):%d.%m.%Y}"]) is None
    assert find_day(["Entnahme: 31.02.2025"]) is None
    assert find_day(["Entnahme: 12. November 2025", "Druckdatum 15.11.2025"]) == "2025-11-12"
    assert find_day(["Letzte Entnahme: 01.05.2024", "Entnahme (Datum/Zeit): 12.11.2025"]) == "2025-11-12"


@pytest.mark.parametrize(
    "line",
    ["Geb.-Datum: 01.02.1980", "GebDatum 01.02.1980", "Eingang   01.02.1980 w", "Entnahme   *01.02.1980", "Abnahme: Mustermann, Erika (01.02.1980)",
     "Druckdatum 14.11.2025", "Vorbefund vom 01.05.2024", "Impfdatum: 01.03.2021"],
)  # fmt: skip
def test_other_dates_are_not_the_day_of_the_sample(line: str) -> None:
    assert find_day([line]) is None


def test_names_from_the_head_are_kept_out() -> None:
    out = parse(["Name: Beispiel, Rosa", "Rosa Beispiel 12 mg/l", "Unklar 7 oder 9 mg/l und Rosa"])
    assert out["values"] == [] and out["open_lines"] == []


def test_name_below_its_label_is_kept_out() -> None:
    out = parse(["Patient:", "Beispiel, Rosa", "Nimmt seit 3 Monaten, Rosa Beispiel, LDL-Ziel mg/dl 116 - 55"])
    assert out["values"] == [] and out["open_lines"] == []


def test_urine_values_are_not_blood_values() -> None:
    out = parse(["Urinstatus", "Leukozyten 2 /µl < 10", "Hämatologie", "Leukozyten 5,8 /nl 4-10"])
    assert [(v["marker"], v["name"]) for v in out["values"]] == [(None, "Leukozyten (Urin)"), ("leukocytes", "Leukozyten")]


def test_repeated_value_is_marked() -> None:
    out = parse(["TSH 1,8 mU/l 0,3-4,2", "TSH 1,9 mU/l 0,3-4,2"])
    assert [v["hint"] for v in out["values"]] == ["Kommt im Befund mehrfach vor"] * 2


@pytest.mark.parametrize(
    "junk",
    ["9" * 300, "1." * 150, "a " * 150, "1-" * 150, "<" * 300, "1 " * 150, "Name " * 60, " " * 299 + "1", "(" * 300, "Datum" + " " * 290],
)
def test_parser_is_fast_on_junk(junk: str) -> None:
    import time

    start = time.perf_counter()
    parse([junk] * 300)
    assert time.perf_counter() - start < 5


# -- the PDF process ---------------------------------------------------------------


def test_read_report() -> None:
    out = read_pdf(make_pdf([REPORT[:12], REPORT[12:]]))
    assert out["day"] == "2025-11-12" and out["open_lines"] == [] and not out["truncated"]
    values = {v["marker"] or v["name"]: v for v in out["values"]}
    assert len(values) == 15
    assert values["ldl"]["value"] == 131 and values["ldl"]["ref_high"] == 116
    assert values["crp"]["comparator"] == "<"
    assert values["Leukozyten (Urin)"]["value"] == 2 and values["leukocytes"]["value"] == 5.8
    assert "Mustermann" not in json.dumps(out) and "1980" not in json.dumps(out)


def _bomb() -> bytes:
    """A few hundred kilobytes that unpack to 400 MB."""
    raw = zlib.compressobj(9)
    data = b"".join(raw.compress(b" " * (1 << 20)) for _ in range(400)) + raw.flush()
    pdf = make_pdf([["x"]])
    start = pdf.index(b"<< /Length")
    return (
        pdf[:start]
        + b"<< /Filter /FlateDecode /Length %d >>\nstream\n" % len(data)
        + data
        + b"\nendstream"
        + pdf[pdf.index(b"\nendobj", start) :]
    )


def test_broken_and_hostile_files() -> None:
    loop = make_pdf([["x"]]).replace(b"/Kids [5 0 R]", b"/Kids [2 0 R]")
    for data in (b"%PDF-1.4\n" + b"\xff" * 5000, b"%PDF-", make_pdf([REPORT])[:700], loop, _bomb(), b"%PDF-1.4\n" + b"[" * 200_000):
        with pytest.raises(PdfError):
            read_pdf(data)
    with pytest.raises(PdfError, match="keine PDF"):
        read_pdf(b"GIF89a")


def test_scan_and_password() -> None:
    with pytest.raises(PdfError, match="keinen lesbaren Text"):
        read_pdf(make_pdf([[]]))
    import io

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(make_pdf([REPORT]))))
    writer.encrypt("geheim", algorithm="RC4-128")
    out = io.BytesIO()
    writer.write(out)
    with pytest.raises(PdfError, match="Passwort"):
        read_pdf(out.getvalue())


def test_reader_times_out(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    slow = tmp_path / "slow.py"
    slow.write_text("import time; time.sleep(30)")
    monkeypatch.setattr(labs, "WORKER", slow)
    monkeypatch.setattr(labs, "WORKER_TIMEOUT_S", 0.5)
    with pytest.raises(PdfError):
        read_pdf(b"%PDF-1.4")


# -- AI answer -------------------------------------------------------------------------


def test_assigned_numbers_must_exist_in_the_line() -> None:
    lines = ["Ferritin Ergebnis 74 (30 bis 400) µg/l", "Irgendwas 1.200 /µl"]
    answer = {
        "values": [
            {"line": 1, "name": "Ferritin", "value": 74, "unit": "ug/l", "ref_low": 30, "ref_high": 999},
            {"line": 1, "name": "Ferritin", "value": 75, "unit": "µg/l"},  # invented
            {"line": 9, "name": "X", "value": 1},
            {"line": 2, "name": "Zellen", "value": 1200, "comparator": "=", "unit": "/µl", "ref_low": None},
            "kaputt",
            {"line": 2, "name": "Zellen", "value": "NaN"},
        ]
    }
    rows = parse_assigned("Hier: " + json.dumps(answer), lines)
    assert [(r["marker"], r["name"], r["value"], r["ref_low"], r["ref_high"], r["comparator"]) for r in rows] == [
        ("ferritin", "Ferritin", 74, 30, None, None),
        (None, "Zellen", 1200, None, None, None),
    ]
    assert all(r["hint"] for r in rows)
    for bad in ("", "nein", "{", "[1]", "{" * 5000 + "}"):
        with pytest.raises(IntegrationError):
            parse_assigned(bad, lines)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        ({"value": 5}, None),
        ({"value": 5, "ref_low": 5, "ref_high": 9}, "in"),
        ({"value": 4, "ref_low": 5}, "low"),
        ({"value": 10, "ref_high": 9}, "high"),
        ({"value": 0.6, "comparator": "<", "ref_high": 5}, "in"),
        ({"value": 0.6, "comparator": "<", "ref_low": 1, "ref_high": 5}, "low"),
        ({"value": 8, "comparator": "<", "ref_high": 5}, None),
        ({"value": 90, "comparator": ">", "ref_low": 60}, "in"),
        ({"value": 90, "comparator": ">", "ref_high": 60}, "high"),
    ],
)
def test_status(row: dict[str, Any], expected: str | None) -> None:
    assert status(row) == expected


# -- API ---------------------------------------------------------------------------------


def _report(day: str = "2025-11-12", **ldl: Any) -> dict[str, Any]:
    return {
        "day": day,
        "values": [{"name": "LDL", "value": 131, "unit": "mg/dL", "ref_high": 116} | ldl, {"name": "Eigener Wert", "value": 3}],
    }


def test_store_and_history(client: TestClient, auth: dict[str, str]) -> None:
    first = client.post("/api/labs", json=_report("2025-05-02"), headers=auth)
    assert first.status_code == 200
    client.post("/api/labs", json=_report(value=104), headers=auth)
    client.post("/api/labs", json=_report("2025-08-01", value=3.1, unit="mmol/l", ref_high=3), headers=auth)
    data = client.get("/api/labs", headers=auth).json()
    assert [r["day"] for r in data["reports"]] == ["2025-11-12", "2025-08-01", "2025-05-02"]
    lipids = next(g for g in data["groups"] if g["id"] == "lipids")["items"]
    # Other unit, other curve: nothing is converted silently.
    assert [(i["unit"], [h["value"] for h in i["history"]], i["history"][-1]["status"]) for i in lipids] == [
        ("mg/dl", [131, 104], "in"),
        ("mmol/l", [3.1], "high"),
    ]
    rid = first.json()["id"]
    assert client.put(f"/api/labs/{rid}", json=_report("2025-05-03"), headers=auth).status_code == 200
    assert client.delete(f"/api/labs/{rid}", headers=auth).status_code == 200
    assert client.delete(f"/api/labs/{rid}", headers=auth).status_code == 404
    assert client.put(f"/api/labs/{rid}", json=_report(), headers=auth).status_code == 404


@pytest.mark.parametrize(
    "body",
    [
        {"day": "2025-11-12", "values": []},
        {"day": "2999-01-01", "values": [{"name": "LDL", "value": 1}]},
        {"day": "2025-11-12", "values": [{"name": "LDL", "value": 1}, {"name": "LDL-Cholesterin", "value": 2}]},
        {"day": "2025-11-12", "values": [{"name": " \u200b ", "value": 1}]},
        {"day": "2025-11-12", "values": [{"name": "LDL", "value": -1}]},
        {"day": "2025-11-12", "values": [{"name": "LDL", "value": 1, "ref_low": 5, "ref_high": 2}]},
        {"day": "2025-11-12", "values": [{"name": "LDL", "value": 1, "extra": 2}]},
        {"day": "2025-11-12", "values": [{"name": f"W{i}", "value": 1} for i in range(151)]},
    ],
)
def test_invalid_reports(client: TestClient, auth: dict[str, str], body: dict[str, Any]) -> None:
    assert client.post("/api/labs", json=body, headers=auth).status_code == 422


def test_upload(client: TestClient, ctx: AppContext, auth: dict[str, str]) -> None:
    pdf = auth | {"content-type": "application/pdf"}
    r = client.post("/api/labs/read", content=make_pdf([REPORT]), headers=pdf)
    assert r.status_code == 200 and len(r.json()["values"]) == 15
    assert ctx.store.get_lab_reports() == []  # nothing is stored by reading
    assert client.post("/api/labs/read", content=b"%PDF-1.4 x", headers=pdf).status_code == 422
    assert client.post("/api/labs/read", content=b"hello", headers=pdf).status_code == 422
    assert client.post("/api/labs/read", content=make_pdf([REPORT]), headers=auth).status_code == 415
    assert client.post("/api/labs/read", content=b"%PDF-" + b"x" * labs.MAX_PDF_BYTES, headers=pdf).status_code == 413
    with labs_api._reading:
        assert client.post("/api/labs/read", content=make_pdf([REPORT]), headers=pdf).status_code == 429


def test_large_bodies_only_where_needed(client: TestClient, auth: dict[str, str]) -> None:
    big = b"x" * 70_000
    for path in ("/api/labs", "/api/labs/assign", "/api/settings", "/api/labs/read/x", "/api/labs/../settings", "/api/body/entries"):
        assert client.post(path, content=big, headers=auth).status_code == 413, path


def test_requires_login(client: TestClient) -> None:
    pdf = make_pdf([REPORT])
    for method, path in (
        ("GET", "/api/labs"), ("POST", "/api/labs/read"), ("PUT", "/api/labs/0123456789abcdef/file"), ("GET", "/api/labs/0123456789abcdef/file"),
        ("GET", "/api/labs/markers"), ("GET", "/api/body"),
    ):  # fmt: skip
        assert client.request(method, path, content=pdf, headers={"content-type": "application/pdf"}).status_code == 401, path


def test_kept_file(client: TestClient, ctx: AppContext, auth: dict[str, str], env: Env) -> None:
    pdf = make_pdf([REPORT])
    rid = client.post("/api/labs", json=_report(), headers=auth).json()["id"]
    path, head = f"/api/labs/{rid}/file", auth | {"content-type": "application/pdf"}
    assert client.get(path, headers=auth).status_code == 404
    assert client.put(path, content=pdf, headers=head).status_code == 200
    assert client.put("/api/labs/0123456789abcdef/file", content=pdf, headers=head).status_code == 404
    r = client.get(path, headers=auth)
    assert r.content == pdf and r.headers["content-disposition"].startswith("attachment") and r.headers["cache-control"] == "no-store"
    assert client.get("/api/labs", headers=auth).json()["reports"][0]["file_size"] == len(pdf)
    raw = b"".join(p.read_bytes() for p in env.data_dir.glob("forma.db*"))
    assert b"Mustermann" not in raw and b"LDL" not in raw and b"Eigener" not in raw
    export = client.post("/api/privacy/export", json={"password": PASSWORD}, headers=auth).json()
    assert export["lab_reports"][0]["values"][0]["value"] == 131 and export["damaged_records"] == []
    with ctx.db.tx() as c:
        c.execute("UPDATE lab_files SET file_enc = x'00112233'")
    assert {"table": "lab_files", "id": rid} in ctx.store.damaged_records()
    assert client.get(path, headers=auth).status_code == 500
    assert client.delete(path, headers=auth).status_code == 200
    client.put(path, content=pdf, headers=head)
    client.delete(f"/api/labs/{rid}", headers=auth)
    assert ctx.db.conn().execute("SELECT COUNT(*) FROM lab_files").fetchone()[0] == 0


def test_kept_files_are_limited_and_erased_one_by_one(
    client: TestClient, ctx: AppContext, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    pdf, head = make_pdf([REPORT]) + b" " * 1_000_000, auth | {"content-type": "application/pdf"}
    monkeypatch.setattr(labs_api, "MAX_KEPT_BYTES", 4 * len(pdf))
    codes = []
    for i in range(5):
        rid = client.post("/api/labs", json=_report(f"2025-01-0{i + 1}"), headers=auth).json()["id"]
        codes.append(client.put(f"/api/labs/{rid}/file", content=pdf, headers=head).status_code)
    assert codes == [200] * 4 + [409]
    with labs_api._reading:
        assert client.put(f"/api/labs/{rid}/file", content=pdf, headers=head).status_code == 429
    ctx.db.checkpoint()
    peak: list[int] = []
    real = ctx.db.checkpoint
    wal = ctx.db.path.with_name(ctx.db.path.name + "-wal")

    def measured() -> None:
        peak.append(wal.stat().st_size)
        real()

    monkeypatch.setattr(ctx.db, "checkpoint", measured)
    assert client.post("/api/privacy/erase-health", json={"password": PASSWORD}, headers=auth).status_code == 200
    assert max(peak) < 2 * len(pdf)
    assert ctx.db.conn().execute("SELECT COUNT(*) FROM lab_files").fetchone()[0] == 0


def test_ai_gets_only_checked_lines_after_consent(
    client: TestClient, ctx: AppContext, auth: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {"lines": ["Unbekannt 7 mg/l"]}
    assert client.post("/api/labs/assign", json=body, headers=auth).status_code == 403
    client.post("/api/connections/openrouter", json={"api_key": OR_KEY}, headers=auth)
    client.put("/api/settings", json={"ai_consent": True, "ai_model": "mistralai/mistral-medium-3.1"}, headers=auth)
    for line in ("Patient Erika 5 mg/l", "Wie wird das Wetter 5?", "geb. 01.02.1980 5 mg/l"):
        assert client.post("/api/labs/assign", json={"lines": [line]}, headers=auth).status_code == 422
    from app.integrations.fakes import FakeOpenRouterClient

    sent: list[Any] = []
    real = FakeOpenRouterClient.complete

    def spy(self: FakeOpenRouterClient, model: str, messages: list[dict[str, str]], privacy: Any, max_tokens: int = 900) -> str:
        sent.append((messages, privacy))
        return real(self, model, messages, privacy, max_tokens)

    monkeypatch.setattr(FakeOpenRouterClient, "complete", spy)
    r = client.post("/api/labs/assign", json=body, headers=auth)
    assert r.status_code == 200 and r.json()["values"][0]["value"] == 7
    (messages, privacy) = sent[0]
    assert messages[-1]["content"] == "1: Unbekannt 7 mg/l" and privacy.zdr and privacy.only_mistral
    assert client.get("/api/connections/openrouter/costs", headers=auth).status_code in (200, 404)
    assert any(e["event"] == "privacy.labs_lines_sent" for e in ctx.store.get_audit())


def test_coach_does_not_see_lab_or_tape_values(client: TestClient, auth: dict[str, str]) -> None:
    client.post("/api/labs", json=_report(name="Seltsamer Laborwert", value=4321), headers=auth)
    client.post(
        "/api/body/entries",
        json={"day": date.today().isoformat(), "values": {"waist_cm": 87.6, "systolic": 123, "diastolic": 77}, "note": "Geheim"},
        headers=auth,
    )
    context = client.get("/api/coach/context", headers=auth).json()["context"]
    for secret in ("4321", "Laborwert", "87.6", "87,6", "123", "Geheim"):
        assert secret not in context


def test_retention_keeps_own_entries(ctx: AppContext) -> None:
    ctx.store.upsert_body("garmin:1", "2010-01-01", "garmin", {"weight_kg": 80})
    ctx.store.upsert_body("manual:0123456789abcdef", "2010-01-01", "manual", {"weight_kg": 81})
    ctx.store.set_lab_report("0123456789abcdef", "2010-01-01", {"values": []})
    ctx.store.purge_before("2020-01-01", 1577836800)
    assert [r["source"] for r in ctx.store.get_body_range("1900-01-01", "2999-01-01")] == ["manual"]
    assert ctx.store.count_lab_reports() == 1
