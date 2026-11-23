"""A forgiving, bounded HTML tree builder on top of :class:`html.parser.HTMLParser`.

It applies the handful of implicit-close rules that matter for real-world pages
(``<p>``, ``<li>``, table cells, ...), caps nesting depth so pathological pages
cannot exhaust the recursion limit, and drops script/style bodies early.
"""

from __future__ import annotations

from html.parser import HTMLParser
from typing import Dict, Iterator, List, Optional, Union

VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
    "param", "source", "track", "wbr", "keygen",
}
# Elements whose text we never want (JSON-LD scripts are kept separately).
MAX_STYLE_CHARS = 200_000
RAW_DROP = {"script", "style", "noscript", "template", "textarea", "title"}
BLOCK = {
    "address", "article", "aside", "blockquote", "body", "center", "dd", "details", "dialog",
    "dir", "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2",
    "h3", "h4", "h5", "h6", "header", "hgroup", "hr", "html", "li", "main", "menu", "nav", "ol",
    "p", "pre", "section", "summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
    "caption", "colgroup", "legend", "option", "optgroup", "select", "iframe", "video", "audio",
    "picture", "canvas", "svg", "math", "object",
}
_CLOSES_P = {
    "address", "article", "aside", "blockquote", "details", "dialog", "div", "dl", "fieldset",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6", "header",
    "hgroup", "hr", "main", "menu", "nav", "ol", "p", "pre", "section", "table", "ul",
}
# tag -> tags that, when open, are implicitly closed by it (stopping at the given boundaries)
_IMPLICIT = {
    "li": ({"li"}, {"ul", "ol", "menu"}),
    "dt": ({"dt", "dd"}, {"dl"}),
    "dd": ({"dt", "dd"}, {"dl"}),
    "tr": ({"tr", "td", "th"}, {"table", "thead", "tbody", "tfoot"}),
    "td": ({"td", "th"}, {"tr", "table"}),
    "th": ({"td", "th"}, {"tr", "table"}),
    "thead": ({"tbody", "thead", "tfoot", "tr", "td", "th"}, {"table"}),
    "tbody": ({"tbody", "thead", "tfoot", "tr", "td", "th"}, {"table"}),
    "tfoot": ({"tbody", "thead", "tfoot", "tr", "td", "th"}, {"table"}),
    "option": ({"option"}, {"select", "datalist", "optgroup"}),
}

MAX_DEPTH = 160
MAX_NODES = 400_000


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: Optional[Dict[str, str]] = None, parent: Optional["Node"] = None) -> None:
        self.tag = tag
        self.attrs: Dict[str, str] = attrs or {}
        self.children: List[Union["Node", str]] = []
        self.parent = parent

    def get(self, name: str, default: str = "") -> str:
        return self.attrs.get(name, default)

    @property
    def classes(self) -> List[str]:
        return self.attrs.get("class", "").split()

    def iter(self, tag: Optional[str] = None) -> Iterator["Node"]:
        """Depth-first iteration over element descendants (including self), iteratively."""
        stack: List[Node] = [self]
        while stack:
            node = stack.pop()
            if tag is None or node.tag == tag:
                yield node
            for child in reversed(node.children):
                if isinstance(child, Node):
                    stack.append(child)

    def text(self, blocks: bool = False, sep: str = " ") -> str:
        """All descendant text, concatenated (no whitespace normalisation). With *blocks*, block elements
        and <br> are separated by *sep* ("<p>3.13.2</p><p>Release Date" is not "3.13.2Release Date")."""
        parts: List[str] = []
        stack: List[Union[Node, str]] = [self]
        while stack:
            item = stack.pop()
            if isinstance(item, str):
                parts.append(item)
            elif blocks and (item.tag in BLOCK or item.tag == "br"):
                stack.append(sep)
                stack.extend(reversed(item.children))
                stack.append(sep)
            else:
                stack.extend(reversed(item.children))
        return "".join(parts)

    def remove(self) -> None:
        if self.parent is not None:
            try:
                self.parent.children.remove(self)
            except ValueError:
                pass
            self.parent = None

    def ancestors(self) -> Iterator["Node"]:
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<Node {self.tag} {self.attrs.get('id', '')} {self.attrs.get('class', '')[:30]}>"


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root")
        self.stack: List[Node] = [self.root]
        # How many elements of each tag are open: lets the checks below skip scanning the stack
        # (up to MAX_DEPTH long) when the tag they look for is not open at all, the common case.
        self.open: Dict[str, int] = {}
        self.raw_tag: Optional[str] = None  # inside a dropped raw element
        self.raw_keep: Optional[Node] = None  # JSON-LD script being captured
        self.json_ld: List[str] = []
        self.styles: List[str] = []  # <style> bodies, capped in total (read by the hidden-text rules)
        self.style_parts: List[str] = []
        self.style_size = 0
        self.title_parts: List[str] = []
        self.in_title = False
        self.title_done = False
        self.nodes = 0
        self.base_href: Optional[str] = None
        self._run_node: Optional[Node] = None  # node receiving the current run of text
        self._run: List[str] = []

    # -- helpers -------------------------------------------------------------
    def _current(self) -> Node:
        return self.stack[-1]

    def _push(self, node: Node) -> None:
        self.stack.append(node)
        self.open[node.tag] = self.open.get(node.tag, 0) + 1

    def _truncate(self, i: int) -> None:
        for node in self.stack[i:]:
            self.open[node.tag] -= 1
        del self.stack[i:]

    def _close_implicit(self, tag: str) -> None:
        if tag in _CLOSES_P:
            self._pop_if_open("p", boundaries={"button", "table", "td", "th", "li", "div", "section", "article"})
        rule = _IMPLICIT.get(tag)
        if rule and any(self.open.get(t) for t in rule[0]):
            closes, bounds = rule
            for i in range(len(self.stack) - 1, 0, -1):
                t = self.stack[i].tag
                if t in bounds:
                    break
                if t in closes:
                    self._truncate(i)
                    break

    def _pop_if_open(self, tag: str, boundaries: set) -> None:
        if not self.open.get(tag):
            return
        for i in range(len(self.stack) - 1, 0, -1):
            t = self.stack[i].tag
            if t == tag:
                self._truncate(i)
                return
            if t in boundaries:
                return

    # -- HTMLParser callbacks -------------------------------------------------
    def handle_starttag(self, tag: str, attrs: List) -> None:
        tag = tag.lower()
        if self.raw_tag is not None:
            return
        attr_map: Dict[str, str] = {}
        for k, v in attrs:
            if k and k not in attr_map:
                attr_map[k.lower()] = v if v is not None else ""
        if tag == "base" and self.base_href is None and attr_map.get("href"):
            self.base_href = attr_map["href"]
        if tag == "title":
            self.in_title = True
            self.raw_tag = "title"
            return
        if tag in RAW_DROP:
            if tag == "script" and "ld+json" in attr_map.get("type", "").lower():
                self.raw_keep = Node("script", attr_map)
            self.raw_tag = tag
            if tag == "style":
                self.style_parts = []
            return
        self.nodes += 1
        if self.nodes > MAX_NODES:
            return
        self.flush_text()  # pending text precedes the new element
        self._close_implicit(tag)
        parent = self._current()
        node = Node(tag, attr_map, parent)
        parent.children.append(node)
        if tag in VOID:
            return
        if len(self.stack) < MAX_DEPTH:
            self._push(node)
        # Beyond MAX_DEPTH the element is kept but its content flattens into the parent.

    def handle_startendtag(self, tag: str, attrs: List) -> None:
        self.handle_starttag(tag, attrs)
        tag = tag.lower()
        if tag not in VOID and self.raw_tag is None and self.stack[-1].tag == tag and len(self.stack) > 1:
            self._truncate(len(self.stack) - 1)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self.raw_tag is not None:
            if tag == self.raw_tag:
                if tag == "title":
                    self.in_title = False
                    self.title_done = bool("".join(self.title_parts).strip())
                self.raw_tag = None
                if tag == "style" and self.style_parts:
                    self.styles.append("".join(self.style_parts))
                    self.style_parts = []
                if self.raw_keep is not None:
                    self.json_ld.append("".join(c for c in self.raw_keep.children if isinstance(c, str)))
                    self.raw_keep = None
            return
        if tag in VOID:
            return
        if not self.open.get(tag):
            # Not open: a stray end tag (a stray </p> creates an empty paragraph in browsers;
            # ignoring it is equivalent).
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                self._truncate(i)
                return
            if len(self.stack) - i > 40:  # don't unwind half the document for a stray tag
                return

    def handle_data(self, data: str) -> None:
        if self.raw_tag is not None:
            if self.in_title:
                if not self.title_done:
                    self.title_parts.append(data)
            elif self.raw_keep is not None:
                self.raw_keep.children.append(data)
            elif self.raw_tag == "style" and self.style_size < MAX_STYLE_CHARS:
                self.style_parts.append(data)
                self.style_size += len(data)
            return
        if not data:
            return
        node = self._current()
        if node is not self._run_node:
            self.flush_text()
            self._run_node = node
        self._run.append(data)

    def flush_text(self) -> None:
        """Attach the pending run of text to its node as one string.

        Text arriving in many pieces (split by stray end tags, comments, or tags dropped past
        MAX_NODES) is collected in a list and joined once: appending to the last string child
        each time copied it again and again (quadratic; 5 MB took 28 s).
        """
        if self._run:
            node = self._run_node
            text = "".join(self._run)
            self._run = []
            if node.children and isinstance(node.children[-1], str):
                node.children[-1] += text
            else:
                node.children.append(text)
        self._run_node = None


class Document:
    """Parsed HTML plus the side-channel data the extractor needs."""

    def __init__(self, root: Node, title: str, json_ld: List[str], base_href: Optional[str],
                 styles: Optional[List[str]] = None) -> None:
        self.styles = styles or []
        self.root = root
        self.title = title
        self.json_ld = json_ld
        self.base_href = base_href

    def find(self, tag: str) -> Optional[Node]:
        return next(self.root.iter(tag), None)


def parse_html(html: str) -> Document:
    builder = _TreeBuilder()
    try:
        builder.feed(html)
        builder.close()
    except (AssertionError, ValueError, IndexError):  # very malformed markup: keep what we have
        pass
    builder.flush_text()
    return Document(builder.root, "".join(builder.title_parts).strip(), builder.json_ld, builder.base_href, builder.styles)
