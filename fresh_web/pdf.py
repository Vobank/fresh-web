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
from itertools import chain, islice, repeat
from dataclasses import dataclass
from typing import Dict, List, NamedTuple, Optional, Set, Tuple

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
    if b"\\" not in raw:
        return _decode_bytes(raw, text)
    # Only the escapes are visited (the text between them is copied by the regex engine): a byte-by-byte Python loop
    # took about half a second per 4 MB string.
    return _decode_bytes(_ESCAPE.sub(_escaped, raw), text)


_ESCAPE = re.compile(rb"\\([0-7]{1,3}|.?)", re.DOTALL)
# \n \r \t \b \f \( \) \\; a backslash before a line break continues the string on the next line
_ESCAPES = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f", b"(": b"(", b")": b")", b"\\": b"\\",
            b"\n": b"", b"\r": b"", b"": b"\\"}  # a lone backslash at the very end stays


def _escaped(m: "re.Match[bytes]") -> bytes:
    """One escape sequence of a literal string: \\ddd is an octal code; a backslash before any other byte is dropped."""
    code = m.group(1)
    known = _ESCAPES.get(code)
    if known is not None:
        return known
    if code[0] < 0x38 and code[0] >= 0x30:
        return bytes([int(code, 8) & 0xFF])
    return code


def _decode_bytes(data: bytes, text: bool = False) -> str:
    if text and data.startswith(b"\xfe\xff"):
        return data[2:].decode("utf-16-be", errors="replace")
    return data.decode("latin-1")


def _hex_string(raw: bytes, text: bool = False) -> str:
    try:
        return _decode_bytes(bytes.fromhex(raw.decode("ascii")), text)  # fromhex skips whitespace
    except ValueError:
        pass  # an odd number of digits (the last one is padded with 0) or stray characters
    digits = re.sub(rb"[^0-9A-Fa-f]", b"", raw)
    if len(digits) % 2:
        digits += b"0"
    try:
        return _decode_bytes(bytes.fromhex(digits.decode("ascii")), text)
    except ValueError:
        return ""


_TOKEN_RE = re.compile(
    # A literal string without escapes or nested parentheses (most of them): one character class, so the regex
    # engine scans it without backtracking and stops at the first "\", "(" or ")"; linear even when it never closes.
    rb"\([^\\()]*\)"
    rb"|\("  # start of any other literal string: scanned by hand in _tokens (any nesting, linear, no backtracking)
    rb"|<[0-9A-Fa-f\s]*>"  # hex string
    rb"|\[|\]"
    rb"|-?\d*\.?\d+"
    rb"|/[^\s/\[\]()<>{}%]*"  # a name: font resource (/F1), marked-content tag
    rb"|[A-Za-z'\"*]+"
    # An escape outside a string is consumed as a pair. Without this, a literal that never closes and is full of
    # "\(" made every "(" after a backslash start a fresh scan to the end of the stream: quadratic, inside one
    # finditer step, so the time budget was never checked (a 631-byte PDF held the GIL for 2 minutes).
    rb"|\\."
    rb"|%[^\r\n]*",  # a comment: a "(" in "% draft (v2" is not a string
    re.DOTALL,
)
_LITERAL_PART = re.compile(rb"\\.|[()]", re.DOTALL)
_INLINE_IMAGE_END = re.compile(rb"(?<=[\s>])EI(?![^\s\x00])")  # ASCIIHex/ASCII85 data ends in ">" right before EI


def _tokens(stream: bytes, deadline: float = float("inf")):
    """Content-stream tokens as bytes. A literal string is matched by counting parentheses (escapes skipped)
    instead of a backtracking regex, which needed ~225 bytes of stack per character (a 4 MB string: ~0.9 GB).

    Inline-image data (``ID`` … ``EI``) is skipped, comments are dropped, and a "(" that never closes is taken
    as a stray byte so the rest of the stream is still read. A failed scan leaves on its stack exactly the "("
    that have no matching ")", and also knows every escaped "\\(" whose level it never fell below (the main
    tokenizer can see such a "(" bare, after a name ending in "\\" such as "/x\\("); all of them are remembered
    in a bitmap and skipped in O(1) later, so no position is scanned twice: linear, nothing cut off. The scan
    loop checks *deadline* itself, so one string can never hold the time budget; returning at the deadline lets
    the caller flag the text as truncated.
    """
    pos = 0
    never_closes = bytearray(len(stream) // 8 + 1)  # bit per byte offset: a "(" known to have no ")"
    no_image_end = False
    steps = 0
    while True:
        for m in _TOKEN_RE.finditer(stream, pos):  # the regex engine walks the tokens; Python only sees each once
            tok = m.group(0)
            if tok[:1] == b"%":
                continue
            if tok == b"ID":
                yield tok
                # A search that failed once fails for every later ID too: never repeat it (that was quadratic).
                end = None if no_image_end else _INLINE_IMAGE_END.search(stream, m.end())
                if end is None:
                    no_image_end = True
                    continue  # no recognisable end: read on token by token, as before this rule existed
                yield b"EI"
                pos = end.end()
                break
            if tok != b"(":
                yield tok
                continue
            start = m.start()
            if never_closes[start >> 3] & (1 << (start & 7)):
                steps += 1
                if steps & 0x3FFF == 0 and time.monotonic() > deadline:
                    return
                continue  # a stray "(": known to have no ")"
            stack = array("q", [start])
            # Escaped "(" seen in this scan, as flat (position, level) pairs with nondecreasing level: a scan
            # started at one of them would be this scan's tail at relative depth 1, so it closes exactly when
            # this one falls below that level - those that never do have no ")" either.
            esc = array("q")
            for part in _LITERAL_PART.finditer(stream, m.end()):
                steps += 1
                if steps & 0x3FFF == 0 and time.monotonic() > deadline:
                    return  # the caller sees the deadline passed and flags the text as truncated
                c = part.group(0)
                if c == b"(":
                    stack.append(part.start())
                elif c == b")":
                    stack.pop()
                    while esc and esc[-1] > len(stack):
                        del esc[-2:]
                    if not stack:
                        pos = part.end()
                        break
                elif c == b"\\(":
                    esc.append(part.start() + 1)
                    esc.append(len(stack))
            else:
                marks = chain(stack, islice(esc, 0, None, 2))  # every "(" still open at the end has no matching ")"
                for i, p in enumerate(marks):
                    never_closes[p >> 3] |= 1 << (p & 7)
                    if i & 0x3FFF == 0x3FFF and time.monotonic() > deadline:
                        return
                continue  # this "(" is a stray byte: go on with the next token
            yield stream[start:pos]
            break  # go on scanning after the string
        else:
            return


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


_UTF32 = "utf-32-le" if _LITTLE else "utf-32-be"


def _chars(units: "array[int]") -> str:
    """One character per two-byte code (its ordinal is the code), built without a str object per code."""
    wide = array("I", units)
    if wide.itemsize != 4:
        return "".join(map(chr, units))
    return wide.tobytes().decode(_UTF32, "surrogatepass")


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


Matrix = Tuple[float, float, float, float, float, float]
_IDENT: Matrix = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
_GAP = 0.18  # a move along the line wider than this many ems past the end of the text drawn so far is a word space
_LINE = 0.5  # a move of the baseline by more than this many ems starts a new line
_RISE = 0.2  # a smaller one is a superscript or subscript: a separate word on the same line
_GAP_CJK = 1.0  # the word-space gap next to a Chinese or Japanese character


def _cjk(ch: str) -> bool:
    """A Chinese or Japanese character (ideographs, kana, CJK punctuation, full-width forms): no spaces around it."""
    code = ord(ch) if ch else 0
    return 0x2E80 <= code <= 0x9FFF or 0xF900 <= code <= 0xFAFF or 0xFF00 <= code <= 0xFFEF
_TEXT_OPS = frozenset([b"BMC", b"BDC", b"EMC",
                       b"BT", b"ET", b"Tf", b"q", b"Q", b"cm", b"Tc", b"Tw", b"Tz", b"TL", b"Tj", b"TJ", b"'", b'"',
                       b"Td", b"TD", b"T*", b"Tm", b"Ts"])


def _mul(m: Matrix, n: Matrix) -> Matrix:
    """The matrix product m × n (PDF's row-vector convention: m is applied first)."""
    a, b, c, d, e, f = m
    a2, b2, c2, d2, e2, f2 = n
    return (a * a2 + b * c2, a * b2 + b * d2, c * a2 + d * c2, c * b2 + d * d2, e * a2 + f * c2 + e2, e * b2 + f * d2 + f2)


class _Metrics:
    """Glyph advances of one font, in ems (text space units per unit of font size): /Widths from /FirstChar for a
    simple font (scaled by /FontMatrix for Type3), /W and /DW of the descendant CIDFont for a Type0 font."""

    __slots__ = ("simple", "cids", "ranges", "starts", "default")

    def __init__(self, simple: Optional[Dict[str, float]] = None, cids: Optional[Dict[int, float]] = None,
                 ranges: Optional[List[Tuple[int, int, float]]] = None, default: float = 1.0) -> None:
        self.simple = simple  # the 256 one-byte codes (as Latin-1 characters) → width, or None for a two-byte font
        self.cids = cids or {}
        self.ranges = sorted(ranges or [])  # (first, last, width): /W runs too long to list code by code
        self.starts = [r[0] for r in self.ranges]
        self.default = default

    def advance(self, codes: "str | array[int]") -> Tuple[float, int, int]:
        """The width of *codes* in ems (a string of one-byte codes for a simple font, two-byte codes for a Type0
        font), how many codes there are, and how many single-byte spaces."""
        if self.simple is not None:
            return sum(map(self.simple.__getitem__, codes)), len(codes), codes.count(" ")  # type: ignore[union-attr,arg-type]
        units = codes
        if not self.ranges:
            return sum(map(self.cids.get, units, repeat(self.default))), len(units), 0
        known: Dict[int, float] = {}  # each distinct code is looked up once, however long the string
        for unit in set(units):  # type: ignore[arg-type]
            width = self.cids.get(unit)
            if width is None:
                i = bisect_right(self.starts, unit) - 1
                width = self.ranges[i][2] if i >= 0 and unit <= self.ranges[i][1] else self.default
            known[unit] = width
        return sum(map(known.__getitem__, units)), len(units), 0  # type: ignore[arg-type]


class _Font(NamedTuple):
    table: FontTable
    metrics: Optional[_Metrics]  # None: the widths are unknown


PageFonts = Dict[bytes, _Font]


class _Carry:
    """The state that runs on from one content stream of a page to the next: the current font, the text state
    parameters, the transformation matrix, the q/Q stack, and an open text object (a page's BT ... ET may be
    split across its /Contents streams) with the pen where the last run ended."""

    __slots__ = ("table", "metrics", "size", "tc", "tw", "tz", "tl", "rise", "ctm", "saved", "in_text", "tm", "lm",
                 "pen", "pen_known")

    def __init__(self, table: Optional[FontTable] = None) -> None:
        self.table = table
        self.metrics: Optional[_Metrics] = None
        self.size = 0.0  # Tf size
        self.tc = self.tw = self.tl = self.rise = 0.0  # character and word spacing, leading, text rise
        self.tz = 100.0  # horizontal scaling, percent
        self.ctm = _IDENT
        self.saved: List[tuple] = []  # type: ignore[type-arg]
        self.in_text = False
        self.tm = self.lm = _IDENT
        self.pen: Optional[Tuple[Matrix, Matrix, float]] = None
        self.pen_known = False


def _content_text(stream: bytes, deadline: float = float("inf"), fonts: Optional[PageFonts] = None,
                  carry: Optional[_Carry] = None, runs: Optional[List[Tuple[float, str]]] = None) -> str:
    """Text drawn by a content stream. *fonts* maps the page's font resource names to their tables and widths;
    *carry* holds the graphics state carried from one content stream of a page to the next.
    *runs*, when given, receives each piece of output with its font size (0 for line breaks and spaces,
    and for rotated text such as arXiv's margin stamp).

    Words and lines come from where the text is drawn, not from the operators that move it: Chrome draws every
    glyph after its own ``Td`` and Word starts a new text object for each run of a line. Before each run of text the
    start point is compared with where the previous run ended (both in device space, through the text matrix and
    the CTM): a baseline move of more than half an em is a line break, a gap along the line wider than about a fifth
    of an em (or a move back by more than an em) is a space, anything else joins the runs. When the font's widths
    are unknown the end of a run is not known either, and any move along the line is taken as a space."""
    out: List[str] = []
    st = carry if carry is not None else _Carry()
    table, metrics, size = st.table, st.metrics, st.size
    tc, tw, tz, tl, rise, ctm = st.tc, st.tw, st.tz, st.tl, st.rise, st.ctm
    saved = st.saved
    scale = 1.0  # text matrix scale; 0 when rotated
    in_text, tm, lm = st.in_text, st.tm, st.lm  # text matrix and text line matrix
    operands: List[object] = []
    in_array: Optional[List[object]] = None
    pen = st.pen  # (text matrix, CTM, rise) where the previous run ended
    pen_known = st.pen_known  # the previous run's widths were known: the pen is at its end, not at its start
    moved = False  # a positioning operator came after the previous run
    newline = pen is not None and not in_text  # T*, ' or ", or a new content stream: a new line whatever the geometry
    previous = ""  # the last character drawn
    marks: List[bool] = []  # open marked-content sequences (BMC/BDC ... EMC): True for one with /ActualText
    hidden = 0  # how many open sequences carry /ActualText: glyphs inside them are not read
    actual: Optional[str] = None  # the outermost /ActualText, until a run inside it has been drawn ("" after)

    def emit(piece: str, text: bool = False) -> None:
        out.append(piece)
        if runs is not None:
            runs.append((abs(size * scale) if text else 0.0, piece))

    def place(first: str) -> None:
        """The separator, if any, between the previous run and the one about to be drawn, which starts with *first*."""
        nonlocal moved, newline
        if pen is not None and (moved or newline):
            sep = "\n" if newline else ""
            if not newline:
                a, b, c, d, e, f = _mul(tm, ctm)
                end = _mul(pen[0], pen[1])
                dx = rise * c + e - (pen[2] * end[2] + end[4])
                dy = rise * d + f - (pen[2] * end[3] + end[5])
                width = (a * a + b * b) ** 0.5
                if width == 0:
                    sep = " "
                else:
                    along = (dx * a + dy * b) / width
                    across = abs(dy * a - dx * b) / width
                    em = abs(size) * (c * c + d * d) ** 0.5
                    # Chinese and Japanese have no word spaces; Word sets Latin text and digits a quarter to half an
                    # em apart from them ("2024 年１月"), and spreads a short line's characters out
                    gap = _GAP_CJK if _cjk(previous) or _cjk(first) else _GAP
                    if across > _LINE * em:
                        sep = "\n"
                    elif across > _RISE * em or not pen_known or along > gap * abs(size) * width \
                            or along < -abs(size) * width:
                        sep = " "  # a raised or lowered run (a footnote mark, an index) is a word of its own
            if sep:
                emit(sep)
        moved = newline = False

    def draw(parts: List[object]) -> None:
        """Draw the strings of a Tj or TJ as one run, then move the pen past their glyphs: a TJ number shifts the
        next glyph by thousandths of an em (one wider than 0.18 em is a word space, as the gap rule)."""
        nonlocal tm, pen, pen_known, previous, actual
        wide = isinstance(table, _Wide)
        chunks: List[object] = []  # the strings' codes: one-byte strings, or the bytes of two-byte codes
        cuts: List[int] = []  # where a TJ number makes a word space, counted in codes
        kern = tail = 0.0
        count = 0
        for part in parts:
            if part.__class__ is str:
                if wide:  # pairs of bytes: an odd last byte is dropped
                    raw = part.encode("latin-1", "replace")  # type: ignore[union-attr]
                    raw = raw[:len(raw) & ~1]
                    chunks.append(raw)
                    count += len(raw) // 2
                else:
                    chunks.append(part)
                    count += len(part)  # type: ignore[arg-type]
                kern, tail = kern + tail, 0.0
            elif part.__class__ is float:
                tail -= part  # type: ignore[operator]
                if part < -180:  # type: ignore[operator]
                    cuts.append(count)
        if wide:  # each two-byte code becomes one character whose ordinal is the code
            codes: "str | array[int]" = _units(b"".join(chunks))  # type: ignore[arg-type]
            chars = _chars(codes)  # type: ignore[arg-type]
        else:
            codes = chars = "".join(chunks)  # type: ignore[arg-type]
        decode = table if wide else (table or _WIN_ANSI)
        if cuts:
            text = " ".join(chars[i:j].translate(decode) for i, j in zip([0] + cuts, cuts + [len(chars)]))
        else:
            text = chars.translate(decode)  # type: ignore[arg-type]
        width, count, spaces = metrics.advance(codes) if metrics is not None else (0.0, 0, 0)
        if actual is not None:  # inside an /ActualText span: its text replaces the glyphs' (once, at the first run)
            text, actual = actual, ""
        elif hidden:
            text = ""
        place(text[:1])
        emit(text, True)
        previous = text[-1:] or previous
        h = tz / 100
        if metrics is not None:
            tx = (width * size + tc * count + tw * spaces + kern / 1000 * size) * h
            tm = (tm[0], tm[1], tm[2], tm[3], tm[4] + tx * tm[0], tm[5] + tx * tm[1])
        pen, pen_known = (tm, ctm, rise), metrics is not None  # without widths: where the run started
        tx = ((tail if metrics is not None else kern + tail) / 1000 * size) * h
        if tx:
            tm = (tm[0], tm[1], tm[2], tm[3], tm[4] + tx * tm[0], tm[5] + tx * tm[1])

    def next_line(tx: float, ty: float) -> None:
        nonlocal tm, lm
        a, b, c, d, e, f = lm
        lm = tm = (a, b, c, d, e + tx * a + ty * c, f + tx * b + ty * d)

    for count, tok in enumerate(_tokens(stream, deadline)):
        if count & 0x3FF == 0 and time.monotonic() > deadline:
            break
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
            if op not in _TEXT_OPS:  # paths, colours, images: nothing to do but drop their operands
                operands = []
                continue
            last = operands[-1] if operands else None
            if op == b"BT":
                in_text = True
                scale = 1.0
                tm = lm = _IDENT
                moved = True
            elif op == b"ET":  # not a line break: Word ends a text object after every run of a line
                in_text = False
            elif op in (b"BMC", b"BDC"):
                # /Span <</ActualText (fi)>> BDC ... EMC: the producer's own text for the glyphs inside (a ligature,
                # a hyphenated word, a symbol drawn as a picture of a letter)
                text_of = next((operands[i + 1] for i in range(len(operands) - 1)
                                if operands[i] == b"/ActualText" and isinstance(operands[i + 1], str)), None)
                if len(marks) < 64:
                    marks.append(text_of is not None)
                    if text_of is not None:
                        if not hidden:
                            raw = text_of.encode("latin-1", "replace")  # type: ignore[union-attr]
                            actual = _decode_bytes(raw, True).replace("\xa0", " ").replace("\x00", "")
                        hidden += 1
            elif op == b"EMC":
                if marks and marks.pop():
                    hidden -= 1
                    if not hidden:
                        actual = None
            elif op == b"Tf" and len(operands) >= 2 and isinstance(operands[-2], bytes):
                if fonts:
                    font = fonts.get(operands[-2][1:])  # type: ignore[index]
                    table, metrics = (font.table, font.metrics) if font else (None, None)
                if isinstance(last, float):
                    size = last
            elif op == b"q":
                if len(saved) < 64:
                    saved.append((table, metrics, size, tc, tw, tz, tl, rise, ctm))
            elif op == b"Q":
                if saved:
                    table, metrics, size, tc, tw, tz, tl, rise, ctm = saved.pop()
            elif op == b"cm" and len(operands) >= 6 and all(isinstance(v, float) for v in operands[-6:]):
                ctm = _mul(tuple(operands[-6:]), ctm)  # type: ignore[arg-type]
                moved = True
            elif op in (b"Tc", b"Tw", b"Tz", b"TL", b"Ts") and isinstance(last, float):
                if op == b"Tc":
                    tc = last
                elif op == b"Tw":
                    tw = last
                elif op == b"Tz":
                    tz = last
                elif op == b"TL":
                    tl = last
                else:
                    rise = last
                    moved = True
            elif not in_text:
                pass
            elif op == b"Tj" and isinstance(last, str):
                draw([last])
            elif op == b"TJ" and isinstance(last, list):
                draw(last)
            elif op in (b"'", b'"') and isinstance(last, str):
                if op == b'"' and len(operands) >= 3 and isinstance(operands[-3], float) and isinstance(operands[-2], float):
                    tw, tc = operands[-3], operands[-2]  # type: ignore[assignment]
                next_line(0.0, -tl)
                newline = True
                draw([last])
            elif op in (b"Td", b"TD") and len(operands) >= 2 and isinstance(operands[-2], float) and isinstance(last, float):
                next_line(operands[-2], last)  # type: ignore[arg-type]
                if op == b"TD":
                    tl = -last
                moved = True
            elif op == b"T*":
                next_line(0.0, -tl)
                newline = True
            elif op == b"Tm" and len(operands) >= 6 and all(isinstance(v, float) for v in operands[-6:]):
                lm = tm = tuple(operands[-6:])  # type: ignore[assignment]
                a, b, c, d = operands[-6:-2]  # type: ignore[misc]
                # the font size is scaled by the matrix; rotated or skewed text is not a title
                scale = abs(d) if abs(b) < 1e-6 and abs(c) < 1e-6 else 0.0  # type: ignore[arg-type]
                moved = True  # a line break only if the baseline moves (place())
            operands = []
            continue
        if in_array is not None:
            if len(in_array) < 65536:
                in_array.append(val)
        else:
            operands.append(val)
            if len(operands) > 16:
                operands = operands[-16:]
    st.table, st.metrics, st.size = table, metrics, size
    st.tc, st.tw, st.tz, st.tl, st.rise, st.ctm = tc, tw, tz, tl, rise, ctm
    st.in_text, st.tm, st.lm, st.pen, st.pen_known = in_text, tm, lm, pen, pen_known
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


_BRACKETS = re.compile(rb"[\[\]]")
_W_TOKENS = re.compile(rb"\[|\]|-?\d*\.?\d+")
_NUMBER = re.compile(rb"-?\d*\.?\d+")
_MAX_WIDTHS = 65536  # /W entries looked at in one CIDFont
_MAX_ALL_WIDTHS = 262_144  # /W entries looked at in all fonts of a document together
_MAX_W_RANGES = 256  # /W runs too long to list code by code, per font


def _array_at(body: bytes, pos: int) -> bytes:
    """The inside of the ``[ ... ]`` array starting at *pos*, nested arrays included (bounded)."""
    depth = 0
    for m in _BRACKETS.finditer(body, pos, pos + _MAX_OBJECT):
        depth += 1 if m.group() == b"[" else -1
        if depth == 0:
            return body[pos + 1:m.start()]
    return body[pos + 1:pos + _MAX_OBJECT]


def _array_value(objs: "_Objects", body: bytes, key: bytes) -> Optional[bytes]:
    """The array under *key*: written inline (``/Key [ ... ]``) or referenced (``/Key 7 0 R``), or None."""
    m = re.search(rb"/" + key + rb"(?![A-Za-z0-9])\s*(?:(\[)|(\d{1,10})\s+\d{1,5}\s+R)", body)
    if not m:
        return None
    if m.group(1):
        return _array_at(body, m.start(1))
    target = objs.body(int(m.group(2))).lstrip()
    return _array_at(target, 0) if target.startswith(b"[") else None


class _Fonts:
    """Fonts of one document by object number, with budgets for parsing /ToUnicode CMaps and /W arrays."""

    def __init__(self, objs: "_Objects", deadline: float) -> None:
        self.objs = objs
        self.deadline = deadline
        self.tables: Dict[int, _Font] = {}
        self.cmaps: Dict[Tuple[int, bool], FontTable] = {}  # by stream object number (fonts often share one)
        self.cmap_budget = 4 * _MAX_CMAP  # decompressed CMap bytes parsed, all fonts together
        self.code_budget = _MAX_ALL_CODES  # CMap codes looked at, all fonts together
        self.width_budget = _MAX_ALL_WIDTHS  # /W entries (and 64-byte blocks of width arrays) looked at, all fonts
        self.width_cache: Dict[tuple, Optional[_Metrics]] = {}  # by the object number of a shared width array  # type: ignore[type-arg]

    def font(self, num: int) -> _Font:
        font = self.tables.get(num)
        if font is None:
            if len(self.tables) >= _MAX_FONTS or time.monotonic() > self.deadline:
                return _Font({}, None)
            font = self.tables[num] = self._build(num)
        return font

    def _build(self, num: int) -> _Font:
        """How the font's codes decode where Latin-1 would be wrong: the base encoding (a named /Encoding or
        the /BaseEncoding of an encoding dictionary; WinAnsi for 0x80-0x9F when none is named), /Differences glyph
        names for codes below 0x20 or from 0x7F, then the font's /ToUnicode CMap (the producer's own mapping).
        A Type0 font (Identity-H) gets a two-byte table from its /ToUnicode CMap alone. The glyph widths come
        along, for word and line breaks."""
        objs = self.objs
        body = objs.body(num)
        wide = re.search(rb"/Subtype\s*/Type0\b", body) is not None
        metrics = self._cid_widths(body) if wide else self._simple_widths(body)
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
                return _Font(cmap if isinstance(cmap, _Wide) else table, metrics)
            table.update(cmap or {})
        if wide:
            return _Font(table, metrics)
        return _Font({code: text for code, text in table.items() if text != chr(code)}, metrics)

    def _array(self, body: bytes, key: bytes) -> Tuple[Optional[bytes], Optional[int]]:
        """The array under *key* (see _array_value) and the object number it is stored in, if it is referenced.
        Scanning it counts against the width budget, so thousands of fonts that share one huge array cannot spend the
        whole time budget re-reading it."""
        ref = re.search(rb"/" + key + rb"(?![A-Za-z0-9])\s*(\d{1,10})\s+\d{1,5}\s+R", body)
        array = _array_value(self.objs, body, key)
        self.width_budget -= len(array or b"") // 64
        return array, int(ref.group(1)) if ref else None

    def _simple_widths(self, body: bytes) -> Optional[_Metrics]:
        """/Widths from /FirstChar (thousandths of an em; a Type3 font's glyph space is scaled by /FontMatrix)."""
        if self.width_budget <= 0 or not re.search(rb"/Widths(?![A-Za-z0-9])", body):
            return None
        first = re.search(rb"/FirstChar\s+(\d{1,3})\b", body)
        start = int(first.group(1)) if first else 0
        scale = 0.001
        if re.search(rb"/Subtype\s*/Type3\b", body):
            matrix = _NUMBER.match((_array_value(self.objs, body, b"FontMatrix") or b"").strip())
            scale = abs(float(matrix.group())) if matrix else scale
            if not scale < 1e6:  # inf or nan
                scale = 0.001
        ref = re.search(rb"/Widths\s*(\d{1,10})\s+\d{1,5}\s+R", body)
        key = (int(ref.group(1)), start, scale) if ref else None
        if key is not None and key in self.width_cache:
            return self.width_cache[key]
        widths, _ = self._array(body, b"Widths")
        metrics = None
        if widths is not None:
            simple = [0.0] * 256
            for i, tok in enumerate(islice(_NUMBER.finditer(widths), max(0, 256 - start))):
                simple[start + i] = float(tok.group()) * scale
            metrics = _Metrics({chr(code): width for code, width in enumerate(simple)})
        if key is not None:
            self.width_cache[key] = metrics
        return metrics

    def _cid_widths(self, body: bytes) -> Optional[_Metrics]:
        """/W and /DW of the Type0 font's descendant CIDFont (codes are CIDs: Identity-H)."""
        descendants = _refs_value(self.objs, body, b"DescendantFonts")
        cid = self.objs.body(descendants[0]) if descendants else b""
        if not cid or self.width_budget <= 0:
            return None
        dw = re.search(rb"/DW\s+(-?\d{0,10}\.?\d{1,10})(?![\d.])", cid)
        default = float(dw.group(1)) / 1000 if dw else 1.0
        ref = re.search(rb"/W\s*(\d{1,10})\s+\d{1,5}\s+R", cid)
        key = (int(ref.group(1)), default, b"") if ref else None
        if key is not None and key in self.width_cache:  # fonts that share one /W array
            return self.width_cache[key]
        cids: Dict[int, float] = {}
        ranges: List[Tuple[int, int, float]] = []
        budget = min(_MAX_WIDTHS, self.width_budget)
        work = 0
        pending: List[float] = []  # numbers outside a list: "first last width" or "first" before a list
        code: Optional[int] = None  # next CID of the open list, None outside a list (or in a malformed one)
        listing = False
        for tok in _W_TOKENS.finditer(self._array(cid, b"W")[0] or b""):
            work += 1
            if work > budget:
                break
            t = tok.group()
            if t == b"[":
                listing = True
                code = int(pending[0]) if len(pending) == 1 and 0 <= pending[0] < 0x10000 else None
                pending = []
            elif t == b"]":
                listing, code = False, None
            elif listing:
                if code is not None and code < 0x10000:
                    cids[code] = float(t) / 1000
                    code += 1
            else:
                pending.append(float(t))
                if len(pending) == 3:
                    first, last, width = pending[0], pending[1], pending[2] / 1000
                    pending = []
                    if not 0 <= first <= last < 0x10000:  # before int(): a 400-digit number is inf
                        continue
                    lo, hi = int(first), int(last)
                    if hi - lo < 256 and work + hi - lo < budget:
                        work += hi - lo
                        cids.update(dict.fromkeys(range(lo, hi + 1), width))
                    elif len(ranges) < _MAX_W_RANGES:
                        ranges.append((lo, hi, width))
        self.width_budget -= work + 1
        metrics = _Metrics(None, cids, ranges, default)
        if key is not None:
            self.width_cache[key] = metrics
        return metrics

    def page(self, resources: bytes) -> PageFonts:
        """The page's font resource names (``/F1``) with their tables and widths."""
        out: PageFonts = {}
        if not resources:
            return out
        for name, ref in _NAME_REF.findall(_dict_value(self.objs, resources, b"Font"))[:256]:
            font = self.font(int(ref))
            if font.table or font.metrics:
                out[name] = font
        return out


def _shared_table(objs: "_Objects", fonts: _Fonts) -> FontTable:
    """For text read without page resources (file order): the code mappings that all simple fonts agree on."""
    tables = [font.table for font in fonts.tables.values() if not isinstance(font.table, _Wide)]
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
                  fonts: Optional[_Fonts] = None) -> Tuple[List[Tuple[_Stream, PageFonts]], bool]:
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
    out: List[Tuple[_Stream, PageFonts]] = []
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


def _collect(data: bytes, candidates: List[Tuple[_Stream, PageFonts]], deadline: float,
             shared: Optional[FontTable] = None) -> Tuple[str, int, bool]:
    """Text of the content streams among *candidates* (each with its page's fonts), in that order, how
    many streams gave text, and False when a size or time limit stopped the reading early. *shared* decodes
    text whose fonts are unknown (file order)."""
    pieces: List[str] = []
    total = 0
    decoded = 0
    complete = True
    carry = _Carry()
    page_fonts: Optional[PageFonts] = None
    for s, fonts in candidates:
        if fonts is not page_fonts:  # a new page: no current font yet
            page_fonts, carry = fonts, _Carry(None if fonts else shared)
            if pieces and not pieces[-1].endswith("\n"):
                pieces.append("\n")  # a page ends a line
        if total > _MAX_OUT or time.monotonic() > deadline:
            complete = False
            break
        header = s.header
        if _NOT_CONTENT.search(header):
            continue
        raw = _decode(data[s.start:s.end], header)
        if raw is None or (b"BT" not in raw and not carry.in_text):  # a text object may run on from the last stream
            continue
        text = _content_text(raw, deadline, fonts, carry)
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


def _first_page_title(data: bytes, ordered: List[Tuple[_Stream, PageFonts]], deadline: float) -> str:
    """The first page's largest-font text when it stands out from the body text and is short enough to be a
    title (an arXiv PDF has no /Info /Title; "Attention Is All You Need" rather than "1706.03762")."""
    runs: List[Tuple[float, str]] = []
    carry = _Carry()
    first_fonts = ordered[0][1] if ordered else None
    for s, fonts in ordered[:16]:
        if fonts is not first_fonts:
            break  # the second page
        raw = _decode(data[s.start:s.end], s.header)
        if raw is not None and (b"BT" in raw or carry.in_text):
            _content_text(raw, deadline, fonts, carry, runs)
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
        no_fonts: PageFonts = {}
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
