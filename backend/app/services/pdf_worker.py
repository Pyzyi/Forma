"""Reads the text of one PDF, in a process of its own.

A PDF is a program-like format and the file comes from outside, so it is never
parsed inside the server: this script runs isolated (``python -I``), limits its
own memory and CPU time before it touches the file, and cannot write files. The
document comes in through stdin, the lines go out as JSON through stdout.
"""

import io
import json
import resource
import sys

MEMORY_BYTES = 224 * 1024 * 1024  # the container has 384 MB in total
CPU_SECONDS = 20
MAX_PAGES = 20
MAX_LINES = 3000
MAX_LINE = 300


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
        lines += [line.rstrip()[:MAX_LINE] for line in text.splitlines() if line.strip()]
        if len(lines) >= MAX_LINES:
            break
    return {"lines": lines[:MAX_LINES], "pages": pages, "truncated": pages > MAX_PAGES or len(lines) >= MAX_LINES}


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
