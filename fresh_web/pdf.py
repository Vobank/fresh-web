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
import sys
import time
import unicodedata
import zlib
from array import array
from bisect import bisect_right
from itertools import islice
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

_STREAM_KW = re.compile(rb"(?<![A-Za-z])stream\r?\n")
_DICT_LOOKBACK = 4096  # a stream dictionary longer than this is not a text content stream
_MAX_CANDIDATES = 20000  # "stream" keywords examined, accepted or not
_MAX_STREAMS = 3000  # streams that may draw page text (fonts, images, forms and object streams do not count)
# Streams that never hold page text: images, form XObjects (link/annotation appearances), metadata,
# object and xref streams, embedded files and font programs (/Length1-3 headers, compact font formats).
_NOT_CONTENT = re.compile(rb"/(?:Subtype\s*/(?:Image|XML|Type1C|CIDFontType0C|OpenType)\b"
                          rb"|Type\s*/(?:XObject|XRef|EmbeddedFile|Metadata|ObjStm)\b|Length[123]\b|FontFile)")
_MAX_OUT = 4_000_000
_TIME_BUDGET = 2.0  # seconds for one document
_LITTLE = sys.byteorder == "little"


def _unescape_literal(raw: bytes, text: bool = False) -> str:
    """A literal string's bytes as one character per byte (Latin-1), so a font can decode the codes; a
    *text* string (/Info) that starts with a UTF-16 byte order mark is decoded as UTF-16."""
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
    return _decode_bytes(bytes(out), text)


def _decode_bytes(data: bytes, text: bool = False) -> str:
    if text and data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace")
    return data.decode("latin-1")


def _hex_string(raw: bytes, text: bool = False) -> str:
    digits = re.sub(rb"[^0-9A-Fa-f]", b"", raw)
    if len(digits) % 2:
        digits += b"0"
    try:
        return _decode_bytes(bytes.fromhex(digits.decode("ascii")), text)
    except ValueError:
        return ""


_TOKEN_RE = re.compile(
    rb"\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)"  # literal string (one nesting level)
    rb"|<[0-9A-Fa-f\s]*>"  # hex string
    rb"|\[|\]"
    rb"|-?\d*\.?\d+"
    rb"|/[^\s/\[\]()<>{}%]*"  # a name: font resource (/F1), marked-content tag
    rb"|[A-Za-z'\"*]+",
    re.DOTALL,
)

FontTable = Dict[int, str]  # character code -> text, for codes that Latin-1 would decode wrongly


class _Wide(dict):  # type: ignore[type-arg]
    """The table of a Type0 (composite) font: two-byte codes (Identity-H) → text from its /ToUnicode CMap.
    A code the CMap does not map is a glyph number, not text, and is dropped (str.translate deletes it)."""

    def __missing__(self, code: int) -> None:
        return None

    def __bool__(self) -> bool:
        return True  # even without a usable CMap the font's codes must not be read as Latin-1


def _units(raw: bytes) -> "array[int]":
    """Two-byte codes of a Type0 string, each on its own: decoding the bytes as UTF-16 joined a D800-DBFF code
    and the DC00-DFFF code after it into one character, so two glyph numbers became one wrong code."""
    units = array("H", raw[:len(raw) & ~1])
    if _LITTLE:
        units.byteswap()
    return units


def _codepage(codec: str, low: int, high: int) -> FontTable:
    out: FontTable = {}
    for code in range(low, high + 1):
        try:
            out[code] = bytes([code]).decode(codec)
        except UnicodeDecodeError:
            pass  # undefined in this code page (cp1252 0x81, 0x8D, ...)
    return out


# WinAnsiEncoding is cp1252: 0x80-0x9F hold ’ “ ” – — € … where Latin-1 has C1 control characters, which
# the cleanup strips ("Employee’s" became "Employees", "Steps 2–4" became "Steps 24"). A code there that no
# font table maps is decoded the WinAnsi way: it is by far the most common simple-font encoding.
_WIN_ANSI = _codepage("cp1252", 0x80, 0x9F)
_BASE_ENCODINGS: Dict[bytes, FontTable] = {b"WinAnsiEncoding": _WIN_ANSI,
                                           b"MacRomanEncoding": _codepage("mac_roman", 0x80, 0xFF)}


def _content_text(stream: bytes, deadline: float = float("inf"), fonts: Optional[Dict[bytes, FontTable]] = None,
                  font: Optional[List[Optional[FontTable]]] = None,
                  runs: Optional[List[Tuple[float, str]]] = None) -> str:
    """Text drawn by a content stream. *fonts* maps the page's font resource names to their tables;
    *font* holds the current font's table, carried from one content stream of a page to the next.
    *runs*, when given, receives each piece of output with its font size (0 for line breaks and spaces,
    and for rotated text such as arXiv's margin stamp)."""
    out: List[str] = []
    size = 0.0  # Tf size
    scale = 1.0  # text matrix scale; 0 when rotated
    operands: List[object] = []
    in_array: Optional[List[object]] = None
    in_text = False
    state = font if font is not None else [None]
    table = state[0]
    saved: List[Optional[FontTable]] = []  # q/Q graphics-state stack (the font is part of it)

    def show(s: str) -> str:
        if isinstance(table, _Wide):  # pairs of bytes: each pair becomes one character whose ordinal is the code
            return "".join(map(chr, _units(s.encode("latin-1", "replace")))).translate(table)
        return s.translate(table or _WIN_ANSI)

    def emit(piece: str, text: bool = False) -> None:
        out.append(piece)
        if runs is not None:
            runs.append((abs(size * scale) if text else 0.0, piece))

    for count, m in enumerate(_TOKEN_RE.finditer(stream)):
        if count & 0x3FF == 0 and time.monotonic() > deadline:
            break
        tok = m.group(0)
        first = tok[:1]
        if first == b"(":
            val: object = _unescape_literal(tok[1:-1])
        elif first == b"<":
            val = _hex_string(tok[1:-1])
        elif first == b"/":
            val = tok  # names stay bytes; strings are str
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
                scale = 1.0
            elif op == b"ET":
                in_text = False
                emit("\n")
            elif op == b"Tf" and len(operands) >= 2 and isinstance(operands[-2], bytes):
                if fonts:
                    table = fonts.get(operands[-2][1:])  # type: ignore[index]
                if isinstance(operands[-1], float):
                    size = operands[-1]  # type: ignore[assignment]
            elif op == b"q" and len(saved) < 64:
                saved.append(table)
            elif op == b"Q" and saved:
                table = saved.pop()
            elif in_text and op == b"Tj" and operands and isinstance(operands[-1], str):
                emit(show(operands[-1]), True)  # type: ignore[arg-type]
            elif in_text and op in (b"'", b'"') and operands and isinstance(operands[-1], str):
                emit("\n")
                emit(show(operands[-1]), True)  # type: ignore[arg-type]
            elif in_text and op == b"TJ" and operands and isinstance(operands[-1], list):
                for part in operands[-1]:  # type: ignore[union-attr]
                    if isinstance(part, str):
                        emit(show(part), True)
                    elif isinstance(part, float) and part < -180:
                        emit(" ")
            elif in_text and op in (b"Td", b"TD") and len(operands) >= 2:
                ty = operands[-1]
                if isinstance(ty, float) and abs(ty) > 0.1:
                    emit("\n")
                elif out and not out[-1].endswith(" "):
                    emit(" ")
            elif in_text and op in (b"T*", b"Tm"):
                emit("\n")
                if op == b"Tm" and len(operands) >= 6 and all(isinstance(v, float) for v in operands[-6:]):
                    a, b, c, d = operands[-6:-2]  # type: ignore[misc]
                    # the font size is scaled by the matrix; rotated or skewed text is not a title
                    scale = abs(d) if abs(b) < 1e-6 and abs(c) < 1e-6 else 0.0  # type: ignore[arg-type]
            operands = []
            continue
        if in_array is not None:
            in_array.append(val)
        else:
            operands.append(val)
            if len(operands) > 16:
                operands = operands[-16:]
    state[0] = table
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
    truncated: bool = False  # True: a size or time limit cut the text short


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
        self.deadline = deadline
        self.offsets: Dict[int, int] = {}
        self.stream_of: Dict[int, _Stream] = {}
        self.not_stream: Set[int] = set()
        self.lazy = 0  # streams located from their object offset (past the end of the scan)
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

    def stream(self, num: int) -> Optional[_Stream]:
        """The stream object *num*: from the scan, or located from the object's offset when the scan stopped
        before reaching it (a page's /Contents after thousands of other streams)."""
        found = self.stream_of.get(num)
        if found is not None or num in self.not_stream:
            return found
        off = self.offsets.get(num)
        if off is not None and self.lazy < _MAX_STREAMS and time.monotonic() <= self.deadline:
            self.lazy += 1
            data = self.data
            m = _STREAM_KW.search(data, off, off + _DICT_LOOKBACK)
            if m and data.find(b"endobj", off, m.start()) < 0:
                header = _stream_dict(data, m.start())
                end = data.find(b"endstream", m.end())
                if header is not None and end >= 0:
                    found = self.stream_of[num] = _Stream(m.end(), end, header, num)
                    return found
        self.not_stream.add(num)
        return None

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
    return raw[:limit]  # an unfiltered stream obeys the same cap as a decompressed one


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


# Glyph names a font's /Encoding /Differences puts at codes that Latin-1 cannot decode (TeX fonts put
# the fi/fl ligatures at 2 and 3, Ł at 6, ı at 17): "signi\x02cantly" → "significantly".
_GLYPHS: Dict[str, str] = {
    "fi": "fi", "fl": "fl", "ff": "ff", "ffi": "ffi", "ffl": "ffl", "Lslash": "Ł", "lslash": "ł", "dotlessi": "ı",
    "dotlessj": "ȷ", "quoteright": "’", "quoteleft": "‘", "quotedblleft": "“", "quotedblright": "”",
    "quotesinglbase": "‚", "quotedblbase": "„", "guilsinglleft": "‹", "guilsinglright": "›", "guillemotleft": "«",
    "guillemotright": "»", "endash": "–", "emdash": "—", "bullet": "•", "dagger": "†", "daggerdbl": "‡",
    "ellipsis": "…", "trademark": "™", "perthousand": "‰", "OE": "Œ", "oe": "œ", "AE": "Æ", "ae": "æ", "Oslash": "Ø",
    "oslash": "ø", "germandbls": "ß", "Euro": "€", "minus": "−", "multiply": "×", "divide": "÷", "fraction": "⁄",
    "periodcentered": "·", "degree": "°", "section": "§", "paragraph": "¶", "copyright": "©", "registered": "®",
    "florin": "ƒ", "space": " ", "exclamdown": "¡", "questiondown": "¿", "Eth": "Ð", "eth": "ð", "Thorn": "Þ",
    "thorn": "þ", "sterling": "£", "yen": "¥", "cent": "¢", "mu": "µ", "plusminus": "±", "logicalnot": "¬",
    "hyphen": "-", "quotesingle": "'", "quotedbl": '"',
}
_GLYPHS.update(zip("zero one two three four five six seven eight nine".split(), "0123456789"))
_ACCENTS = {"acute": "́", "grave": "̀", "circumflex": "̂", "dieresis": "̈", "tilde": "̃",
            "ring": "̊", "cedilla": "̧", "caron": "̌", "ogonek": "̨", "dotaccent": "̇",
            "breve": "̆", "macron": "̄", "hungarumlaut": "̋"}
_NAME_REF = re.compile(rb"/([^\s/\[\]()<>{}%]{1,127})\s*(\d{1,10})\s+\d{1,5}\s+R")
_DICT_DELIM = re.compile(rb"<<|>>")
_MAX_FONTS = 4096  # distinct font objects examined per document
_MAX_CMAP = 262_144  # decompressed bytes of one /ToUnicode CMap
_MAX_CMAP_CODES = 4096  # codes looked at in one single-byte CMap
_MAX_WIDE_CODES = 16384  # codes looked at in one two-byte CMap (a subset font maps a few hundred)
_MAX_ALL_CODES = 262_144  # codes looked at in all CMaps of a document together
# A destination may have spaces between its UTF-16 units: <0066 0069> is "fi".
_BFCHAR = {False: re.compile(rb"<([0-9A-Fa-f]{2})>\s*<([0-9A-Fa-f\s]{1,80})>"),
           True: re.compile(rb"<([0-9A-Fa-f]{4})>\s*<([0-9A-Fa-f\s]{1,80})>")}
_BFRANGE = {wide: re.compile(rb"<([0-9A-Fa-f]{%d})>\s*<([0-9A-Fa-f]{%d})>\s*(<[0-9A-Fa-f\s]{1,80}>|\[[^\]]{0,8192}\])"
                             % (digits, digits)) for wide, digits in ((False, 2), (True, 4))}
_CMAP_DST = re.compile(rb"<([0-9A-Fa-f\s]{1,80})>")


def _glyph_text(name: str) -> Optional[str]:
    text = _GLYPHS.get(name)
    if text:
        return text
    m = re.fullmatch(r"uni([0-9A-Fa-f]{4})|u([0-9A-Fa-f]{4,6})", name)
    if m:
        cp = int(m.group(1) or m.group(2), 16)
        return chr(cp) if 0x20 <= cp < 0x110000 and not 0x7F <= cp < 0xA0 and not 0xD800 <= cp < 0xE000 else None
    if len(name) == 1 and name.isascii() and name.isalpha():
        return name
    if len(name) > 1 and name[0].isascii() and name[0].isalpha() and name[1:] in _ACCENTS:
        return unicodedata.normalize("NFC", name[0] + _ACCENTS[name[1:]])
    return None


_DIFFERENCES = re.compile(rb"/Differences\s*\[")


def _differences(enc: bytes, start: int = 0) -> Tuple[FontTable, int]:
    """Codes below 0x20 or from 0x7F mapped by the first /Differences array at or after *start* to known
    glyph names, and where the array ends (len(enc) when there is none)."""
    out: FontTable = {}
    m = _DIFFERENCES.search(enc, start)
    if not m:
        return out, len(enc)
    end = enc.find(b"]", m.end(), m.end() + 65536)
    if end < 0:
        return out, m.end() + 65536
    code: Optional[int] = None
    for tok in re.findall(rb"\d{1,3}|/[^\s/\[\]()<>{}%]{1,127}", enc[m.end():end]):
        if tok[:1] != b"/":
            code = int(tok)
            continue
        if code is None:
            continue
        if code < 0x20 or 0x7F <= code <= 0xFF:
            text = _glyph_text(tok[1:].decode("latin-1"))
            if text:
                out[code] = text
        code += 1
    return out, end


_LIGATURE = re.compile("[ﬀ-ﬆ]")
_BREAKS = {9: " ", 10: " ", 13: " "}


def _unicode_hex(digits: bytes, raw: bool = False) -> Optional[str]:
    """The UTF-16BE text of a CMap destination, or None when it is not text; ligatures are normalised unless
    *raw* (the start of a bfrange, whose last code point is advanced first)."""
    digits = bytes(digits).translate(None, b" \t\r\n\x0c")
    if len(digits) % 4 or not digits:
        return None
    text = bytes.fromhex(digits.decode("ascii")).decode("utf-16-be", errors="replace")
    if not raw:
        text = text.translate(_BREAKS)  # Chrome (Skia) maps its space glyph to <000D> or <0009>: a word space
    if not text or "�" in text or any(ord(c) < 0x20 for c in text):
        return None
    if not raw and _LIGATURE.search(text):  # the ﬁ ligature character: plain "fi" is searchable
        text = unicodedata.normalize("NFKC", text)
    return text


def _cmap_blocks(cmap: bytes, kind: bytes) -> List[bytes]:
    """The bodies of ``begin<kind> ... end<kind>`` sections, found in one linear pass."""
    out: List[bytes] = []
    pos = 0
    while len(out) < 256:
        start = cmap.find(b"begin" + kind, pos)
        if start < 0:
            break
        end = cmap.find(b"end" + kind, start)
        if end < 0:
            break
        out.append(cmap[start + 5 + len(kind):end])
        pos = end
    return out


def _to_unicode(cmap: bytes, wide: bool = False, limit: int = _MAX_CMAP_CODES) -> Tuple[FontTable, int]:
    """The codes of a /ToUnicode CMap (``bfchar`` and ``bfrange`` entries): one-byte codes (``<41>``), or
    two-byte ones (``<0041>``) for a Type0 font, and how many codes were looked at (at most about *limit*:
    a real single-byte CMap has at most 256 and a subset font's two-byte one a few hundred)."""
    out: FontTable = _Wide() if wide else {}
    work = 0
    for block in _cmap_blocks(cmap, b"bfchar"):
        for m in _BFCHAR[wide].finditer(block):
            work += 1
            if work > limit:
                return out, work
            text = _unicode_hex(m.group(2))
            if text:
                out[int(m.group(1), 16)] = text
    for block in _cmap_blocks(cmap, b"bfrange"):
        for m in _BFRANGE[wide].finditer(block):
            lo, hi = int(m.group(1), 16), int(m.group(2), 16)
            count = max(0, hi - lo + 1)
            work += 1
            if work > limit:
                return out, work
            if work + count > limit:
                continue  # one oversized range (<0000> <FFFF>) is skipped; the entries after it still count
            work += count
            dst = m.group(3)
            if dst[:1] == b"[":
                for i, item in enumerate(islice(_CMAP_DST.finditer(dst), count)):
                    text = _unicode_hex(item.group(1))
                    if text:
                        out[lo + i] = text
                continue
            base = _unicode_hex(dst[1:-1], raw=True)
            if not base:
                continue
            # The range advances the last UTF-16 code point (U+FB01 ﬁ, U+FB02 ﬂ, ...); ligatures are normalised
            # after that, so a ﬁ..ﬂ range does not turn into "fi", "fj".
            prefix, first = base[:-1], ord(base[-1])
            lig = _LIGATURE.search(prefix) is not None
            for i in range(count):
                cp = first + i
                if cp >= 0x110000 or 0xD800 <= cp < 0xE000 or cp == 0xFFFD:
                    continue
                text = prefix + chr(cp)
                out[lo + i] = unicodedata.normalize("NFKC", text) if lig or 0xFB00 <= cp <= 0xFB06 else text
    return out, work


def _dict_at(body: bytes, pos: int) -> bytes:
    """The ``<< ... >>`` dictionary starting at *pos*, nested dictionaries included (bounded)."""
    depth = 0
    for m in _DICT_DELIM.finditer(body, pos, pos + _MAX_OBJECT):
        depth += 1 if m.group() == b"<<" else -1
        if depth == 0:
            return body[pos:m.end()]
    return body[pos:pos + _MAX_OBJECT]


def _dict_value(objs: "_Objects", body: bytes, key: bytes) -> bytes:
    """The dictionary under *key*: written inline (``/Key << ... >>``) or referenced (``/Key 7 0 R``)."""
    m = re.search(rb"/" + key + rb"\s*(?:(<<)|(\d{1,10})\s+\d{1,5}\s+R)", body)
    if not m:
        return b""
    if m.group(2):
        return objs.body(int(m.group(2)))
    return _dict_at(body, m.start(1))


class _Fonts:
    """Font tables of one document by object number, with a budget for parsing /ToUnicode CMaps."""

    def __init__(self, objs: "_Objects", deadline: float) -> None:
        self.objs = objs
        self.deadline = deadline
        self.tables: Dict[int, FontTable] = {}
        self.cmaps: Dict[Tuple[int, bool], FontTable] = {}  # by stream object number (fonts often share one)
        self.cmap_budget = 4 * _MAX_CMAP  # decompressed CMap bytes parsed, all fonts together
        self.code_budget = _MAX_ALL_CODES  # CMap codes looked at, all fonts together

    def table(self, num: int) -> FontTable:
        table = self.tables.get(num)
        if table is None:
            if len(self.tables) >= _MAX_FONTS or time.monotonic() > self.deadline:
                return {}
            table = self.tables[num] = self._build(num)
        return table

    def _build(self, num: int) -> FontTable:
        """How the font's codes decode where Latin-1 would be wrong: the base encoding (a named /Encoding or
        the /BaseEncoding of an encoding dictionary; WinAnsi for 0x80-0x9F when none is named), /Differences glyph
        names for codes below 0x20 or from 0x7F, then the font's /ToUnicode CMap (the producer's own mapping).
        A Type0 font (Identity-H) gets a two-byte table from its /ToUnicode CMap alone."""
        objs = self.objs
        body = objs.body(num)
        wide = re.search(rb"/Subtype\s*/Type0\b", body) is not None
        table: FontTable = _Wide() if wide else dict(_WIN_ANSI)
        if not wide:
            enc = _dict_value(objs, body, b"Encoding")
            named = re.search(rb"/Encoding\s*/([A-Za-z]{1,32})", body) or re.search(rb"/BaseEncoding\s*/([A-Za-z]{1,32})", enc)
            table.update(_BASE_ENCODINGS.get(named.group(1), {}) if named else {})
            table.update(_differences(enc)[0])
        ref = re.search(rb"/ToUnicode\s*(\d{1,10})\s+\d{1,5}\s+R", body)
        if ref:
            key = (int(ref.group(1)), wide)
            cmap = self.cmaps.get(key)
            stream = objs.stream(key[0]) if cmap is None else None
            if cmap is None and stream is not None and self.cmap_budget > 0 and self.code_budget > 0:
                raw = _decode(objs.data[stream.start:stream.end], stream.header, min(_MAX_CMAP, self.cmap_budget))
                self.cmap_budget -= len(raw or b"") + 1024
                cmap, work = _to_unicode(raw, wide, min(_MAX_WIDE_CODES if wide else _MAX_CMAP_CODES, self.code_budget)) \
                    if raw and b"begincmap" in raw else ({}, 0)
                self.code_budget -= work
                self.cmaps[key] = cmap
            if wide:  # shared, not copied: thousands of fonts may point at one large two-byte CMap
                return cmap if isinstance(cmap, _Wide) else table
            table.update(cmap or {})
        if wide:
            return table
        return {code: text for code, text in table.items() if text != chr(code)}

    def page(self, resources: bytes) -> Dict[bytes, FontTable]:
        """The page's font resource names (``/F1``) and their tables."""
        out: Dict[bytes, FontTable] = {}
        if not resources:
            return out
        for name, ref in _NAME_REF.findall(_dict_value(self.objs, resources, b"Font"))[:256]:
            table = self.table(int(ref))
            if table:
                out[name] = table
        return out


def _shared_table(objs: "_Objects", fonts: _Fonts) -> FontTable:
    """For text read without page resources (file order): the code mappings that all simple fonts agree on."""
    tables = [table for table in fonts.tables.values() if not isinstance(table, _Wide)]
    if not tables:  # no page tree: /Differences arrays anywhere in the file or its object streams
        buffers = [objs.data] + list({id(raw): raw for raw, _, _ in objs.packed.values()}.values())
        for buf in buffers:
            pos = 0
            for _ in range(_MAX_FONTS):
                if pos >= len(buf) or time.monotonic() > fonts.deadline:
                    break
                table, pos = _differences(buf, pos)
                if table:
                    tables.append(table)
    merged: FontTable = {}
    conflicts: Set[int] = set()
    for table in tables:
        for code, text in table.items():
            if merged.setdefault(code, text) != text:
                conflicts.add(code)
    shared = dict(_WIN_ANSI)  # 0x80-0x9F that the fonts do not agree on: WinAnsi, as for an unknown font
    shared.update((code, text) for code, text in merged.items() if code not in conflicts)
    return shared


def _page_streams(objs: _Objects, deadline: float,
                  fonts: Optional[_Fonts] = None) -> Tuple[List[Tuple[_Stream, Dict[bytes, FontTable]]], bool]:
    """Content streams in page order, following /Root → /Pages → /Kids → /Contents, each with its page's
    fonts (resources inherited from /Pages nodes); *fonts* collects the font tables. The flag is False when a
    limit stopped the walk before the last page."""
    roots = _REF.findall(b"".join(re.findall(rb"/Root\s+\d{1,10}\s+\d{1,5}\s+R", objs.data[-65536:])))
    if not roots:
        roots = _REF.findall(b"".join(re.findall(rb"/Root\s+\d{1,10}\s+\d{1,5}\s+R", objs.data)))
    if not roots:
        return [], True
    pages = _refs_value(objs, objs.body(int(roots[-1])), b"Pages")
    fonts = fonts or _Fonts(objs, deadline)
    out: List[Tuple[_Stream, Dict[bytes, FontTable]]] = []
    seen: Set[int] = set()
    stack: List[Tuple[int, bytes]] = [(num, b"") for num in reversed(pages[:1])]  # (node, inherited /Resources)
    visited = 0
    while stack:
        if visited >= _MAX_PAGES * 2 or len(out) >= _MAX_STREAMS or (visited & 0x1F == 0 and time.monotonic() > deadline):
            return out, False
        num, inherited = stack.pop()
        if num in seen:
            continue  # a cycle in a hostile page tree
        seen.add(num)
        visited += 1
        body = objs.body(num)
        resources = _dict_value(objs, body, b"Resources") or inherited
        kids = _refs_value(objs, body, b"Kids")
        if kids and not re.search(rb"/Type\s*/Page\b", body):
            stack.extend((kid, resources) for kid in reversed(kids[:_MAX_PAGES]))
            continue
        contents = [s for s in (objs.stream(ref) for ref in _refs_value(objs, body, b"Contents")[:_MAX_STREAMS]) if s is not None]
        page_fonts = fonts.page(resources) if contents else {}
        out.extend((s, page_fonts) for s in contents)
    return out, True


def _info_string(objs: _Objects, info: bytes, key: bytes) -> str:
    m = re.search(rb"/" + key + rb"\s*(\((?:\\.|[^\\()]|\((?:\\.|[^\\()])*\))*\)|<[0-9A-Fa-f\s]*>)", info, re.DOTALL)
    if not m:
        return ""
    tok = m.group(1)
    value = _unescape_literal(tok[1:-1], True) if tok[:1] == b"(" else _hex_string(tok[1:-1], True)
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


def _collect(data: bytes, candidates: List[Tuple[_Stream, Dict[bytes, FontTable]]], deadline: float,
             shared: Optional[FontTable] = None) -> Tuple[str, int, bool]:
    """Text of the content streams among *candidates* (each with its page's fonts), in that order, how
    many streams gave text, and False when a size or time limit stopped the reading early. *shared* decodes
    text whose fonts are unknown (file order)."""
    pieces: List[str] = []
    total = 0
    decoded = 0
    complete = True
    font: List[Optional[FontTable]] = [None]
    page_fonts: Optional[Dict[bytes, FontTable]] = None
    for s, fonts in candidates:
        if fonts is not page_fonts:  # a new page: no current font yet
            page_fonts, font = fonts, [None if fonts else shared]
        if total > _MAX_OUT or time.monotonic() > deadline:
            complete = False
            break
        header = s.header
        if _NOT_CONTENT.search(header):
            continue
        raw = _decode(data[s.start:s.end], header)
        if raw is None or b"BT" not in raw:
            continue
        text = _content_text(raw, deadline, fonts, font)
        if text.strip():
            pieces.append(text)
            total += len(text)
            decoded += 1
    if time.monotonic() > deadline:
        complete = False  # the last stream may have been cut by the budget
    joined = "".join(pieces)
    joined = re.sub(r"[ \t]+", " ", joined)
    joined = re.sub(r" *\n *", "\n", joined)
    return re.sub(r"\n{3,}", "\n\n", joined).strip(), decoded, complete


def _first_page_title(data: bytes, ordered: List[Tuple[_Stream, Dict[bytes, FontTable]]], deadline: float) -> str:
    """The first page's largest-font text when it stands out from the body text and is short enough to be a
    title (an arXiv PDF has no /Info /Title; "Attention Is All You Need" rather than "1706.03762")."""
    runs: List[Tuple[float, str]] = []
    font: List[Optional[FontTable]] = [None]
    first_fonts = ordered[0][1] if ordered else None
    for s, fonts in ordered[:16]:
        if fonts is not first_fonts:
            break  # the second page
        raw = _decode(data[s.start:s.end], s.header)
        if raw is not None and b"BT" in raw:
            _content_text(raw, deadline, fonts, font, runs)
    chars: Dict[float, int] = {}
    for size, piece in runs:
        if size > 0:
            chars[round(size, 1)] = chars.get(round(size, 1), 0) + len(piece.strip())
    if not chars:
        return ""
    body = max(chars.items(), key=lambda item: item[1])[0]  # the size most text is set in
    largest = max(chars)
    if largest < 1.2 * body:
        return ""
    picked: List[str] = []
    for size, piece in runs:
        if size >= largest - 0.5:
            picked.append(piece)
        elif size > 0 and piece.strip() and picked:
            break  # smaller text after the title: the authors
        elif size == 0 and picked:
            picked.append(piece)
    title = " ".join("".join(picked).split())
    if not 3 <= len(title) <= 200 or sum(c.isalpha() for c in title) < 3:
        return ""
    return title


def extract_pdf(data: bytes) -> Optional[PdfText]:
    """Return extracted text and metadata, or None when the PDF cannot be decoded reliably."""
    if not data.lstrip()[:8].startswith(b"%PDF"):
        return None
    if b"/Encrypt" in data[-20000:]:  # encrypted documents: content streams are ciphertext
        return None
    deadline = time.monotonic() + _TIME_BUDGET
    streams: List[_Stream] = []
    pos = 0
    content = 0  # streams that may draw text: only these count against _MAX_STREAMS
    scanned = False  # True once the scan reached the end of the file
    for _ in range(_MAX_CANDIDATES):
        if content >= _MAX_STREAMS or time.monotonic() > deadline:
            break
        m = _STREAM_KW.search(data, pos)
        if m is None:
            scanned = True
            break
        pos = m.end()
        header = _stream_dict(data, m.start())
        if header is None:
            continue
        end = data.find(b"endstream", m.end())
        if end < 0:
            scanned = True
            break
        pos = end + 9  # streams do not nest: the next one starts after this endstream
        obj_kw = data.rfind(b"obj", max(0, m.start() - _DICT_LOOKBACK), m.start())
        num = _OBJ_TAIL.search(data, max(0, obj_kw - 30), obj_kw + 3) if obj_kw >= 0 else None
        streams.append(_Stream(m.end(), end, header, int(num.group(1)) if num else None))
        if not _NOT_CONTENT.search(header):
            content += 1
    else:
        scanned = _STREAM_KW.search(data, pos) is None

    objs = _Objects(data, streams, deadline)
    fonts = _Fonts(objs, deadline)
    ordered, walked = _page_streams(objs, deadline, fonts)
    joined, decoded, complete = _collect(data, ordered, deadline) if ordered else ("", 0, True)
    page_order = _readable(joined)
    if not page_order:  # no usable page tree (or its streams are unreadable): every stream in file order
        no_fonts: Dict[bytes, FontTable] = {}
        joined, decoded, complete = _collect(data, [(s, no_fonts) for s in streams], deadline, _shared_table(objs, fonts))
        complete = complete and scanned
    else:
        complete = complete and walked
    if not _readable(joined):
        return None
    result = PdfText(joined, page_order=page_order or decoded <= 1, truncated=not complete)
    info_ref = re.findall(rb"/Info\s+(\d{1,10})\s+\d{1,5}\s+R", data[-65536:]) or re.findall(
        rb"/Info\s+(\d{1,10})\s+\d{1,5}\s+R", data)
    if info_ref:
        info = objs.body(int(info_ref[-1]))
        result.title = _info_string(objs, info, b"Title")
        result.created = _pdf_date(_info_string(objs, info, b"CreationDate"))
        result.modified = _pdf_date(_info_string(objs, info, b"ModDate"))
    if not result.title and page_order and ordered:
        result.title = _first_page_title(data, ordered, deadline + 0.5)
    return result


def extract_pdf_text(data: bytes) -> Optional[str]:
    """Return extracted text, or None when the PDF cannot be decoded reliably."""
    result = extract_pdf(data)
    return result.text if result else None
