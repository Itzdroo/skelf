"""Read the text out of a PDF without a third-party library.

The served sample case file is a PDF built by a headless browser, and the
question a test has to answer is what a reader sees in it. A browser embeds
subset fonts, so the strings in the content stream are glyph codes rather than
letters; the mapping back to text lives in each font's ToUnicode CMap, which is
also in the file. This module reads both: the CMaps for the code-to-character
table, and the page content streams for the codes, in the order they are drawn.

It handles what a browser writes - Flate-compressed streams, hex and literal
strings, ``Tj`` and ``TJ`` - and nothing else. A PDF from another producer may
need more, and the caller gets whatever text could be decoded rather than an
exception, so a test can state what it requires of that text.
"""

from __future__ import annotations

import re
import zlib
from pathlib import Path


def _objects(data: bytes) -> dict[int, bytes]:
    return {
        int(match.group(1)): match.group(2)
        for match in re.finditer(rb"(\d+) 0 obj(.*?)endobj", data, re.S)
    }


def _stream(objects: dict[int, bytes], number: int) -> bytes:
    body = objects.get(number, b"")
    match = re.search(rb"stream\r?\n(.*?)\r?\nendstream", body, re.S)
    if not match:
        return b""
    raw = match.group(1)
    if b"/FlateDecode" in body:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return b""
    return raw


def _cmap(objects: dict[int, bytes], number: int) -> dict[int, str]:
    text = _stream(objects, number).decode("latin-1")
    table: dict[int, str] = {}
    for block in re.findall(r"beginbfchar(.*?)endbfchar", text, re.S):
        for source, target in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block):
            table[int(source, 16)] = bytes.fromhex(target).decode("utf-16-be", "replace")
    for block in re.findall(r"beginbfrange(.*?)endbfrange", text, re.S):
        for low, high, target in re.findall(
            r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>", block
        ):
            low_i, high_i, base = int(low, 16), int(high, 16), int(target, 16)
            for code in range(low_i, high_i + 1):
                table[code] = chr(base + (code - low_i))
    return table


def _decode(raw: bytes, table: dict[int, str]) -> str:
    return "".join(
        table.get((raw[i] << 8) | raw[i + 1], "") for i in range(0, len(raw) - 1, 2)
    )


def _pages(objects: dict[int, bytes]) -> list[tuple[int, bytes]]:
    return sorted(
        (number, body)
        for number, body in objects.items()
        if re.search(rb"/Type\s*/Page\b", body) and b"/Kids" not in body
    )


def extract_text(path: str | Path) -> str:
    """Every drawn string in the document, in page order."""

    return "".join(extract_pages(path))


def extract_pages(path: str | Path) -> list[str]:
    """The drawn strings of each page, in order, kept apart.

    A test that asks where a paragraph sits needs the page it sits on, and
    joining the pages first loses that: the sample case file has to open with
    the plain summary, not merely contain it somewhere.
    """

    data = Path(path).read_bytes()
    objects = _objects(data)
    fonts = {
        number: _cmap(objects, int(match.group(1)))
        for number, body in objects.items()
        for match in [re.search(rb"/ToUnicode (\d+) 0 R", body)]
        if match
    }

    pages: list[str] = []
    for _number, body in _pages(objects):
        pieces: list[str] = []
        font_refs = re.search(rb"/Font <<(.*?)>>", body, re.S)
        names = (
            {
                name.decode(): int(reference)
                for name, reference in re.findall(rb"/(\w+) (\d+) 0 R", font_refs.group(1))
            }
            if font_refs
            else {}
        )
        contents = re.search(rb"/Contents (\d+) 0 R", body)
        if not contents:
            continue
        stream = _stream(objects, int(contents.group(1)))
        current: int | None = None
        for match in re.finditer(
            rb"/(\w+) [\d.]+ Tf|<([0-9A-Fa-f]+)>\s*Tj|\(((?:\\.|[^\\()])*)\)\s*Tj",
            stream,
        ):
            if match.group(1):
                current = names.get(match.group(1).decode())
                continue
            table = fonts.get(current) if current is not None else None
            if table is None:
                continue
            if match.group(2):
                pieces.append(_decode(bytes.fromhex(match.group(2).decode()), table))
            else:
                pieces.append(_decode(re.sub(rb"\\([()\\])", rb"\1", match.group(3)), table))
        if pieces:
            pages.append("".join(pieces))
    return pages
