"""Reads the nutrition export of MyFitnessPal (CSV, or the ZIP it comes in).

One row per meal. Forma keeps calories, macronutrients, fibre and sugar per meal;
notes, times and all other columns are never stored.
"""

from __future__ import annotations

import csv
import io
import re
import statistics
import zipfile
import zlib
from collections.abc import Iterator
from datetime import date
from typing import Any

MAX_FILE_BYTES = 3 * 1024 * 1024
MAX_CSV_BYTES = 8 * 1024 * 1024  # unpacked
MAX_ROWS = 100_000
MAX_LINE = 65_536
MAX_DAYS = 8000
MAX_MEALS = 12
KJ_PER_KCAL = 4.184

# Column names in lower case without unit → our name.
_COLUMNS = {
    "date": "day", "datum": "day",
    "meal": "meal", "mahlzeit": "meal", "mahlzeiten": "meal",
    "calories": "kcal", "kalorien": "kcal", "energy": "kcal", "energie": "kcal", "kilojoules": "kcal", "kilojoule": "kcal", "brennwert": "kcal",
    "protein": "protein_g", "proteine": "protein_g", "eiweiß": "protein_g", "eiweiss": "protein_g",
    "carbohydrates": "carbs_g", "carbs": "carbs_g", "kohlenhydrate": "carbs_g",
    "fat": "fat_g", "fett": "fat_g", "fette": "fat_g",
    "fiber": "fiber_g", "fibre": "fiber_g", "ballaststoffe": "fiber_g",
    "sugar": "sugar_g", "zucker": "sugar_g",
}  # fmt: skip
_NEEDED = {"day", "kcal", "protein_g", "carbs_g", "fat_g"}
NUTRIENTS = ("kcal", "protein_g", "carbs_g", "fat_g", "fiber_g", "sugar_g")
_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_GERMAN = re.compile(r"(\d{1,2})\.(\d{1,2})\.(\d{4})")


class ImportFileError(ValueError):
    pass


def _csv_bytes(data: bytes) -> list[bytes]:
    """The CSV files in ``data``, the likeliest first."""
    if not data.startswith(b"PK"):
        return [data]
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            names = [
                i
                for i in z.infolist()
                if i.filename.lower().endswith(".csv") and i.compress_type in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
            ]
            names.sort(key=lambda i: "nutrition" not in i.filename.lower())
            out, left = [], MAX_CSV_BYTES
            for info in names[:5]:
                with z.open(info) as f:
                    part = f.read(left + 1)  # the size stated in the archive may be a lie
                if len(part) > left:
                    raise ImportFileError("Die entpackte Datei ist zu groß.")
                left -= len(part)
                out.append(part)
    except ImportFileError:
        raise
    except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, EOFError, ValueError) as exc:
        raise ImportFileError("Die ZIP-Datei lässt sich nicht öffnen.") from exc
    return out


def _day(raw: str) -> str | None:
    """ISO date, or None if unreadable. Today and later: "" (not finished, or only planned)."""
    raw = raw.strip()
    if m := _ISO.fullmatch(raw):
        y, mo, d = m.groups()
    elif m := _GERMAN.fullmatch(raw):
        d, mo, y = m.groups()
    else:
        return None  # “03/04/2025” could be March or April
    try:
        day = date(int(y), int(mo), int(d))
    except ValueError:
        return None
    if day >= date.today():
        return ""
    return day.isoformat() if day >= date(2000, 1, 1) else None


def _number(raw: str, comma_decimal: bool) -> float | None:
    s = raw.strip().replace("\u00a0", "").replace(" ", "").replace("'", "")
    if not s:
        return 0.0
    if "," in s and "." in s:
        comma_decimal = s.rfind(",") > s.rfind(".")
    elif "," in s and not re.fullmatch(r"[1-9]\d{0,2}(,\d{3})+", s):
        comma_decimal = True
    elif "." in s and not re.fullmatch(r"[1-9]\d{0,2}(\.\d{3})+", s):
        comma_decimal = False
    s = s.replace(".", "").replace(",", ".") if comma_decimal else s.replace(",", "")
    return float(s) if re.fullmatch(r"\d{1,7}(\.\d{1,9})?", s) else None


def _header(row: list[str]) -> dict[str, int]:
    found: dict[str, int] = {}
    for i, cell in enumerate(row[:60]):
        name = _COLUMNS.get(re.sub(r"\s*[(\[].*", "", cell[:80].strip().lower().lstrip("\ufeff")).strip())
        if name and name not in found:
            found[name] = i
    return found


def _rows(data: bytes) -> tuple[Iterator[list[str]], dict[str, int], bool, bool] | None:
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("cp1252", "replace")
    first = content[:4000].split("\n", 1)[0]
    delimiter = max(",;\t", key=first.count)
    reader = csv.reader(io.StringIO(content), delimiter=delimiter)
    head = next(reader, [])
    columns = _header(head)
    if not columns.keys() >= _NEEDED:
        return None
    kilojoule = bool(re.search(r"kj|kilojoule", head[columns["kcal"]][:80].lower()))
    return reader, columns, delimiter == ";", kilojoule


def _is_kilojoule(days: dict[str, dict[str, Any]]) -> bool:
    """If the header does not say so, the energy of the macronutrients does. Partly
    logged macronutrients look similar, but vary and leave implausibly small days."""
    full = [d for d in days.values() if min(d["protein_g"], d["carbs_g"], d["fat_g"]) > 0]
    if not full or statistics.median(d["kcal"] for d in full) / KJ_PER_KCAL < 1000:
        return False
    fitting = sum(3.6 < d["kcal"] / (4 * d["protein_g"] + 4 * d["carbs_g"] + 9 * d["fat_g"]) < 5.2 for d in full)
    return fitting >= 0.7 * len(full)


def read_export(data: bytes) -> dict[str, Any]:
    """{days: {day: {kcal, …, meals}}, skipped, kilojoule}"""
    parsed = next(
        (p for part in _csv_bytes(data) if part.strip() and all(len(line) < MAX_LINE for line in io.BytesIO(part)) and (p := _try(part))),
        None,
    )
    if parsed is None:
        raise ImportFileError(
            "Das ist kein Ernährungs-Export von MyFitnessPal. Gebraucht wird die ZIP-Datei oder die Datei „Nutrition-Summary“ daraus."
        )
    reader, columns, comma_decimal, stated = parsed
    days: dict[str, dict[str, Any]] = {}
    skipped = 0
    try:
        for i, row in enumerate(reader):
            if i >= MAX_ROWS:
                raise ImportFileError("Die Datei hat zu viele Zeilen. Exportiere einen kürzeren Zeitraum.")
            if not any(row):
                continue
            cells = {k: row[at] if at < len(row) else "" for k, at in columns.items()}
            day = _day(cells["day"])
            if day == "":
                continue
            amounts = {k: _number(cells[k], comma_decimal) for k in NUTRIENTS if k in cells}
            limits_ok = all(v is not None and v <= (60_000 if k == "kcal" else 5000) for k, v in amounts.items())
            if day is None or not limits_ok:
                skipped += 1
                continue
            _add(days, day, cells.get("meal", ""), {k: v or 0.0 for k, v in amounts.items()})
    except csv.Error as exc:
        raise ImportFileError("Die Datei ist beschädigt.") from exc
    days = {d: v for d, v in days.items() if v["kcal"] > 0}
    if not days:
        raise ImportFileError("In der Datei stehen keine lesbaren Mahlzeiten.")
    if len(days) > MAX_DAYS:
        raise ImportFileError("Die Datei umfasst zu viele Tage.")
    if kilojoule := stated or _is_kilojoule(days):
        for v in days.values():
            for x in (v, *v["meals"]):
                x["kcal"] /= KJ_PER_KCAL
    for v in days.values():
        for x in (v, *v["meals"]):
            x.update({k: round(x[k], 1) for k in NUTRIENTS if k in x})
    return {"days": dict(sorted(days.items())), "skipped": skipped, "kilojoule": kilojoule}


def _try(part: bytes) -> tuple[Iterator[list[str]], dict[str, int], bool, bool] | None:
    try:
        return _rows(part)
    except csv.Error:
        return None


def _add(days: dict[str, dict[str, Any]], day: str, meal: str, amounts: dict[str, float]) -> None:
    name = re.sub(r"\s+", " ", "".join(c if c.isprintable() else " " for c in meal[:200])).strip()[:40] or "Mahlzeit"
    total = days.setdefault(day, dict.fromkeys(amounts, 0.0) | {"meals": []})
    meals = total["meals"]
    into = next((m for m in meals if m["name"] == name), None)
    if into is None:
        into = {"name": name, **dict.fromkeys(amounts, 0.0)}
        if len(meals) < MAX_MEALS:
            meals.append(into)
    for k, v in amounts.items():
        total[k] += v
        into[k] += v
