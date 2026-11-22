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
from bisect import bisect_right
from itertools import islice
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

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


_OBJ_TAIL = re.compile(rb"(?<![0-9])(\d{1,10})\s+\d{1,5}\s+obj$")
_OBJ_HEAD = re.compile(rb"(?<![0-9])(\d{1,10})\s+\d{1,5}\s+obj\b")
_NUM = re.compile(rb"\d{1,10}")
_REF = re.compile(rb"(\d{1,10})\s+\d{1,5}\s+R\b")
_MAX_OBJECT = 262_144  # bytes of one non-stream object we look at (a /Kids array of ~20,000 pages)
_MAX_PAGES = 20_000
_MAX_OBJSTM_OUT = 16_000_000  # decompressed object-stream bytes, all streams together
_MAX_PACKED = 100_000  # objects indexed inside object streams, all streams together


@dataclass
class PdfText:
    text: str
    title: str = ""
    created: str = ""  # ISO 8601 from /Info /CreationDate, or ""
    modified: str = ""
    page_order: bool = True  # False: the page tree could not be followed; text is in file order


@dataclass
class _Stream:
    start: int
    end: int
    header: bytes
    num: Optional[int]  # object number, when the "N G obj" in front of the dictionary is found


class _Objects:
    """Lazy object lookup: direct objects by file offset, plus objects stored inside /ObjStm streams."""

    def __init__(self, data: bytes, streams: List[_Stream], deadline: float) -> None:
        self.data = data
        self.offsets: Dict[int, int] = {}
        self.stream_of: Dict[int, _Stream] = {}
        starts = [s.start for s in streams]
        for s in streams:
            if s.num is not None:
                self.stream_of[s.num] = s  # later definitions (incremental updates) win
        for count, m in enumerate(_OBJ_HEAD.finditer(data)):
            if count & 0x3FF == 0 and time.monotonic() > deadline:
                break
            i = bisect_right(starts, m.start()) - 1
            if i >= 0 and m.start() < streams[i].end:
                continue  # "12 0 obj" inside compressed stream bytes is not an object
            self.offsets[int(m.group(1))] = m.end()
        # Objects inside /ObjStm streams are remembered as (stream, start, end) and sliced only when
        # asked for: copying each one up front let a 34 KB file whose index points every entry at the
        # same 256 KiB region allocate gigabytes. The decompressed streams count against one budget.
        self.packed: Dict[int, Tuple[bytes, int, int]] = {}
        budget = _MAX_OBJSTM_OUT
        entries = 0
        for s in streams:
            if budget <= 0 or entries >= _MAX_PACKED or time.monotonic() > deadline:
                break
            if not re.search(rb"/Type\s*/ObjStm\b", s.header):
                continue
            first = re.search(rb"/First\s+(\d{1,9})", s.header)
            if not first:
                continue
            raw = _decode(data[s.start:s.end], s.header, budget)
            if raw is None:
                continue
            budget -= len(raw)
            base = int(first.group(1))
            if base > len(raw):
                continue
            count = re.search(rb"/N\s+(\d{1,9})", s.header)
            limit = min(int(count.group(1)) if count else _MAX_PACKED, _MAX_PACKED - entries)
            nums = [int(m.group(0)) for m in islice(_NUM.finditer(raw, 0, base), 2 * limit)]
            pairs = list(zip(nums[0::2], nums[1::2]))
            entries += len(pairs)
            for k, (num, off) in enumerate(pairs):
                if k & 0x3FF == 0 and time.monotonic() > deadline:
                    break
                nxt = pairs[k + 1][1] if k + 1 < len(pairs) else len(raw) - base
                if num not in self.offsets and num not in self.packed:
                    start = base + off
                    self.packed[num] = (raw, start, max(start, base + min(nxt, off + _MAX_OBJECT)))

    def body(self, num: int) -> bytes:
        """The object's text up to ``endobj``/``stream`` (bounded), or b"" if unknown."""
        packed = self.packed.get(num)
        if packed is not None:
            raw, start, end = packed
            return raw[start:end]
        off = self.offsets.get(num)
        if off is None:
            return b""
        end = off + _MAX_OBJECT
        for stop in (b"endobj", b"stream"):
            cut = self.data.find(stop, off, end)
            if cut >= 0:
                end = cut
        return self.data[off:end]


def _decode(raw: bytes, header: bytes, limit: int = _MAX_OUT) -> Optional[bytes]:
    if b"/FlateDecode" in header:
        try:
            return zlib.decompressobj().decompress(raw, limit)
        except zlib.error:
            return None
    if b"/Filter" in header:
        return None  # other filters (DCT, LZW, ...) are not text we can use
    return raw


def _refs_value(objs: _Objects, body: bytes, key: bytes) -> List[int]:
    """Object numbers referenced by *key*: ``/Key 4 0 R`` or ``/Key [4 0 R 5 0 R]``; an indirect array is followed."""
    for m in re.finditer(rb"/" + key + rb"\s*(\[|\d)", body):
        if m.group(1) == b"[":
            end = body.find(b"]", m.end())
            return [int(r) for r in _REF.findall(body[m.end():end if end >= 0 else len(body)])]
        ref = _REF.match(body, m.start(1))
        if not ref:
            continue
        num = int(ref.group(1))
        target = objs.body(num).lstrip() if num not in objs.stream_of else b""
        if target.startswith(b"["):
            end = target.find(b"]")
            return [int(r) for r in _REF.findall(target[1:end if end >= 0 else len(target)])]
        return [num]
    return []


def _page_streams(objs: _Objects, deadline: float) -> List[_Stream]:
    """Content streams in page order, following /Root → /Pages → /Kids → /Contents."""
    roots = _REF.findall(b"".join(re.findall(rb"/Root\s+\d{1,10}\s+\d{1,5}\s+R", objs.data[-65536:])))
    if not roots:
        roots = _REF.findall(b"".join(re.findall(rb"/Root\s+\d{1,10}\s+\d{1,5}\s+R", objs.data)))
    if not roots:
        return []
    pages = _refs_value(objs, objs.body(int(roots[-1])), b"Pages")
    out: List[_Stream] = []
    seen: Set[int] = set()
    stack = list(reversed(pages[:1]))
    visited = 0
    while stack and visited < _MAX_PAGES * 2 and len(out) < _MAX_STREAMS:
        if visited & 0x1F == 0 and time.monotonic() > deadline:
            break
        num = stack.pop()
        if num in seen:
            continue  # a cycle in a hostile page tree
        seen.add(num)
        visited += 1
        body = objs.body(num)
        kids = _refs_value(objs, body, b"Kids")
        if kids and not re.search(rb"/Type\s*/Page\b", body):
            stack.extend(reversed(kids[:_MAX_PAGES]))
            continue
        for ref in _refs_value(objs, body, b"Contents"):
            s = objs.stream_of.get(ref)
            if s is not None:
                out.append(s)
    return out


def _info_string(objs: _Objects, info: bytes, key: bytes) -> str:
    m = re.search(rb"/" + key + rb"\s*(\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)|<[0-9A-Fa-f\s]*>)", info, re.DOTALL)
    if not m:
        return ""
    tok = m.group(1)
    value = _unescape_literal(tok[1:-1]) if tok[:1] == b"(" else _hex_string(tok[1:-1])
    return " ".join(value.replace("\x00", "").split())[:300]


def _pdf_date(value: str) -> str:
    """``D:20170612001231+02'00'`` → ``2017-06-12T00:12:31+02:00`` (or "")."""
    # Some producers write ISO dates ("D:2023-01-01", "2023-01-01T10:00:00+02:00"); without this branch
    # "-01" after the year was read as a -01:00 offset and month/day were lost.
    m = re.match(r"(?:D:)?(\d{4})-(\d{2})(?:-(\d{2}))?(?:[T ](\d{2}):(\d{2})(?::(\d{2}))?)?\s*(Z|[+-]\d{2}:?\d{2}|[+-]\d{2})?\s*$",
                 value)
    if not m:
        m = re.match(r"(?:D:)?(\d{4})(\d{2})?(\d{2})?(\d{2})?(\d{2})?(\d{2})?\s*(Z|[+-]\d{2}'?\d{2}'?|[+-]\d{2})?(?![\d-])", value)
    if not m:
        return ""
    y, mo, d, hh, mi, ss, tz = m.groups()
    mo, d, hh, mi, ss = mo or "01", d or "01", hh or "00", mi or "00", ss or "00"
    if not (1 <= int(mo) <= 12 and 1 <= int(d) <= 31 and int(hh) <= 23 and int(mi) <= 59 and int(ss) <= 60):
        return ""
    out = f"{y}-{mo}-{d}T{hh}:{mi}:{ss}"
    if tz and tz != "Z":
        digits = re.sub(r"\D", "", tz)
        if int(digits[:2]) > 14 or int(digits[2:4] or 0) > 59:
            return ""
        out += f"{tz[0]}{digits[:2]}:{(digits[2:4] or '00')}"
    else:
        out += "+00:00"
    return out


def _collect(data: bytes, candidates: List[_Stream], deadline: float) -> Tuple[str, int]:
    """Text of the content streams among *candidates*, in that order, and how many streams gave text."""
    pieces: List[str] = []
    total = 0
    decoded = 0
    for s in candidates:
        if total > _MAX_OUT or time.monotonic() > deadline:
            break
        header = s.header
        if re.search(rb"/(Subtype\s*/(Image|XML)|Type\s*/(XObject|XRef|EmbeddedFile|Metadata|ObjStm))", header):
            continue
        if re.search(rb"/Length1|/FontFile|/Subtype\s*/Type1C|/Subtype\s*/CIDFontType0C|/Subtype\s*/OpenType", header):
            continue
        raw = _decode(data[s.start:s.end], header)
        if raw is None or b"BT" not in raw:
            continue
        text = _content_text(raw, deadline)
        if text.strip():
            pieces.append(text)
            total += len(text)
            decoded += 1
    joined = "".join(pieces)
    joined = re.sub(r"[ \t]+", " ", joined)
    joined = re.sub(r" *\n *", "\n", joined)
    return re.sub(r"\n{3,}", "\n\n", joined).strip(), decoded


def extract_pdf(data: bytes) -> Optional[PdfText]:
    """Return extracted text and metadata, or None when the PDF cannot be decoded reliably."""
    if not data.lstrip()[:8].startswith(b"%PDF"):
        return None
    if b"/Encrypt" in data[-20000:]:  # encrypted documents: content streams are ciphertext
        return None
    deadline = time.monotonic() + _TIME_BUDGET
    streams: List[_Stream] = []
    pos = 0
    for _ in range(_MAX_CANDIDATES):
        if len(streams) > _MAX_STREAMS or time.monotonic() > deadline:
            break
        m = _STREAM_KW.search(data, pos)
        if m is None:
            break
        pos = m.end()
        header = _stream_dict(data, m.start())
        if header is None:
            continue
        end = data.find(b"endstream", m.end())
        if end < 0:
            break
        pos = end + 9  # streams do not nest: the next one starts after this endstream
        obj_kw = data.rfind(b"obj", max(0, m.start() - _DICT_LOOKBACK), m.start())
        num = _OBJ_TAIL.search(data, max(0, obj_kw - 30), obj_kw + 3) if obj_kw >= 0 else None
        streams.append(_Stream(m.end(), end, header, int(num.group(1)) if num else None))

    objs = _Objects(data, streams, deadline)
    ordered = _page_streams(objs, deadline)
    joined, decoded = _collect(data, ordered, deadline) if ordered else ("", 0)
    page_order = _readable(joined)
    if not page_order:  # no usable page tree (or its streams are unreadable): every stream in file order
        joined, decoded = _collect(data, streams, deadline)
    if not _readable(joined):
        return None
    result = PdfText(joined, page_order=page_order or decoded <= 1)
    info_ref = re.findall(rb"/Info\s+(\d{1,10})\s+\d{1,5}\s+R", data[-65536:]) or re.findall(
        rb"/Info\s+(\d{1,10})\s+\d{1,5}\s+R", data)
    if info_ref:
        info = objs.body(int(info_ref[-1]))
        result.title = _info_string(objs, info, b"Title")
        result.created = _pdf_date(_info_string(objs, info, b"CreationDate"))
        result.modified = _pdf_date(_info_string(objs, info, b"ModDate"))
    return result


def extract_pdf_text(data: bytes) -> Optional[str]:
    """Return extracted text, or None when the PDF cannot be decoded reliably."""
    result = extract_pdf(data)
    return result.text if result else None
