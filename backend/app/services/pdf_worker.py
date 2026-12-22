"""Reads the text of one PDF, in a process of its own.

A PDF is a program-like format and the file comes from outside, so it is never
parsed inside the server: this script runs isolated (``python -I``), limits its
own memory and CPU time before it touches the file, and cannot write files. The
document comes in through stdin, the lines go out as JSON through stdout.
"""

import base64
import gc
import io
import json
import re
import resource
import struct
import sys
import zlib
from typing import Any

MEMORY_BYTES = 224 * 1024 * 1024  # the container has 384 MB in total
CPU_SECONDS = 20
MAX_PAGES = 20
MAX_LINES = 3000
MAX_LINE = 300
LITTLE_TEXT = 400  # characters; a scan may carry a footer of the scanner app
MAX_IMAGES = 10
MAX_IMAGE_BYTES = 12 * 1024 * 1024
MAX_PIXELS = 40_000_000


def _png(obj: Any, width: int, height: int) -> bytes | None:
    """Uncompressed pixels as PNG; None for anything unusual."""
    bits = 1 if obj.get("/ImageMask") else int(obj.get("/BitsPerComponent", 8))
    space = "/DeviceGray" if obj.get("/ImageMask") else obj.get("/ColorSpace")
    space = space.get_object() if hasattr(space, "get_object") else space
    palette = b""
    if isinstance(space, list) and space and space[0] == "/Indexed":
        base, table = space[1].get_object(), space[3].get_object()
        if (base[1].get_object().get("/N") if isinstance(base, list) and base[0] == "/ICCBased" else 3 if base == "/DeviceRGB" else 0) != 3:
            return None
        palette = table.get_data() if hasattr(table, "get_data") else getattr(table, "original_bytes", table)
        color, channels = 3, 1
    else:
        if isinstance(space, list) and space:
            n = space[1].get_object().get("/N") if space[0] == "/ICCBased" else {"/CalGray": 1, "/CalRGB": 3}.get(space[0])
        else:
            n = {"/DeviceGray": 1, "/DeviceRGB": 3}.get(str(space))
        if n not in (1, 3):
            return None
        color, channels = (0, 1) if n == 1 else (2, 3)
    if bits != 8 and not (bits == 1 and channels == 1):
        return None
    row = (width * bits * channels + 7) // 8
    pixels = obj.get_data()
    if len(pixels) < row * height:
        return None
    if [float(x) for x in obj.get("/Decode", [])][:2] == [1.0, 0.0]:
        pixels = pixels.translate(bytes(255 - i for i in range(256)))
    pack = zlib.compressobj(1)
    packed = b"".join([pack.compress(b"\0" + pixels[i * row : (i + 1) * row]) for i in range(height)]) + pack.flush()

    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    head = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, bits, color, 0, 0, 0))
    return b"\x89PNG\r\n\x1a\n" + head + (chunk(b"PLTE", palette[:768]) if palette else b"") + chunk(b"IDAT", packed) + chunk(b"IEND", b"")


def _largest(resources: Any, depth: int = 0) -> Any:
    best, area = None, 250_000  # smaller pictures are logos or stamps
    found = (resources or {}).get("/XObject")
    for ref in list((found.get_object() if found else {}).values())[:50]:
        try:
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Form" and depth < 2:
                inner = obj.get("/Resources")
                obj = _largest(inner.get_object() if inner else None, depth + 1)
            if obj is None or obj.get("/Subtype") != "/Image":
                continue
            size = int(obj["/Width"]) * int(obj["/Height"])
        except MemoryError:
            raise
        # A broken neighbour must not hide the scan.
        except Exception:  # noqa: S112  # nosec B112
            continue
        if area < size <= MAX_PIXELS:
            best, area = obj, size
    return best


def _scan(data: bytes, number: int) -> dict[str, object] | None:
    from pypdf import PdfReader

    page = PdfReader(io.BytesIO(data)).pages[number]  # a new reader each time: it keeps every decoded picture
    obj = _largest(page["/Resources"].get_object())
    if obj is None:
        return None
    filters = obj.get("/Filter") or []
    last = str(filters[-1] if isinstance(filters, list) and filters else filters)
    if last in ("/CCITTFaxDecode", "/JBIG2Decode", "/JPXDecode"):
        return None  # browsers cannot show these
    picture = obj.get_data() if last == "/DCTDecode" else _png(obj, int(obj["/Width"]), int(obj["/Height"]))
    turn = page.get("/Rotate")
    if not picture:
        return None
    return {
        "type": "image/jpeg" if last == "/DCTDecode" else "image/png",
        "data": base64.b64encode(picture).decode(),
        "rotate": int(turn) % 360 if isinstance(turn, int) else 0,
    }


def scans(data: bytes, pages: int) -> list[dict[str, object]]:
    """The picture of every scanned page, in a format browsers can show."""
    out: list[dict[str, object]] = []
    left = MAX_IMAGE_BYTES
    for number in range(min(pages, MAX_IMAGES)):
        try:
            scan = _scan(data, number)
        except (Exception, MemoryError):  # one odd page must not hide the others
            scan = None
        gc.collect()
        if scan and (size := len(str(scan["data"])) * 3 // 4) <= left:
            left -= size
            out.append(scan)
    return out


def _short(line: str) -> str:
    """Never cuts within a number."""
    line = re.sub(r"\s{4,}", "   ", line.strip())
    return line if len(line) <= MAX_LINE else line[:MAX_LINE].rpartition(" ")[0]


def read(data: bytes) -> dict[str, object]:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):
        return {"error": "encrypted"}
    pages = len(reader.pages)
    lines: list[str] = []
    for page in reader.pages[:MAX_PAGES]:
        try:
            text = page.extract_text(extraction_mode="layout")  # keeps the columns apart
        except MemoryError:
            raise
        except Exception:
            text = ""
        if not text.strip():
            text = page.extract_text()
        lines += [_short(line) for line in text.splitlines() if line.strip()]
        if len(lines) >= MAX_LINES:
            break
    little = sum(len(line.strip()) for line in lines) < LITTLE_TEXT
    return {
        "lines": lines[:MAX_LINES],
        "scans": (found := scans(data, pages) if little else []),
        "scans_missing": len(found) < pages,
        "truncated": pages > MAX_PAGES or len(lines) >= MAX_LINES,
    }


def main() -> None:
    resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
    resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    data = sys.stdin.buffer.read()
    try:
        out = read(data)
    except (Exception, MemoryError, RecursionError):  # whatever a broken file triggers
        out = {"error": "broken"}
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
