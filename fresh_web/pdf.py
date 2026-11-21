"""Best-effort PDF text extraction with the standard library only.

Handles the common case of FlateDecode content streams that draw text with
simple (single-byte) fonts. PDFs that use CID/Identity-H fonts, images of text
or encryption cannot be decoded without a real PDF library; for those we return
``None`` and the caller explains the limitation instead of emitting garbage.

The input is hostile: the scan is linear (find each ``stream`` keyword, look a bounded distance back
for its dictionary, resume after ``endstream``) and the whole extraction has a time budget, so a
crafted file cannot pin a CPU core or hold the GIL for long.
"""

from __future__ import annotations

import re
import time
import zlib
from typing import List, Optional

_STREAM_KW = re.compile(rb"(?<![A-Za-z])stream\r?\n")
_DICT_LOOKBACK = 4096  # a stream dictionary longer than this is not a text content stream
_MAX_CANDIDATES = 20000  # "stream" keywords examined, accepted or not
_MAX_STREAMS = 3000
_MAX_OUT = 4_000_000
_TIME_BUDGET = 2.0  # seconds for one document


def _unescape_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c == 0x5C and i + 1 < n:  # backslash
            nxt = raw[i + 1]
            mapping = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12,
                       ord("("): 40, ord(")"): 41, ord("\\"): 92}
            if nxt in mapping:
                out.append(mapping[nxt])
                i += 2
                continue
            if 0x30 <= nxt <= 0x37:
                j = i + 1
                digits = b""
                while j < n and len(digits) < 3 and 0x30 <= raw[j] <= 0x37:
                    digits += bytes([raw[j]])
                    j += 1
                out.append(int(digits, 8) & 0xFF)
                i = j
                continue
            if nxt in (10, 13):
                i += 2
                continue
            i += 1
            continue
        out.append(c)
        i += 1
    return _decode_bytes(bytes(out))


def _decode_bytes(data: bytes) -> str:
    if data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace")
    return data.decode("latin-1")


def _hex_string(raw: bytes) -> str:
    digits = re.sub(rb"[^0-9A-Fa-f]", b"", raw)
    if len(digits) % 2:
        digits += b"0"
    try:
        return _decode_bytes(bytes.fromhex(digits.decode("ascii")))
    except ValueError:
        return ""


_TOKEN_RE = re.compile(
    rb"\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)"  # literal string (one nesting level)
    rb"|<[0-9A-Fa-f\s]*>"  # hex string
    rb"|\[|\]"
    rb"|-?\d*\.?\d+"
    rb"|[A-Za-z'\"*]+",
    re.DOTALL,
)


def _content_text(stream: bytes, deadline: float = float("inf")) -> str:
    out: List[str] = []
    operands: List[object] = []
    in_array: Optional[List[object]] = None
    in_text = False
    for count, m in enumerate(_TOKEN_RE.finditer(stream)):
        if count & 0x3FF == 0 and time.monotonic() > deadline:
            break
        tok = m.group(0)
        first = tok[:1]
        if first == b"(":
            val: object = _unescape_literal(tok[1:-1])
        elif first == b"<":
            val = _hex_string(tok[1:-1])
        elif tok == b"[":
            in_array = []
            continue
        elif tok == b"]":
            operands.append(in_array or [])
            in_array = None
            continue
        elif first in b"-.0123456789":
            try:
                val = float(tok)
            except ValueError:
                continue
        else:
            op = tok
            if op == b"BT":
                in_text = True
            elif op == b"ET":
                in_text = False
                out.append("\n")
            elif in_text and op == b"Tj" and operands and isinstance(operands[-1], str):
                out.append(operands[-1])  # type: ignore[arg-type]
            elif in_text and op in (b"'", b'"') and operands and isinstance(operands[-1], str):
                out.append("\n" + operands[-1])  # type: ignore[operator]
            elif in_text and op == b"TJ" and operands and isinstance(operands[-1], list):
                for part in operands[-1]:  # type: ignore[union-attr]
                    if isinstance(part, str):
                        out.append(part)
                    elif isinstance(part, float) and part < -180:
                        out.append(" ")
            elif in_text and op in (b"Td", b"TD") and len(operands) >= 2:
                ty = operands[-1]
                if isinstance(ty, float) and abs(ty) > 0.1:
                    out.append("\n")
                elif out and not out[-1].endswith(" "):
                    out.append(" ")
            elif in_text and op in (b"T*", b"Tm"):
                out.append("\n")
            operands = []
            continue
        if in_array is not None:
            in_array.append(val)
        else:
            operands.append(val)
            if len(operands) > 16:
                operands = operands[-16:]
    return "".join(out)


def _readable(text: str) -> bool:
    sample = text[:20000]
    letters = sum(1 for ch in sample if ch.isalpha() or ch.isspace() or ch in ".,;:!?'\"()-%$0123456789")
    return len(sample.strip()) > 40 and letters / max(1, len(sample)) > 0.85


def _stream_dict(data: bytes, kw: int) -> Optional[bytes]:
    """The dictionary text in front of the ``stream`` keyword at *kw*, or None if there is none.

    Only the bytes after the object's ``obj`` keyword (or the look-back window) are returned; they are
    searched for /Filter, /Subtype and similar keys, so a little slack at the front is harmless.
    """
    lo = max(0, kw - _DICT_LOOKBACK)
    gt = data.rfind(b">>", lo, kw)
    if gt < 0 or data[gt + 2:kw].strip():
        return None
    obj = data.rfind(b"obj", lo, gt)
    return data[obj + 3 if obj >= 0 else lo:gt]


def extract_pdf_text(data: bytes) -> Optional[str]:
    """Return extracted text, or None when the PDF cannot be decoded reliably."""
    if not data.lstrip()[:8].startswith(b"%PDF"):
        return None
    if b"/Encrypt" in data[-20000:]:  # encrypted documents: content streams are ciphertext
        return None
    deadline = time.monotonic() + _TIME_BUDGET
    pieces: List[str] = []
    total = 0
    streams = 0
    pos = 0
    for _ in range(_MAX_CANDIDATES):
        if streams > _MAX_STREAMS or total > _MAX_OUT or time.monotonic() > deadline:
            break
        m = _STREAM_KW.search(data, pos)
        if m is None:
            break
        pos = m.end()
        header = _stream_dict(data, m.start())
        if header is None:
            continue
        start = m.end()
        end = data.find(b"endstream", start)
        if end < 0:
            break
        pos = end + 9  # streams do not nest: the next one starts after this endstream
        streams += 1
        if re.search(rb"/(Subtype\s*/(Image|XML)|Type\s*/(XObject|XRef|EmbeddedFile|Metadata))", header):
            continue
        if re.search(rb"/Length1|/FontFile|/Subtype\s*/Type1C|/Subtype\s*/CIDFontType0C|/Subtype\s*/OpenType", header):
            continue
        raw = data[start:end]
        if b"/FlateDecode" in header:
            try:
                raw = zlib.decompressobj().decompress(raw, _MAX_OUT)
            except zlib.error:
                continue
        elif b"/Filter" in header:
            continue  # other filters (DCT, LZW, ...) are not text we can use
        if b"BT" not in raw:
            continue
        text = _content_text(raw, deadline)
        if text.strip():
            pieces.append(text)
            total += len(text)
    joined = "".join(pieces)
    joined = re.sub(r"[ \t]+", " ", joined)
    joined = re.sub(r" *\n *", "\n", joined)
    joined = re.sub(r"\n{3,}", "\n\n", joined).strip()
    if not _readable(joined):
        return None
    return joined
