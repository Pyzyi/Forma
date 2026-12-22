"""Builds small PDFs for the tests: Courier text at fixed positions, as laboratories print it."""

from __future__ import annotations


def make_pdf(pages: list[list[str]]) -> bytes:
    objects: list[bytes] = [b"", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>"]
    kids = []
    for lines in pages:
        ops = [b"BT /F1 9 Tf 40 800 Td 12 TL"]
        for line in lines:
            raw = line.encode("cp1252").replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")
            ops.append(b"(" + raw + b") Tj T*")
        stream = b"\n".join([*ops, b"ET"])
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        content = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % content
        )
        kids.append(b"%d 0 R" % len(objects))
    objects[0] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), len(kids))
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)


REPORT = [
    "Labor Musterstadt MVZ GmbH                      Seite 1",
    "Patient: Mustermann, Erika       geb. 01.02.1980   Entnahme: 12.11.2025",
    "Musterstraße 5, 12345 Musterstadt   Auftrag-Nr. 4711008",
    "",
    "Untersuchung              Ergebnis    Einheit     Referenzbereich",
    "Kleines Blutbild",
    "Leukozyten                    5,8     /nl         4,0 - 10,0",
    "Erythrozyten                  5,10    /pl         4,50 - 5,90",
    "Hämoglobin                   15,1     g/dl        13,5 - 17,2",
    "Thrombozyten                245       G/l         150 - 400",
    "Klinische Chemie",
    "LDL-Cholesterin        +    131       mg/dl       < 116",
    "HDL-Cholesterin              56       mg/dl       > 40",
    "CRP                         < 0,6     mg/l        < 5,0",
    "Kreatinin                     1,02    mg/dl       0,70 - 1,20",
    "GFR (CKD-EPI)                96       ml/min/1,73m²  > 90",
    "HbA1c                         5,2     %           < 5,7",
    "Vitamin D (25-OH)      -     18       ng/ml       30 - 70",
    "Vitamin B12                 412       pg/ml       197 - 771",
    "TSH basal                     1,85    mU/l        0,27 - 4,20",
    "LDL/HDL-Quotient              2,3                 < 3,5",
    "Urinstatus",
    "Leukozyten                    2       /µl         < 10",
    "Dr. med. M. Beispiel       Druckdatum 14.11.2025",
]


def make_scan(pages: list[tuple[bytes, bytes]]) -> bytes:
    """A PDF that holds only pictures: (entries of the image dictionary, data) per page."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    kids = []
    for entries, data in pages:
        objects.append(b"<< /Type /XObject /Subtype /Image %s /Length %d >>\nstream\n%s\nendstream" % (entries, len(data), data))
        image = len(objects)
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /Rotate 90 /MediaBox [0 0 595 842] /Resources << /XObject << /Im0 %d 0 R >> >> >>" % image
        )
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), len(kids))
    out, offsets = b"%PDF-1.4\n", []
    for i, obj in enumerate(objects, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % o for o in offsets)
    return out + b"trailer << /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)


def make_jpeg(width: int = 800, height: int = 600, extra: bytes = b"") -> bytes:
    """The outline of a JPEG file; enough for everything that does not decode it."""
    size = height.to_bytes(2) + width.to_bytes(2)
    return (
        b"\xff\xd8"
        + extra
        + b"\xff\xc0\x00\x0b\x08"
        + size
        + b"\x01\x01\x11\x00"
        + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00PIXEL\xff\xd9"
    )
