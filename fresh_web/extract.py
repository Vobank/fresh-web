"""Readability-style main-content extraction from HTML to compact Markdown.

Pipeline: parse -> metadata -> drop junk and hidden elements -> pick the main
content node -> render Markdown (headings, paragraphs, lists, tables, code,
links with absolute URLs) -> tidy.
"""

from __future__ import annotations

import re
from datetime import datetime
from itertools import islice
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple, Union

from .dates import date_from_url
from .htmldom import BLOCK, Document, Node, parse_html
from .meta import PageMeta, extract_meta
from .sanitize import clean
from .urls import absolutize

# Elements that never carry main content.
JUNK_TAGS = {
    "nav", "aside", "form", "button", "input", "select", "option", "optgroup", "iframe", "svg",
    "canvas", "video", "audio", "object", "embed", "dialog", "menu", "map", "head", "link",
    "meta", "footer", "label", "datalist", "math", "picture", "source", "track", "frame", "frameset",
}
JUNK_ROLES = {
    "navigation", "contentinfo", "complementary", "search", "dialog", "alertdialog", "menu",
    "menubar", "toolbar", "tablist", "banner", "tooltip", "status", "marquee",
}
_NEG = re.compile(
    r"(?:^|[\s_-])(?:nav|navbar|navigation|menu|menus|sidebar|side-bar|footer|breadcrumbs?|cookies?|"
    r"consent|gdpr|banner|advert|advertisement|ads?|adslot|ad-container|ad-wrapper|sponsor|sponsored|"
    r"promo|promos|newsletter|subscribe|subscription|signup|social|share|sharing|sharebar|related|"
    r"recommended|recirc|comments?|disqus|popup|modal|overlay|skip|skiplink|toc|outbrain|taboola|"
    r"paywall|masthead|widget|widgets|tagcloud|pagination|pager|author-bio|noprint|print-hide|"
    r"mw-editsection|navbox|catlinks|printfooter|reflist|mw-jump-link|hatnote|ambox|sistersitebox|"
    r"vector-header|site-header|global-header|header-nav|top-bar|topbar|toolbar|feedback|rating|"
    r"jump-to|on-this-page|edit-this-page|prev-next|newsletter-signup|dropdown|mw-portlet|"
    r"interlanguage|language-selector|langlinks|vector-menu|vector-page-toolbar)(?:$|[\s_-])",
    re.IGNORECASE,
)
_POS = re.compile(r"article|body|content|entry|main|post|story|text|markdown|prose|blog|docs?\b|documentation", re.I)
_HIDDEN_DECL = re.compile(
    r"(?<![\w-])(?:display\s*:\s*none|visibility\s*:\s*(?:hidden|collapse)"
    r"|(?:left|top|right|bottom|text-indent)\s*:\s*-\s*\d{3,}(?:\.\d+)?\s*(?:px|em|rem|vw|vh|pt|%)?\s*(?:[;!}]|$)"
    r"|clip\s*:\s*rect\(\s*0|clip-path\s*:\s*(?:inset\(\s*(?:50|100)%|circle\(\s*0))"
    r"|(?<![\w-])transform\s*:[^;]*scale(?:3d|x|y)?\(\s*0(?:\.0+)?\s*[,)]",
    re.IGNORECASE,
)
_FONT_SIZE = re.compile(r"(?<![\w-])font-size\s*:\s*(\d*\.?\d+)\s*(px|pt|em|rem|%)?\s*(?:[;!}]|$)", re.IGNORECASE)
_OPACITY = re.compile(r"(?<![\w-])opacity\s*:\s*(\d*\.?\d+)\s*(?:[;!}]|$)", re.IGNORECASE)
_BOX_ZERO = re.compile(r"(?<![\w-])(?:max-)?(?:height|width)\s*:\s*(?:0|1px|0px)\s*(?:[;!}]|$)", re.IGNORECASE)
_OVERFLOW_HIDDEN = re.compile(r"(?<![\w-])overflow(?:-[xy])?\s*:\s*hidden", re.IGNORECASE)
_FG = re.compile(r"(?<![\w-])color\s*:\s*(#[0-9a-f]{3,8}|rgba?\([^)]{0,40}\)|[a-z]{3,20})", re.IGNORECASE)
_BG = re.compile(r"(?<![\w-])background(?:-color)?\s*:\s*(#[0-9a-f]{3,8}|rgba?\([^)]{0,40}\)|[a-z]{3,20})", re.IGNORECASE)
_COLOR_NAMES = {"white": "#ffffff", "black": "#000000"}
_NOT_COLORS = {"inherit", "initial", "unset", "transparent", "currentcolor", "none", "revert"}
_SHOWN = re.compile(r"(?<![\w-])(?:display\s*:\s*(?!none)[a-z-]+|visibility\s*:\s*visible)", re.IGNORECASE)
_HIDING_SELECTOR = re.compile(r"^(?:[a-z][a-z0-9]*)?(?:\.[\w-]+|#[\w-]+)$|^\[hidden\]$", re.IGNORECASE)
MAX_STYLE_RULES = 3000


def _norm_color(value: str) -> str:
    v = re.sub(r"\s+", "", value.lower())
    if v in _NOT_COLORS:
        return ""
    v = _COLOR_NAMES.get(v, v)
    if re.fullmatch(r"#[0-9a-f]{3}", v):
        v = "#" + "".join(c * 2 for c in v[1:])
    return v


def _hidden_decl(style: str) -> bool:
    """Whether a declaration block (inline ``style`` or the body of a rule) hides its element's text."""
    if _HIDDEN_DECL.search(style):
        return True
    m = _FONT_SIZE.search(style)
    if m:
        size, unit = float(m.group(1)), (m.group(2) or "px").lower()
        if size <= {"px": 1, "pt": 1, "em": 0.1, "rem": 0.1, "%": 10}[unit]:
            return True
    m = _OPACITY.search(style)
    if m and float(m.group(1)) <= 0.01:
        return True
    if _BOX_ZERO.search(style) and _OVERFLOW_HIDDEN.search(style):
        return True
    fg, bg = _FG.search(style), _BG.search(style)
    if fg and bg:
        a, b = _norm_color(fg.group(1)), _norm_color(bg.group(1))
        if a and a == b:
            return True
    return False


def _strip_css_comments(css: str) -> str:
    parts: List[str] = []
    pos = 0
    while True:
        i = css.find("/*", pos)
        if i < 0:
            parts.append(css[pos:])
            break
        parts.append(css[pos:i])
        j = css.find("*/", i + 2)
        if j < 0:
            break
        pos = j + 2
    return "".join(parts)


class HideRules:
    """Elements hidden by simple ``<style>`` rules: ``.class``, ``#id``, ``tag.class``, ``tag#id``."""

    __slots__ = ("classes", "ids")

    def __init__(self) -> None:
        self.classes: Set[Tuple[Optional[str], str]] = set()  # (tag or None, class name)
        self.ids: Set[Tuple[Optional[str], str]] = set()

    def __bool__(self) -> bool:
        return bool(self.classes or self.ids)

    def matches(self, node: Node) -> bool:
        tag = node.tag
        ident = node.attrs.get("id")
        if ident and ((None, ident) in self.ids or (tag, ident) in self.ids):
            return True
        if self.classes:
            for c in node.attrs.get("class", "").split():
                if (None, c) in self.classes or (tag, c) in self.classes:
                    return True
        return False


def parse_style_rules(styles: List[str]) -> HideRules:
    """Collect the selectors that hide text. Bounded: at most MAX_STYLE_RULES rules are read, at-rules are skipped
    whole (media queries cannot be evaluated), anything but a simple selector is ignored. Linear time."""
    rules = HideRules()
    count = 0
    # Later rules win: the last decision per selector is kept (a rule that shows the element undoes an earlier hide).
    decisions: Dict[Tuple[str, Optional[str], str], bool] = {}
    for css in styles:
        css = _strip_css_comments(css)
        n, pos = len(css), 0
        while pos < n and count < MAX_STYLE_RULES:
            open_ = css.find("{", pos)
            if open_ < 0:
                break
            selector = css[pos:open_].strip()
            if selector.startswith("@"):
                depth, i = 1, open_ + 1
                while i < n and depth:
                    c = css[i]
                    depth += (c == "{") - (c == "}")
                    i += 1
                pos = i
                continue
            close = css.find("}", open_ + 1)
            if close < 0:
                break
            body = css[open_ + 1:close]
            if "{" in body:  # malformed nesting: resume at the inner block
                pos = open_ + 1
                continue
            pos = close + 1
            count += 1
            hide = _hidden_decl(body)
            if not hide and not _SHOWN.search(body):
                continue
            for sel in selector.split(",")[:20]:
                sel = sel.strip()
                if not _HIDING_SELECTOR.match(sel):
                    continue
                if sel.lower() == "[hidden]":
                    continue  # the attribute itself already hides
                m = re.match(r"([a-z][a-z0-9]*)?([.#])([\w-]+)$", sel, re.IGNORECASE)
                if m:
                    decisions[(m.group(2), (m.group(1) or "").lower() or None, m.group(3))] = hide
    for (kind, tag, name), hide in decisions.items():
        if hide:
            (rules.classes if kind == "." else rules.ids).add((tag, name))
    return rules
_HIDDEN_CLASSES = {
    "sr-only", "visually-hidden", "visuallyhidden", "screen-reader-text", "screen-reader-only",
    "hidden", "d-none", "is-hidden", "invisible", "hide", "u-hidden", "a11y-hidden", "offscreen",
}
_RESPONSIVE_SHOW = re.compile(r"^(sm|md|lg|xl|2xl):(block|flex|grid|inline|inline-block|table)$|^d-(sm|md|lg|xl)-(block|flex|inline)")
_BOILERPLATE = {
    "advertisement", "skip to content", "skip to main content", "skip to navigation", "share", "tweet",
    "subscribe", "sign up", "log in", "sign in", "menu", "close", "print", "email", "copy link",
    "loading...", "loading…", "toggle navigation", "back to top", "cookie settings", "accept cookies",
    "open in app", "listen", "save", "follow", "share this article", "read more", "[edit]",
    "leave a comment", "show caption", "hide caption", "you may also like", "related articles",
    "recommended", "recommended for you", "more stories", "most popular", "trending", "comments",
    "facebook twitter email", "share on facebook", "share on x", "share on twitter", "free article",
}
_BOILERPLATE_RE = re.compile(
    r"^(#+\s*)?(©|\(c\)|photo:|image:|credit:|photograph:|getty images|ap photo)\b.{0,80}$"
    r"|^getting your .{0,30}player ready"
    r"|^(#+\s*)?(you may also like|related( stories| articles)?|recommended( for you)?|read next|more from)\s*:?$"
    r"|^(facebook|twitter|x|email|linkedin|reddit|whatsapp|pinterest|print|copy link)"
    r"(\s+(facebook|twitter|x|email|linkedin|reddit|whatsapp|pinterest|print|copy link))+$",
    re.IGNORECASE,
)
INLINE_CODE_TAGS = {"code", "kbd", "samp", "tt"}
SKIP_RENDER = {"img", "br", "hr", "wbr", "area", "col", "colgroup", "param", "script", "style"}


@dataclass
class Extraction:
    markdown: str
    meta: PageMeta
    hidden_removed: int = 0
    notes: List[str] = field(default_factory=list)
    nav_blocks: List[str] = field(default_factory=list)  # parts of markdown that are blocks of links


def is_hidden(node: Node, rules: Optional[HideRules] = None) -> bool:
    a = node.attrs
    if "hidden" in a or a.get("aria-hidden", "").strip().lower() == "true":
        return True
    if node.tag == "input" and a.get("type", "").lower() == "hidden":
        return True
    style = a.get("style")
    if style and _hidden_decl(style):
        return True
    if rules and rules.matches(node):
        return True
    classes = a.get("class", "").split()
    if classes and _HIDDEN_CLASSES.intersection(c.lower() for c in classes):
        if not any(_RESPONSIVE_SHOW.match(c) for c in classes):
            return True
    return False


class _Seg:
    """Whitespace-normalised text summary of a run of text; summaries combine exactly.

    ``len(" ".join(text.split()))`` of a concatenation can be computed from the parts'
    summaries, so every node's figures come from one bottom-up pass instead of re-reading
    its whole subtree (which made deep pages cost O(depth x nodes)).
    """

    __slots__ = ("chars", "words", "lead", "trail", "ws", "commas")

    def __init__(self, chars: int = 0, words: int = 0, lead: bool = False, trail: bool = False,
                 ws: bool = False, commas: int = 0) -> None:
        self.chars, self.words, self.lead, self.trail, self.ws, self.commas = chars, words, lead, trail, ws, commas

    @classmethod
    def of(cls, text: str) -> "_Seg":
        parts = text.split()
        if not parts:
            return cls(ws=bool(text), commas=0)
        return cls(sum(map(len, parts)), len(parts), text[0].isspace(), text[-1].isspace(), False, text.count(","))

    def add(self, other: "_Seg") -> None:
        if not other.words:
            self.ws = self.ws or other.ws
            if self.words:
                self.trail = self.trail or other.ws
            return
        if not self.words:
            self.chars, self.words, self.trail = other.chars, other.words, other.trail
            self.lead = other.lead or self.ws
            self.commas += other.commas
            return
        joined = not (self.trail or other.lead)
        self.chars += other.chars
        self.words += other.words - (1 if joined else 0)
        self.trail = other.trail
        self.commas += other.commas

    @property
    def length(self) -> int:
        return self.chars + self.words - 1 if self.words else 0


_HAS_HEADING, _HAS_PARAGRAPH, _HAS_LIST = 1, 2, 4
_OWN_KIND = {**{f"h{n}": _HAS_HEADING for n in range(1, 7)}, "p": _HAS_PARAGRAPH,
             **{t: _HAS_LIST for t in ("ul", "ol", "menu", "dir", "dl", "table")}}


def _nav_link_chars(a: Node, length: int) -> int:
    """How much text a link stands for as navigation: its text; for a link over a card with no text of its own
    (`<a aria-label="Headline"></a>` laid over the headline), its label. A link whose text is only code (an API name
    in a list of changes: `heapify_max()`) is a reference, not navigation: 0."""
    if not length:
        return len(" ".join((a.get("aria-label") or a.get("title") or "").split()))
    if all(isinstance(c, Node) and c.tag in INLINE_CODE_TAGS or isinstance(c, str) and not c.strip() for c in a.children):
        return 0
    return length


class _TextLen:
    """Normalised text length, comma count and link text per node, computed in one linear pass.

    Figures describe the tree as it was when the object was built: build a new one after
    the tree changes.
    """

    def __init__(self, root: Node) -> None:
        self._seg: Dict[int, _Seg] = {}
        self._links: Dict[int, int] = {}
        self._nav: Dict[int, Tuple[int, int]] = {}  # (characters, count) of navigation links, see _nav_link_chars
        self._inside: Dict[int, int] = {}  # _HAS_HEADING | _HAS_PARAGRAPH | _HAS_LIST of the descendants
        order: List[Node] = []
        stack: List[Node] = [root]
        while stack:
            node = stack.pop()
            order.append(node)
            stack.extend(c for c in node.children if isinstance(c, Node))
        for node in reversed(order):  # children before parents
            seg = _Seg()
            links = nav_chars = anchors = inside = 0
            for child in node.children:
                if isinstance(child, str):
                    seg.add(_Seg.of(child))
                else:
                    seg.add(self._seg.get(id(child)) or _Seg.of(child.text()))
                    links += self._links.get(id(child), 0)
                    nav_chars += self._nav.get(id(child), (0, 0))[0]
                    anchors += self._nav.get(id(child), (0, 0))[1]
                    inside |= self._inside.get(id(child), 0) | _OWN_KIND.get(child.tag, 0)
            self._seg[id(node)] = seg
            self._links[id(node)] = links + (seg.length if node.tag == "a" else 0)
            self._inside[id(node)] = inside
            if node.tag == "a":
                # A link over a headline and its summary (a card with a paragraph) is the article list's content.
                own = 0 if inside & _HAS_PARAGRAPH else _nav_link_chars(node, seg.length)
                nav_chars, anchors = nav_chars + own, anchors + (1 if own else 0)
            self._nav[id(node)] = (nav_chars, anchors)

    def _get(self, node: Node) -> _Seg:
        seg = self._seg.get(id(node))
        if seg is None:  # node created after the pass: fall back to reading it
            seg = _Seg.of(node.text())
        return seg

    def __call__(self, node: Node) -> int:
        return self._get(node).length

    def commas(self, node: Node) -> int:
        return self._get(node).commas

    def link_chars(self, node: Node) -> int:
        links = self._links.get(id(node))
        if links is None:
            links = sum(len(" ".join(a.text().split())) for a in node.iter("a"))
        return links

    def inside(self, node: Node) -> int:
        """_HAS_HEADING, _HAS_PARAGRAPH and _HAS_LIST of *node*'s descendants."""
        return self._inside.get(id(node), _HAS_HEADING | _HAS_PARAGRAPH | _HAS_LIST)

    def nav_links(self, node: Node) -> Tuple[int, int]:
        """(characters, count) of the navigation links in *node* (see _nav_link_chars; nothing for a node created
        after the pass)."""
        return self._nav.get(id(node), (0, 0))

    def link_density(self, node: Node) -> float:
        total = self(node)
        if not total:
            return 1.0
        return min(1.0, self.link_chars(node) / total)


def _junk_by_name(node: Node) -> bool:
    ident = f"{node.get('class')} {node.get('id')}".strip()
    if not ident:
        return False
    return bool(_NEG.search(ident)) and not _POS.search(ident)


def _prune(doc: Document) -> Tuple[int, int]:
    """Remove junk and hidden elements in place. Returns (hidden elements removed, characters of text they held)."""
    rules = parse_style_rules(doc.styles)
    body = doc.find("body") or doc.root
    # Pruning is top-down, so a node's subtree is still intact when it is examined:
    # figures computed once up front stay exact for every check below.
    tlen = _TextLen(doc.root)
    total = max(1, tlen(body))
    hidden = 0
    hidden_chars = 0
    # Inside <pre>/<code> class names are syntax-highlighting tokens ("token comment", "hljs-comment"),
    # not page furniture, and brackets are code: neither heuristic applies there.
    stack: List[Tuple[Node, bool]] = [(doc.root, False)]
    while stack:
        node, in_code = stack.pop()
        # Each parent's child list is rebuilt once: removing children one by one (list.remove)
        # made pages with many junk siblings quadratic.
        kept: List[Union[Node, str]] = []
        dropped = False
        for child in node.children:
            if not isinstance(child, Node):
                if dropped and not in_code and kept and isinstance(kept[-1], str):
                    # Brackets that only held the removed element ("[<span class=subscription>$</span>]")
                    # would be left behind empty: drop them as well.
                    before, after = kept[-1].rstrip(), child.lstrip()
                    if before[-1:] + after[:1] in ("[]", "()"):
                        kept[-1], child = before[:-1], after[1:]
                kept.append(child)
                dropped = False
                continue
            tag = child.tag
            code = in_code or tag in ("pre", "code")
            drop = False
            if is_hidden(child, rules):
                size = tlen(child)
                if size:
                    hidden += 1
                    hidden_chars += size
                drop = True
            elif tag in JUNK_TAGS or child.get("role").lower() in JUNK_ROLES:
                drop = True
            elif tag == "header" and not any(a.tag in ("article", "main") for a in child.ancestors()):
                drop = True
            elif not code and tag not in ("html", "body", "main", "article") and _junk_by_name(child) \
                    and tlen(child) < 0.4 * total:
                drop = True
            elif tag in ("ul", "ol") and _nav_like_list(child, total, tlen):
                drop = True
            if drop:
                child.parent = None
                dropped = True
                continue
            kept.append(child)
            dropped = False
            stack.append((child, code))
        if len(kept) != len(node.children):
            node.children = kept
    return hidden, hidden_chars


def _nav_like_list(node: Node, total: int, tlen: "_TextLen") -> bool:
    """Long lists made only of short links (language pickers, menus, link farms)."""
    items = [c for c in node.children if isinstance(c, Node) and c.tag == "li"]
    if len(items) < 8:
        return False
    length = tlen(node)
    if not length or length > 0.3 * total:
        return False
    return tlen.link_chars(node) / length >= 0.9 and length / len(items) < 40


def _pick_main(doc: Document, tlen: _TextLen) -> Node:
    body = doc.find("body") or doc.root
    total = tlen(body)
    floor = max(150, int(0.15 * total))

    for node in body.iter():
        if node.get("itemprop").lower() == "articlebody" and tlen(node) >= floor:
            return node
    articles = sorted((a for a in body.iter("article")), key=tlen, reverse=True)
    if articles and tlen(articles[0]) >= floor:
        if len(articles) == 1 or tlen(articles[0]) >= 2 * tlen(articles[1]):
            return articles[0]
    for node in body.iter():
        if node.tag == "main" or node.get("role").lower() == "main":
            if tlen(node) >= floor:
                return node

    # Readability-style scoring of paragraph containers.
    scores: Dict[int, float] = {}
    nodes: Dict[int, Node] = {}
    for node in body.iter():
        if node.tag not in ("p", "pre", "td", "blockquote", "li", "div", "section"):
            continue
        if node.tag in ("div", "section") and any(isinstance(c, Node) and c.tag in BLOCK for c in node.children):
            continue
        length = tlen(node)
        if length < 25:
            continue
        score = 1.0 + tlen.commas(node) + min(length // 100, 3)
        parent = node.parent
        if parent is None:
            continue
        for anc, weight in ((parent, 1.0), (parent.parent, 0.5)):
            if anc is None or anc.tag == "#root":
                continue
            nodes[id(anc)] = anc
            scores[id(anc)] = scores.get(id(anc), 0.0) + score * weight
    if not scores:
        return body
    best_node = body
    best_score = 0.0
    for key, score in scores.items():
        node = nodes[key]
        ident = f"{node.get('class')} {node.get('id')}"
        if _POS.search(ident):
            score += 25
        if _NEG.search(ident):
            score -= 25
        score *= 1.0 - tlen.link_density(node)
        if score > best_score:
            best_node, best_score = node, score
    # Pull in the parent when siblings carry comparable content (multi-column article bodies).
    parent = best_node.parent
    if parent is not None and parent.tag != "#root":
        sibling_score = sum(
            scores.get(id(c), 0.0) for c in parent.children if isinstance(c, Node) and c is not best_node
        )
        if sibling_score >= 0.5 * best_score:
            best_node = parent
    if tlen(best_node) < 0.2 * total and total < 20000:
        return body
    return best_node


def _only_list(item: Node) -> bool:
    """True when a list item contains a single nested list and nothing else."""
    found = False
    for child in item.children:
        if isinstance(child, str):
            if child.strip():
                return False
        elif child.tag in ("ul", "ol") and not found:
            found = True
        elif child.tag not in SKIP_RENDER:
            return False
    return found


def _code_lang(node: Node) -> str:
    for n in [node] + [c for c in node.children if isinstance(c, Node)] + list(islice(node.ancestors(), 2)):
        for cls in n.classes:
            low = cls.lower()
            for prefix in ("language-", "lang-", "highlight-source-", "highlight-"):
                if low.startswith(prefix) and len(low) > len(prefix):
                    lang = low[len(prefix):]
                    if re.fullmatch(r"[a-z0-9+#._-]{1,20}", lang):
                        return lang
    return ""


def _raw_text(node: Node) -> str:
    parts: List[str] = []
    stack: List[Union[Node, str]] = [node]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            parts.append(item)
        elif item.tag == "br":
            parts.append("\n")
        else:
            if item.tag in ("div", "p", "li", "tr") and parts and not parts[-1].endswith("\n"):
                parts.append("\n")
            stack.extend(reversed(item.children))
    return "".join(parts)


_WS = re.compile(r"[ \t\r\f\v\n]+")
_BR = "\x02"


def _collapse_inline(text: str) -> str:
    text = _WS.sub(" ", text)
    if _BR in text:
        text = re.sub(r" *\x02 *", "\n", text)
    return text.strip()


_ANCHOR_GLYPHS = {"¶", "#", "§", "🔗", "link", "permalink", "anchor"}


_MAX_LIST_INDENT = 6  # deeper lists keep this indentation (output stays linear in the input)
_HAS_BLOCK = 1  # _Renderer._subtree_flags bits
_HAS_TABLE = 2
_TABLE_PARTS = {"tr", "thead", "tbody", "tfoot", "caption", "colgroup", "col"}
# Global render budget, a backstop for constructs that would re-render or re-copy content per
# nesting level: nodes visited, and characters produced summed over every level.
_MAX_RENDER_VISITS = 1_500_000
_MAX_RENDER_WORK = 100_000_000


_INNER_BLANK = re.compile(r"\n[^\S\n]*(?=\n)")
_LEAD_BLANK = re.compile(r"^(?:[^\S\n]*\n)+")
_TRAIL_BLANK = re.compile(r"(?:\n[^\S\n]*)+$")


def _drop_blank_lines(content: str) -> str:
    """``"\\n".join(_compact_lines(content))`` for content without code fences, in C speed."""
    text = _TRAIL_BLANK.sub("", _LEAD_BLANK.sub("", _INNER_BLANK.sub("", content)))
    return text if text.strip() else ""


def _compact_lines(content: str) -> List[str]:
    """Drop blank lines (list items stay tight) except inside fenced code blocks."""
    if "```" not in content and "~~~" not in content:
        return _drop_blank_lines(content).split("\n")
    out: List[str] = []
    in_code = False
    for line in content.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
        if line.strip() or in_code:
            out.append(line)
    return out or [""]


_NAV_CANDIDATES = frozenset({"ul", "ol", "menu", "dir", "div", "section", "p", "nav", "aside", "footer", "header"})
_NAV_LINK_DENSITY = 0.8


class _Renderer:
    def __init__(self, base_url: str, links: str, tlen: Optional[_TextLen] = None, root: Optional[Node] = None) -> None:
        self.base_url = base_url
        self.links = links  # "dedupe" | "inline" | "none"
        self.tlen = tlen  # figures of the rendered tree, to find blocks of links
        self.root = root
        self.nav_blocks: List[str] = []  # rendered blocks that are mostly links (see _link_block)
        self._in_nav = 0
        self.seen: Set[str] = set()
        self._flags: Dict[int, int] = {}
        self._list_depth = 0
        self._dl_depth = 0
        self._quote_depth = 0
        self._visits = 0
        self._work = 0
        self.exhausted = False  # the render budget ran out; the output is cut short

    def _subtree_flags(self, node: Node) -> int:
        """Bit flags describing *node*'s descendants: _HAS_BLOCK, _HAS_TABLE.

        Computed bottom-up for the whole subtree and memoised for every node in it, so all
        queries together cost one pass over the tree (asking each level of a deep chain
        separately used to cost O(depth x nodes)).
        """
        flags = self._flags
        key = id(node)
        if key in flags:
            return flags[key]
        order: List[Node] = []
        stack: List[Node] = [node]
        while stack:
            cur = stack.pop()
            order.append(cur)
            stack.extend(c for c in cur.children if isinstance(c, Node) and id(c) not in flags)
        for cur in reversed(order):  # children before parents
            value = 0
            for child in cur.children:
                if isinstance(child, Node):
                    value |= flags[id(child)]
                    if child.tag in BLOCK:
                        value |= _HAS_BLOCK
                    if child.tag == "table":
                        value |= _HAS_TABLE
            flags[id(cur)] = value
        return flags[key]

    def has_block(self, node: Node) -> bool:
        return bool(self._subtree_flags(node) & _HAS_BLOCK)

    def has_table(self, node: Node) -> bool:
        return bool(self._subtree_flags(node) & _HAS_TABLE)

    # -- budget ----------------------------------------------------------------
    def _visit(self) -> bool:
        """Count one rendered node; False once the render budget is used up."""
        self._visits += 1
        if self._visits > _MAX_RENDER_VISITS:
            self.exhausted = True
        return not self.exhausted

    def _spend(self, text: str) -> str:
        """Count characters produced at one level of the output; returns *text* unchanged."""
        self._work += len(text)
        if self._work > _MAX_RENDER_WORK:
            self.exhausted = True
        return text

    # -- inline ----------------------------------------------------------------
    def inline(self, node: Node) -> str:
        if self.exhausted:
            return ""
        parts: List[str] = []
        after_link = False  # the previous child was a link: an adjacent one gets a space between
        for child in node.children:
            if not self._visit():
                break
            if isinstance(child, str):
                parts.append(child)
                after_link = False
                continue
            tag = child.tag
            if tag == "a":
                text = self.link(child)
                if text and after_link:
                    parts.append(" ")
                parts.append(text)
                after_link = after_link or bool(text)
                continue
            after_link = False
            if tag == "br":
                parts.append(_BR)
            elif tag == "img":
                continue
            elif tag in INLINE_CODE_TAGS and node.tag != "pre":
                code = " ".join(child.text().split())
                parts.append(f"`{code}`" if code and "`" not in code else code)
            elif tag in BLOCK:
                parts.append(" " + self.inline(child) + " ")
            else:
                parts.append(self.inline(child))
        return self._spend("".join(parts))

    def link(self, node: Node) -> str:
        text = " ".join(self.inline(node).replace(_BR, " ").split())
        if not text:
            img = next(node.iter("img"), None)
            text = " ".join((img.get("alt") if img is not None else "").split())
        href = node.get("href").strip()
        if not text or (text.lower() in _ANCHOR_GLYPHS and (href.startswith("#") or "headerlink" in node.get("class"))):
            return ""
        url = absolutize(self.base_url, href)
        if self.links == "none" or not url or url.lower().startswith("mailto:") or len(url) > 500:
            return text
        if self.links == "dedupe":
            if url in self.seen:
                return text
            self.seen.add(url)
        if text == url:
            return f"<{url}>"
        text = text.replace("[", "(").replace("]", ")")
        return f"[{text}]({url.replace(' ', '%20').replace(')', '%29')})"

    # -- blocks ----------------------------------------------------------------
    def container(self, node: Node) -> str:
        return self.render_children(node.children)

    def render_children(self, children: List[Union[Node, str]]) -> str:
        blocks: List[str] = []
        pending: List[str] = []

        def flush() -> None:
            text = _collapse_inline("".join(pending))
            pending.clear()
            if text:
                blocks.append(text)

        if self.exhausted:
            return ""
        after_link = False
        for child in children:
            if not self._visit():
                break
            if isinstance(child, str):
                pending.append(child)
                after_link = False
                continue
            tag = child.tag
            if tag == "a" and not self.has_block(child):
                text = self.link(child)
                if text and after_link:
                    pending.append(" ")
                pending.append(text)
                after_link = after_link or bool(text)
                continue
            after_link = False
            if tag == "br":
                pending.append(_BR)
                continue
            if tag in SKIP_RENDER:
                continue
            if tag not in BLOCK and not self.has_block(child):
                if tag in INLINE_CODE_TAGS:
                    code = " ".join(child.text().split())
                    pending.append(f"`{code}`" if code and "`" not in code else code)
                else:
                    pending.append(self.inline(child))
                continue
            flush()
            rendered = self.block(child)
            if rendered:
                blocks.append(rendered)
        flush()
        return self._spend("\n\n".join(b for b in blocks if b.strip()))

    def block(self, node: Node) -> str:
        if self.exhausted:
            return ""
        nav = self._link_block(node)
        self._in_nav += nav
        try:
            text = self._spend(self._block(node))
        finally:
            self._in_nav -= nav
        if nav and text.strip():
            self.nav_blocks.append(text)
        return text

    def _link_block(self, node: Node) -> bool:
        """Whether *node* is a block of links inside the main content: a list, a paragraph or a container without
        headings, paragraphs or lists inside (a row of tags), with three or more links that make up at least
        _NAV_LINK_DENSITY of its text (tag lists, "More on this story" teasers, "See also" link lists), and not the
        bulk of the main content (a page that is a list of links: an index, a list of lists). A list whose items are
        text with a link in it ("Python 3.15.2 · Oct. 25, 2026 · Download") or a headline with its summary stays below
        that; so does a section with its heading or intro."""
        tlen = self.tlen
        if tlen is None or self._in_nav or node is self.root or node.tag not in _NAV_CANDIDATES:
            return False
        if node.tag not in ("ul", "ol", "menu", "dir", "p") and tlen.inside(node):
            return False
        total = tlen(node)
        if not total or (self.root is not None and total > 0.5 * tlen(self.root)):
            return False
        chars, count = tlen.nav_links(node)
        return count >= 3 and chars >= _NAV_LINK_DENSITY * total

    def _block(self, node: Node) -> str:
        tag = node.tag
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = " ".join(self.inline(node).replace(_BR, " ").split())
            return f"{'#' * int(tag[1])} {text}" if text else ""
        if tag in ("ul", "ol", "menu", "dir"):
            return self.list_block(node, ordered=(tag == "ol"))
        if tag == "pre":
            return self.pre(node)
        if tag == "blockquote":
            self._quote_depth += 1
            try:
                inner = self.container(node)
            finally:
                self._quote_depth -= 1
            if not inner:
                return ""
            if self._quote_depth >= _MAX_LIST_INDENT:
                return inner  # like lists: deeper quotes keep the outer levels' markers only
            return "\n".join(("> " + line) if line else ">" for line in inner.split("\n"))
        if tag == "table":
            return self.table(node)
        if tag == "dl":
            return self.dl(node)
        if tag == "hr":
            return ""
        return self.container(node)

    def list_block(self, node: Node, ordered: bool) -> str:
        self._list_depth += 1
        try:
            return self._list_block(node, ordered, indent=self._list_depth <= _MAX_LIST_INDENT)
        finally:
            self._list_depth -= 1

    def _list_block(self, node: Node, ordered: bool, indent: bool) -> str:
        lines: List[str] = []
        index = 1
        try:
            index = int(node.get("start") or 1)
        except ValueError:
            index = 1
        for child in node.children:
            if isinstance(child, str):
                if child.strip():
                    lines.append("- " + " ".join(child.split()))
                continue
            if child.tag in SKIP_RENDER:
                continue
            content = self.container(child) if child.tag == "li" else self.block(child)
            if not content:
                continue
            if child.tag == "li" and _only_list(child):
                # An item holding nothing but a nested list: no empty marker in front of its first item
                # ("- - item"); the list is indented under the previous item, if there is one.
                index += 1
                pad = "  " if indent and lines else ""
                if "```" not in content and "~~~" not in content:
                    body = _drop_blank_lines(content)
                    lines.append(pad + body.replace("\n", "\n" + pad) if pad else body)
                else:
                    lines.extend(pad + ln if ln else "" for ln in _compact_lines(content))
                continue
            marker = f"{index}. " if ordered else "- "
            index += 1
            pad = " " * len(marker) if indent else ""
            if "```" not in content and "~~~" not in content:
                # Whole-string operations instead of a per-line loop: deep lists re-process
                # their content at every level. Past _MAX_LIST_INDENT levels nested items
                # stay at this indentation, so the output stays linear in the input.
                body = _drop_blank_lines(content)
                lines.append(marker + (body.replace("\n", "\n" + pad) if pad else body))
                continue
            sub = _compact_lines(content)
            lines.append(marker + sub[0])
            lines.extend((pad + ln) if ln else "" for ln in sub[1:])
        return "\n".join(lines)

    def pre(self, node: Node) -> str:
        code = _raw_text(node).strip("\n")
        code = "\n".join(line.rstrip() for line in code.split("\n"))
        if not code.strip():
            return ""
        fence = "~~~" if "```" in code else "```"
        return f"{fence}{_code_lang(node)}\n{code}\n{fence}"

    def dl(self, node: Node) -> str:
        # Only the list's own terms: direct dt/dd children, plus those grouped in <div> wrappers
        # (allowed by HTML). Walking every descendant re-rendered nested lists once per level,
        # exponential in time and output.
        # Anything else found there (a <p> or loose text in the list or in a group, content flattened
        # past htmldom.MAX_DEPTH) is rendered in place, as table() keeps stray content: never dropped.
        lines: List[str] = []
        stray: List[Union[Node, str]] = []

        def flush_stray() -> None:
            if stray:
                text = self.render_children(list(stray))
                stray.clear()
                lines.extend(ln for ln in text.split("\n") if ln.strip())

        def visit(children: List[Union[Node, str]], allow_groups: bool, pad: str) -> None:
            for child in children:
                if isinstance(child, Node) and child.tag == "dt":
                    flush_stray()
                    term = " ".join(self.inline(child).replace(_BR, " ").split())
                    if term:  # an empty <dt> is no term; one already ending in a colon gets no second one
                        lines.append(term if term.endswith((":", "：")) else term + ":")
                elif isinstance(child, Node) and child.tag == "dd":
                    flush_stray()
                    text = self.container(child).replace("\n\n", "\n")
                    lines.extend(pad + ln for ln in text.split("\n") if ln.strip())
                elif allow_groups and isinstance(child, Node) and child.tag == "div":
                    visit(child.children, False, pad)
                elif isinstance(child, str) and not child.strip():
                    continue
                else:
                    stray.append(child)

        self._dl_depth += 1
        try:
            visit(node.children, True, "  " if self._dl_depth <= _MAX_LIST_INDENT else "")  # capped indentation
            flush_stray()
        finally:
            self._dl_depth -= 1
        return "\n".join(lines)

    def _rows(self, table: Node) -> List[Node]:
        rows: List[Node] = []
        for child in table.children:
            if not isinstance(child, Node):
                continue
            if child.tag == "tr":
                rows.append(child)
            elif child.tag in ("thead", "tbody", "tfoot"):
                rows.extend(c for c in child.children if isinstance(c, Node) and c.tag == "tr")
        return rows

    def table(self, node: Node) -> str:
        grid = self._table_grid(node)
        # Content sitting directly in the table (browsers move it out of the table; it also
        # appears where nesting deeper than htmldom.MAX_DEPTH was flattened) is kept, not lost.
        stray = [c for c in node.children
                 if (isinstance(c, str) and c.strip()) or (isinstance(c, Node) and c.tag not in _TABLE_PARTS)]
        if not stray:
            return grid
        extra = self.render_children(stray)
        return "\n\n".join(p for p in (grid, extra) if p)

    def _table_grid(self, node: Node) -> str:
        rows = self._rows(node)
        grid: List[List[str]] = []
        rendered: List[List[str]] = []  # each cell is rendered exactly once (nested tables were exponential)
        header_row = False
        layout = False
        for r_index, row in enumerate(rows):
            cells = [c for c in row.children if isinstance(c, Node) and c.tag in ("td", "th")]
            if not cells:
                continue
            if r_index == 0 and all(c.tag == "th" for c in cells):
                header_row = True
            values: List[str] = []
            texts: List[str] = []
            for cell in cells:
                if self.has_table(cell):
                    layout = True
                text = self.container(cell)
                texts.append(text)
                if len(text) > 400 or text.count("\n\n") > 2:
                    layout = True
                values.append(" ".join(text.replace("|", "\\|").split()))
                try:
                    span = min(int(cell.get("colspan") or 1), 20)
                except ValueError:
                    span = 1
                values.extend([""] * (span - 1))
            grid.append(values)
            rendered.append(texts)
        if not grid:
            return ""
        width = max(len(r) for r in grid)
        if layout or width < 2:
            return self.container_of_cells(rendered)
        if len(grid) == 1 and not header_row:
            return " | ".join(v for v in grid[0] if v)
        for r in grid:
            r.extend([""] * (width - len(r)))
        caption = next((c for c in node.children if isinstance(c, Node) and c.tag == "caption"), None)
        out: List[str] = []
        if caption is not None:
            cap = " ".join(caption.text().split())
            if cap:
                out.append(f"Table: {cap}")
        out.append("| " + " | ".join(grid[0]) + " |")
        out.append("|" + "---|" * width)
        out.extend("| " + " | ".join(r) + " |" for r in grid[1:])
        return "\n".join(out)

    def container_of_cells(self, rows: List[List[str]]) -> str:
        """Layout tables / infoboxes: 'label: value' for two-cell rows, paragraphs otherwise.

        *rows* holds the already rendered text of each row's cells.
        """
        parts: List[str] = []
        kv_run: List[str] = []
        for cell_texts in rows:
            texts = [t for t in cell_texts if t]
            if len(texts) == 2 and len(texts[0]) <= 80 and len(texts[1]) <= 400:
                kv_run.append(f"{' '.join(texts[0].split())}: {' '.join(texts[1].split())}")
                continue
            if kv_run:
                parts.append("\n".join(kv_run))
                kv_run = []
            parts.extend(texts)
        if kv_run:
            parts.append("\n".join(kv_run))
        return "\n\n".join(parts)


def _tidy(markdown: str) -> str:
    out: List[str] = []
    in_code = False
    prev_para = None
    for raw in markdown.split("\n"):
        line = raw.rstrip()
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
            out.append(line)
            continue
        if in_code:
            out.append(line)
            continue
        bare = line.strip().lower()
        if bare in _BOILERPLATE or (len(bare) < 120 and _BOILERPLATE_RE.match(bare)):
            continue
        if line and line == prev_para and not line.startswith(("|", "-", ">")):
            continue  # repeated paragraph (common with responsive duplicates)
        if line:
            prev_para = line
        out.append(line)
    text = "\n".join(out)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# A date after a label in the visible text: "Last updated March 3, 2004", "Release Date: Feb. 4, 2025"
# (python.org), "Published on 4 February 2025", "Date published: 2025-02-04", "Posted on November 10, 2026".
_VISIBLE_DATE = re.compile(
    r"\b(?:(?P<rel>released|release\s+date)|(?P<post>posted)"
    r"|(?P<pub>published|publication\s+date|date\s+published|published\s+date)"
    r"|(?:last\s+)?(?:updated|modified|revised|last\s+update|date\s+modified))(?:\s+on)?\s*(?P<colon>:)?\s*"
    r"(?P<date>[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?,?\s+\d{4}"
    r"|\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
# "The iPhone 16 was released on …", "will be posted on …": the verb in a sentence, not a label.
_AUX_BEFORE = re.compile(r"\b(?:was|were|is|are|be|been|being|will|would|has|have|had|gets?|got)\s+(?:\w+\s+)?$", re.I)
_BLOCK_SEP = "\x1e"
_BYLINE_SEP = re.compile(r"[·•|]|\s[—–]\s")


def _visible_date(doc: Document) -> Tuple[Optional[datetime], bool]:
    """Fallback for pages without metadata: a labelled date in the visible text, and whether the label
    names a publication or release ("Release Date: Feb. 4, 2025") rather than an update.

    A label followed by ":" beats one that starts a block ("Posted on November 10, 2026" in a footer),
    which beats one inside a sentence; among equals the first wins. "Released" and "posted" are also
    ordinary verbs ("The iPhone 16 was released on September 20, 2024"), so they count only as labels:
    "posted" with a colon or at the start of a block, a release label only with a colon. A bare "Release
    date July 16, 2010" is how infoboxes and spec tables give the release of the film or product the page
    is about, not the date of the page.
    """
    from .dates import parse_date

    body = doc.find("body") or doc.root
    blocks = (" ".join(part.split()) for part in body.text(blocks=True, sep=_BLOCK_SEP).split(_BLOCK_SEP))
    text = "\n".join(part for part in blocks if part)
    best: Optional[Tuple[int, datetime, bool]] = None
    for chunk in (text[:3000], text[-3000:]):
        # The tail (footer) is read only when the head found no labelled date: a date inside a sentence
        # ("The report, published on 3 May 2019, …") gives way to a footer's "Last updated: November 10, 2026".
        if best is not None and best[0] > 0:
            break
        for m in _VISIBLE_DATE.finditer(chunk):
            before = chunk[:m.start()].rsplit("\n", 1)[-1]
            # A byline separator starts a label too: "By Jane Doe · Posted on November 10, 2026".
            starts_block = not _BYLINE_SEP.split(before)[-1].strip(" -*")
            strength = 2 if m.group("colon") else 1 if starts_block else 0
            if (m.group("rel") or m.group("post")) and (
                    # "Release date" needs a colon; a bare "Released Oct 8, 2024" heading a block counts.
                    strength < (2 if m.group("rel") and m.group("rel").lower() != "released" else 1)
                    or _AUX_BEFORE.search(before)):
                continue
            if best is not None and strength <= best[0]:
                continue
            dt = parse_date(m.group("date"))
            if dt:
                best = (strength, dt, bool(m.group("rel") or m.group("post") or m.group("pub")))
    return (best[1], best[2]) if best else (None, False)


def extract_html(html: str, base_url: str, links: str = "dedupe", headers: Optional[Dict[str, str]] = None) -> Extraction:
    """Extract the main content of *html* as Markdown plus metadata."""
    doc = parse_html(html)
    meta = extract_meta(doc, headers)
    notes: List[str] = []
    if meta.published is None and meta.modified is None:
        dt, published = _visible_date(doc)
        if published:
            meta.published = dt
        else:
            meta.modified = dt
    if meta.published is None and meta.modified is None:
        meta.published = date_from_url(base_url)
        if meta.published:
            notes.append("published date taken from the URL path (none in the page itself)")
    base = base_url
    if doc.base_href:
        base = absolutize(base_url, doc.base_href) or base_url
    hidden, hidden_chars = _prune(doc)
    tlen = _TextLen(doc.root)
    main = _pick_main(doc, tlen)
    renderer = _Renderer(base, links, tlen, main)
    markdown = _tidy(clean(renderer.block(main)))
    exhausted = renderer.exhausted
    if hidden:
        notes.append(f"[hidden page text removed: {hidden_chars} chars] {hidden} element(s) hidden from view "
                     f"(inline or stylesheet rules, screen-reader-only labels included) were dropped")
    if len(markdown) < 200 and not exhausted:
        # Some pages put everything in odd containers: retry with the whole body.
        body = doc.find("body") or doc.root
        if body is not main:
            second = _Renderer(base, links, tlen, body)
            fallback = _tidy(clean(second.block(body)))
            if len(fallback) > len(markdown):
                markdown, exhausted, renderer = fallback, second.exhausted, second
    if exhausted:
        notes.append("the page's markup is too complex to render completely (render budget reached); "
                     "the text is cut short")
    nav_blocks = [b for b in (_tidy(clean(text)) for text in renderer.nav_blocks) if b]
    return Extraction(markdown=markdown, meta=meta, hidden_removed=hidden, notes=notes, nav_blocks=nav_blocks)
