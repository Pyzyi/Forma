"""Finds results in the text lines of a German laboratory report.

Works entirely on this server. Whatever is doubtful is marked, and nothing is
stored before the user has checked the list.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from .lab_catalog import MARKERS, NOISE, UNIT, find_marker, normal, tidy_unit, unit_key

MAX_VALUES = 150
MAX_OPEN = 60

_NUM = r"\d{1,3}(?:\.\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?"
_NUMBER = re.compile(rf"(?<![\w.,/])(?:{_NUM})(?![\w]|[.,]\d)")
# Not the 3 of “Omega-3-Index” or the 17 of “17-OH-Progesteron”.
_FIRST_NUMBER = re.compile(rf"(?<=\s)-?(?:{_NUM})(?![\w(]|[.,]\d|-\(?[^\W\d])")
_THREE = re.compile(rf"(?:{_NUM})\s*-\s*(?:{_NUM})\s*-\s*(?:{_NUM})")
_RANGE = re.compile(rf"(?<![\w.,/])({_NUM})\s*(?:-|bis)\s*({_NUM})(?![\w]|[.,]\d)", re.I)
_BOUND = re.compile(rf"(<=|>=|<|>|\bbis\b|\bunter\b|\bkleiner\b|\bab\b|\büber\b|\bgrößer\b)\s*({_NUM})(?![\w]|[.,]\d)", re.I)
_DATE = re.compile(r"(?<!\d)(\d{1,2})\.\s?(\d{1,2})\.\s?(\d{4}|\d{2})(?!\d)|(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_FLAG = re.compile(r"(?<!\S)(?:[+\-*!↑↓]{1,3}|\(?[+\-]\)?|[HL])(?!\S)")
_DASHES = str.maketrans({"–": "-", "—": "-", "−": "-", "‐": "-", "‑": "-", "≤": "<=", "≥": ">=", "\u00a0": " ", "\u202f": " ", "\u2009": " ", "μ": "µ", "|": " "})  # fmt: skip

# Lines about the person, the practice or the document. They never leave the
# parser: neither as a result nor as a line the AI may be asked about.
_PRIVATE = re.compile(
    r"\b(?:(?:nach|vor|familien|geburts)?name|geb(?:oren|urt\w*)|patient\w*|versich\w*|\w*kasse|\w*stra(?:ß|ss)e|plz|wohn\w*|adresse|anschrift|tel|telefon|mobil|handy|fax"
    r"|e-?mail|dr|prof|\w*arzt\w*|\w*ärzt\w*|praxis\w*|klinik\w*|herrn?|frau|gmbh|mvz|auftrag\w*|barcode|proben?-?n\w*|\w*nummer|(?:\w+-)?nr\.?|labor\w*nr\.?|lanr|bsnr|iban|seite|datum|einsender|schwester|oa|dipl\w*|valid\w*|telefonisch|zimmer|station|durchwahl|haus|\w+(?:weg|gasse|platz|allee)|svnr|ahv\w*|fr|hr|jahre?|j|geboren\d*|www|http\w*)(?=\W|$)|\b(?:geb|pat|\w*str|tel|dr|prof|fr|hr|mag)\.|@|\*\s?\d\d|\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b|\b756\.|\b[A-Z]?\d{3} \d{2,3} \d{2,3}\b",
    re.I,
)
_MONTH = re.compile(r"\b\d{1,2}\.?\s*(?:jan|feb|mär|mrz|apr|mai|jun|jul|aug|sep|okt|nov|dez)[a-zä]*\b", re.I)
_CLOCK = re.compile(r"\b\d{1,2}(?:[:.]\d{2})?\s*Uhr\b|\b\d{1,2}:\d{2}\b", re.I)
_SURNAME_FIRST = re.compile(r"[A-ZÄÖÜ][^\W\d_]+\s*,\s*[A-ZÄÖÜ][^\W\d_]+|\b[A-ZÄÖÜ]\.\s?[A-ZÄÖÜ][^\W\d_]{2,}")

# Where names of people stand.
_LABEL = r"(?:(?:nach|vor|familien)?name|pat(?:ient(?:in)?)?\.?(?:\(in\))?|befund für|einsender)"
_NAME_LINE = re.compile(rf"\b(?:{_LABEL}\s*:|herrn?\b|frau\b|patient(?:in)?\s)[\s\d:.,]*([^\d:]{{3,60}})", re.I)
_NAME_BELOW = re.compile(rf"\W*{_LABEL}[\s:.,]*", re.I)
_BORN = re.compile(r"\bgeb(?:\.|oren|urt\w*)|\*\s?\d", re.I)
_COLUMNS = frozenset(
    [
        "ergebnis",
        "ergebnisse",
        "einheit",
        "einheiten",
        "referenz",
        "referenzbereich",
        "referenzwerte",
        "normbereich",
        "vorwert",
        "vorbefund",
        "parameter",
        "untersuchung",
        "untersuchungen",
        "nüchtern",
        "gesamt",
        "serum",
        "plasma",
        "blut",
        "urin",
        "edta",
        "material",
        "wert",
        "werte",
        "blutentnahme",
        "venös",
        "und",
        "oder",
        "für",
        "mann",
        "frau",
        "männer",
        "frauen",
        "geb",
        "geboren",
        "geburtsdatum",
        "datum",
        "weiblich",
        "männlich",
        "geschlecht",
        "entnahme",
        "abnahme",
        "eingang",
        "ausgang",
        "befund",
        "uhr",
        "labor",
        "test",
        "analyse",
        "methode",
    ]
)
_LAB_WORDS = _COLUMNS | {w.lower() for m in MARKERS.values() for a in (m.label, *m.aliases) for w in re.findall(r"[^\W\d_]{3,}", a)}

# What may follow a known name without changing its meaning. With any other word
# it is a different test: “CK MB”, “Kreatinin im Urin”, “PSA frei”.
_HARMLESS = re.compile(
    r"\b(?:abs(?:olut)?|rel(?:ativ)?|gesamt|total|n(?:ü|ue)chtern|venös|basal|enzym\w*|jaff[eé]|ckd-?epi|friedewald|berechnet|direkt gemessen|ngsp|ifcc|dcct"
    r"|hbe|e2|gpt|got|alt|ast|alat|asat|mg|k|na|ca|fe|citrat\w*|d2|d3|25-hydroxy)(?=\W|$)\.?",
    re.I,
)
_TUMOUR = re.compile(r"\s*(CA\s*-?\s*(?:125|19-9|15-3|72-4|50))(?=\s.*\d)", re.I)
_PENDING = re.compile(r"\b(?:folgt|ausstehend|siehe|s\.\s?bem\w*|nicht (?:nachweisbar|messbar|bestimmbar)|negativ|positiv)\b", re.I)
# Explanations and further reference ranges, not results.
_EXPLANATION = re.compile(
    r"\W*(?:männer|männl\w*|frauen|weibl\w*|m|w|kinder|erwachsene|jugendliche|schwangere|\w*mangel|\w*insuffizien\w*|ziel\w*|norm\w*|optimal\w*|referenz\w*|grenzwert\w*"
    r"|follikel\w*|ovulation\w*|luteal\w*|(?:post|prä)meno\w*|(?:nicht)?raucher\w*|bei|ab|bis|unter|über|von|risiko\w*|hinweis\w*|bemerkung\w*|kommentar\w*)\b",
    re.I,
)
_BY_GROUP = re.compile(r"\b(?:m|w|männer|frauen|männl\w*|weibl\w*|jahre?n?|\w+phase|ovulation|mangel)\b\s*[:.<>]?\s*", re.I)
_GLUED = re.compile(r"(?<=\d)(?=(?:[mµunpk]?g|[mµunp]?mol|m?I?[UE])/|%|fl\b|pg\b)", re.I)

_OTHER_SAMPLE = re.compile(
    r"\W*(?:(?:material|probe|befund|untersuchung\w*)\s*:?\s*(?:(?:im|aus)\s+)?|[^\W\d][\w ]{0,25}\s(?:im|aus)\s+(?:dem\s+)?)?(?:\d+\s*-?\s*h?\W*)?(?:\w*(?P<Urin>urin)\w*|(?P<Harn>harn)(?!stoff|säure)\w*|(?P<U>u)-status"
    r"|(?P<Liquor>liquor)\w*|(?P<Stuhl>stuhl)\w*|(?P<Speichel>speichel)\w*)\b",
    re.I,
)
_NEW_SECTION = re.compile(
    r"\W*(?:(?:material|probe)\s*:?\s*)?(?:klinische chemie|hämatologie|(?:\w+\s+)?\w*blutbild|serum|plasma|\w*blut|gerinnung|hormone|schilddrüse|immunologie|vitamine|elektrolyte|fettstoffwechsel"
    r"|eisenstoffwechsel|stoffwechsel|lipide|blutfette|enzyme|tumormarker|nieren?(?!epithel)\w*|leber\w*|edta\S*|spurenelemente|proteine|allergie|entzündung\w*|diabetes)\b",
    re.I,
)
# A digit the reader could not make out: “4,?”, “4,O”, “6 ,1”.
_HALF_NUMBER = re.compile(r"\d[.,](?!\d)|\d\s+[.,]\s*\d|\d\s?[?…]")
_WRAPPED = re.compile(r"\S.{0,30}(?<=\S)[-/]|(?:freies|direktes|indirektes|bioverfügbares|ionisiertes|aktives)", re.I)

_TAKEN = r"(?:proben?|blut|material)?(?:entnahme|abnahme|entnommen)\w*"
_RECEIVED = r"(?:proben?|material)?(?:eingang\w*|eingegangen)"
_ISSUED = r"(?:befund|berichts|ausgangs)datum|befund vom|ausgang|datum"
_OTHER_DATE = re.compile(r"geb|druck|vor|letzt|pat|period|impf|gültig|rechnung|ihrem|dob", re.I)
_BIRTHDAY = re.compile(rf"(?:\bgeb\w*|\bdob|\*)[\s.:\-]*(?:datum|am|tag)?[\s.:\-]*(?:{_DATE.pattern})", re.I)
_MONTHS = ("jan", "feb", "mär", "apr", "mai", "jun", "jul", "aug", "sep", "okt", "nov", "dez")


def number(text: str, thousands: bool = False) -> float:
    if "," in text or thousands:
        return float(text.replace(".", "").replace(",", "."))
    return float(text)


def _parse_date(m: re.Match[str]) -> date | None:
    try:
        if m[4]:
            d = date(int(m[4]), int(m[5]), int(m[6]))
        else:
            year = int(m[3])
            d = date(year + 2000 if year < 100 else year, int(m[2]), int(m[1]))
    except ValueError:
        return None
    return d if date(1950, 1, 1) <= d <= date.today() else None


def _spelled_out(m: re.Match[str]) -> str:
    return f"{m[1]}.{_MONTHS.index(m[2].lower().replace('mrz', 'mär')) + 1}.{m[3]}"


def find_day(lines: list[str]) -> str | None:
    """Day of the blood sample; failing that, when it arrived or was reported."""
    months = "|".join((*_MONTHS, "mrz"))
    lines = [re.sub(rf"\b(\d{{1,2}})\.?\s*({months})[a-zä]*\.?\s+(\d{{4}})\b", _spelled_out, x, flags=re.I) for x in lines]
    births = set()
    for line in lines:
        for b in _BIRTHDAY.finditer(line):
            if m := _DATE.search(b[0]):
                births.add(_parse_date(m))
    for words in (_TAKEN, _RECEIVED, _ISSUED):
        # The date has to follow the word directly, not stand in the next column.
        pattern = re.compile(
            rf"(?<!\w)(?:{words})[\s:./()\-]*(?:(?:datum|zeit|uhrzeit|am|um|vom)\b[\s:./()\-]*)*(?:\d{{1,2}}:\d{{2}}(?:\s*Uhr)?[\s,]+)?",
            re.I,
        )
        for line in lines:
            for word in pattern.finditer(line):
                before = re.split(r"\d|\s{2,}", line[: word.start()])[-1]
                m = _DATE.match(line, word.end())
                if not m or _OTHER_DATE.search(before[-20:]) or re.match(r"\s*[wm]\b", line[m.end() :]):
                    continue
                if (d := _parse_date(m)) and d not in births:
                    return d.isoformat()
    return None


def _split_name(line: str) -> tuple[str, str] | None:
    """(name, rest). Names may contain digits (“Vitamin B12”, “25-OH-Vitamin D”)."""
    if m := _TUMOUR.match(line):  # “CA 125” is neither calcium nor a result of 125
        return m[1], line[m.end() :]
    words = list(re.finditer(r"\S+", line))
    for i in range(min(len(words), 7), 0, -1):  # longest known name first
        if not re.search(r"\w|\)", words[i - 1][0]):
            continue  # a “<” or “+” belongs to the result
        end = words[i - 1].end()
        name = line[:end].strip(" .:*")
        if find_marker(name):
            rest = line[end:]
            stop = min(
                (m.start() for m in (_FIRST_NUMBER.search(rest), _BOUND.search(rest), UNIT.search(rest), _RANGE.search(rest)) if m),
                default=len(rest),
            )
            if re.search(r"[^\W_]", _HARMLESS.sub(" ", NOISE.sub(" ", _FLAG.sub(" ", rest[:stop])))):
                break
            return name, rest[stop:]
    cells = re.split(r"\s{2,}|\t", line.strip(), maxsplit=1)
    if len(cells) == 2 and not _NUMBER.fullmatch(cells[0].split()[-1]) and not UNIT.search(cells[0]) and not _WRAPPED.fullmatch(cells[0]):
        name, rest = cells[0], cells[1]
        first = min((m.start() for m in (_FIRST_NUMBER.search(" " + rest), _BOUND.search(rest), UNIT.search(rest)) if m), default=0)
        if find_marker(name) and re.search(r"[^\W_]", _HARMLESS.sub(" ", NOISE.sub(" ", _FLAG.sub(" ", rest[:first])))):
            name, rest = f"{name} {rest[:first].strip()}", rest[first:]
    else:
        starts = [m.start() for m in (_FIRST_NUMBER.search(line), _BOUND.search(line), UNIT.search(line)) if m and m.start() > 0]
        if not starts:
            return None
        name, rest = line[: min(starts)], line[min(starts) :]
    name = _FLAG.sub(" ", name).strip(" .:*<>=")
    return (name, rest) if len(re.findall(r"[^\W\d_]", name)) >= 2 or re.fullmatch(r"[TC][34]", name) else None


def _blank(m: re.Match[str]) -> str:
    return " " * len(m[0])


def parse_line(raw: str, previous: bool = False, range_first: bool = False) -> dict[str, Any] | None:
    """One result, or None if the line holds none that can be told for sure.

    ``previous``: the report has a column with earlier results;
    ``range_first``: its reference column stands before the results."""
    line = _GLUED.sub(" ", _CLOCK.sub(" ", raw.translate(_DASHES)))
    if _PRIVATE.search(_BY_GROUP.sub(" ", line)) or _PENDING.search(line) or _EXPLANATION.match(line):
        return None
    split = _split_name(line)
    if not split:
        return None
    name, rest = split
    if len(name) > 80:
        return None
    rest = _DATE.sub(" ", rest)
    by_group = bool(_BY_GROUP.search(rest))
    unit_at, unit = len(rest), ""
    if m := UNIT.search(rest):
        unit_at, unit = m.start(), tidy_unit(m[0])
        rest = UNIT.sub(lambda x: "¤" * len(x[0]), rest)  # no blanks: “28 U/l bis 50” is not a range
    if _THREE.search(rest):
        return None  # “11,1 - 13,5 - 17,2”: the first dash is a flag, or is it?

    low = high = None
    ranges = list(_RANGE.finditer(rest))
    # “4.500 - 10.000 /µl”: here the dot separates thousands.
    thousands = unit_key(unit) in ("/µl", "/ul") and bool(re.search(r"\d\.\d{3}\b", rest))
    if ranges:
        low, high = number(ranges[0][1], thousands), number(ranges[0][2], thousands)
        if low > high:
            return None
        rest = _RANGE.sub(_blank, rest)
    bounds = [(m.start(), m[1].lower(), number(m[2], thousands)) for m in _BOUND.finditer(rest)]
    rest = _BOUND.sub(_blank, rest)
    plain = [(m.start(), "", number(m[0], thousands)) for m in _NUMBER.finditer(_FLAG.sub(_blank, rest))]

    if re.search(r"(?<!\S)-\d", rest):
        return None  # negative results (base excess) cannot be stored; or is it a flag?
    hint = None
    if range_first and not ranges and bounds and (results := sorted(bounds[1:] + plain)) and bounds[0][0] < results[0][0]:
        value = results[0]
        bounds = bounds[:1]
        plain = results
    elif not plain:
        signs = [b for b in bounds if b[1] in ("<", "<=", ">", ">=")]
        if not signs or (not ranges and len(bounds) == 1 and unit_at < signs[0][0]):
            return None  # only the limit is there, the result is missing
        if not ranges and (len(bounds) == 1 or (signs[0][1][0] == signs[-1][1][0] == "<" and signs[0][2] > signs[-1][2])):
            hint = "Ergebnis oder Referenz unklar"
        value = signs[0]
    elif not ranges and bounds and bounds[0][0] < plain[0][0]:
        # “CRP < 0,6 mg/l 0,8” or “LDL mg/dl < 116 131”: which one is the result?
        value = plain[0] if unit_at < bounds[0][0] else bounds[0]
        hint = "Ergebnis oder Referenz unklar"
    else:
        value = min(bounds + plain) if ranges else plain[0]
    limits = [b for b in bounds if b is not value]
    if not ranges:
        for _, op, limit in reversed(limits):  # the first of each kind counts
            if op in (">", ">=", "ab", "über", "größer"):
                low = limit
            else:
                high = limit
        if low is not None and high is not None and low > high:
            low = high = None
            hint = hint or "Mehrere Referenzbereiche"
    if not unit and low is None and high is None:
        return None

    marker = find_marker(name)
    if (kind := normal(name)) in _ONLY_WITH and unit_key(unit) not in _ONLY_WITH[kind]:
        marker = None
    if unit == "G/l" and marker in ("hemoglobin", "mchc", "albumin", "protein"):
        unit = "g/l"  # printed in capitals: grams, not giga
    if _HALF_NUMBER.search(split[1]) or re.search(r"[\\{}]|&#?\w+;", raw):
        hint = "Nicht vollständig lesbar"
    if hint is None:
        others = [p for p in plain if p is not value]
        top = high if high is not None else low
        several = (
            len({(x[1], x[2]) for x in ranges}) > 1 or (ranges and limits) or len(limits) > 2 or (len(limits) == 2 and None in (low, high))
        )
        if several or (by_group and top is not None):
            hint = "Mehrere Referenzbereiche"
        elif others:
            hint = "Mehrere Zahlen in der Zeile"
        elif previous and value[0] > unit_at:
            hint = "Ergebnis oder Vorwert?"
        elif not unit and marker != "inr" and not re.search(r"quotient|ratio|index", name, re.I):
            hint = "Einheit nicht erkannt"
        elif top and value[2] and not top / 25 <= value[2] <= top * 25:
            hint = "Weit außerhalb des Referenzbereichs"
        elif re.search(r"\d\.\d{3}(?!\d)", split[1]) and not thousands and not re.search(r"\d\.\d{1,2}(?!\d)", split[1]):
            hint = "Komma oder Tausenderpunkt?"
    comparator = {"<": "<", "<=": "<", ">": ">", ">=": ">"}.get(value[1])
    return {
        "marker": marker,
        "name": MARKERS[marker].label if marker else re.sub(r"\s+", " ", name),
        "comparator": comparator,
        "value": value[2],
        "unit": unit,
        "ref_low": low,
        "ref_high": high,
        "hint": hint,
    }


# Short names that mean something else with another unit (thyroglobulin, haemoglobin E).
_ONLY_WITH = {"tg": ("mg/dl", "mmol/l"), "hbe": ("pg",)}


def shareable(raw: str) -> bool:
    """May this unrecognised line be offered for the AI? Only if it looks like a
    laboratory value and holds nothing about a person, practice or date."""
    line = raw.translate(_DASHES)
    if (
        not 4 <= len(line.strip()) <= 200
        or _PRIVATE.search(line)
        or _DATE.search(line)
        or _MONTH.search(line)
        or _CLOCK.search(line)
        or re.search(r"\d{5,}", line)
    ):
        return False
    if (
        not _NUMBER.search(line)
        or not re.search(r"[^\W\d_]{2,}", UNIT.sub(" ", line))
        or _SURNAME_FIRST.search(line)
        or _EXPLANATION.match(line)
    ):
        return False
    split = _split_name(line)
    return bool(UNIT.search(line) or (split and len(split[0]) >= 3 and find_marker(split[0])))


def _person(lines: list[str]) -> set[str]:
    """Parts of the names in the head of the report."""
    found: list[str] = []
    for before, line in zip(["", *lines], lines, strict=False):
        if _NAME_BELOW.fullmatch(before):  # the name stands below its label
            found.append(line[:60])
        found += [m[1] for m in _NAME_LINE.finditer(line)]
        if m := _BORN.search(line):
            found.append(line[: m.start()] if re.search(r"[^\W\d_]{3,}", line[: m.start()]) else before[:60])
    return {w.lower() for text in found for w in re.findall(r"[^\W\d_]{3,}", text)} - _LAB_WORDS


def _has_previous(line: str) -> bool:
    """Head of a table with a column for earlier results?"""
    if re.search(r"\bvor(?:wert|befund|ergebnis)", line, re.I):
        return True
    return len(_DATE.findall(line)) > 1 and not _PRIVATE.search(line) and not re.search(_TAKEN + "|" + _RECEIVED, line, re.I)


def _has_range_first(line: str) -> bool:
    ref = re.search(r"\b(?:referenz|norm)\w*", line, re.I)
    result = re.search(r"\b(?:ergebnis|resultat|messwert)", line, re.I) or _DATE.search(line)
    return bool(ref and result and ref.start() < result.start() and not _PRIVATE.search(line))


def _add_hint(row: dict[str, Any], hint: str) -> None:
    row["hint"] = row["hint"] or hint


def _section(text: str) -> str | None:
    """“Urin” etc. if another kind of sample starts here, “” for blood again, None if no heading."""
    first, *others = re.split(r"\s{2,}", text)
    if _PENDING.search(text) or "+" in text:  # a result in words: “Blut  negativ” within a urine test
        return None
    if len(first) <= 45 and (m := _OTHER_SAMPLE.match(first)):
        sample = next(k for k, v in m.groupdict().items() if v)
        return "Urin" if sample in ("Harn", "U") else sample
    if len(first) <= 60 and _NEW_SECTION.match(first) and {w.lower() for x in others for w in re.findall(r"\w+", x)} <= _COLUMNS:
        return ""
    return None


def parse(lines: list[str]) -> dict[str, Any]:
    lines = [x.translate(_DASHES) for x in lines]
    person = _person(lines)
    previous = any(_has_previous(x) for x in lines)
    range_first = any(_has_range_first(x) for x in lines)
    values: list[dict[str, Any]] = []
    open_lines: list[str] = []
    seen: dict[str, dict[str, Any]] = {}
    sample = ""  # “Urin” etc.: same names, different meaning than in blood
    start = ""  # first part of a name that continues in the next line
    after_row = False
    for text in (x.strip() for x in lines):
        line = start + ("" if start.endswith(("-", "/")) else " ") + text if start and re.match(r"[^\W\d_(]|\(", text) else text
        start = text if _WRAPPED.fullmatch(text) else ""
        if person & {w.lower() for w in re.findall(r"[^\W\d_]{3,}", line)}:
            continue
        row = parse_line(line, previous, range_first) if re.search(r"\d", line) else None
        if row is None:
            if (section := _section(text)) is not None:
                sample = section
            elif after_row and re.match(r"\W*(?:männer|frauen|männl|weibl|[mw]\s*:)", text, re.I) and re.search(r"\d", text):
                _add_hint(values[-1], "Mehrere Referenzbereiche")
                continue
            elif shareable(line := re.sub(r"\s+", " ", line)) and line not in open_lines:
                open_lines.append(line)
            after_row = False
            continue
        after_row = True
        if sample:
            if row["marker"]:
                row["marker"], row["name"] = None, f"{row['name']} ({sample})"
            _add_hint(row, f"Steht im Abschnitt {sample}")
        key = result_key(row)
        if key in seen:
            _add_hint(row, "Kommt im Befund mehrfach vor")
            _add_hint(seen[key], "Kommt im Befund mehrfach vor")
        seen.setdefault(key, row)
        values.append(row)
    return {
        "day": find_day(lines),
        "values": values[:MAX_VALUES],
        "open_lines": open_lines[:MAX_OPEN],
        "truncated": len(values) > MAX_VALUES or len(open_lines) > MAX_OPEN,
    }


def result_key(row: dict[str, Any]) -> str:
    """Results with the same key belong to one curve."""
    marker, unit = row.get("marker"), unit_key(row["unit"])
    if unit == "mval/l" and marker in ("sodium", "potassium"):  # equal only for ions with one charge
        unit = "mmol/l"
    return f"{marker or 'x-' + normal(row['name'])}|{unit}"
