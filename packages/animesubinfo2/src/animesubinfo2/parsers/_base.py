"""Streaming HTML parsing shared by the page parsers.

Pages are fed to the parser chunk by chunk as they download. Instead of
tracking row and column counters, a parser names the small elements it cares
about (a result card, a ``<dl>``, a heading); each is collected into a tiny
node tree and handed over the moment its end tag arrives. The rest of the
document is skipped without being stored.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit

_VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
)

Attrs = dict[str, str]


@dataclass(slots=True)
class Node:
    tag: str
    attrs: Attrs
    children: "list[Node | str]" = field(default_factory=lambda: [])

    def iter(self) -> "Iterator[Node]":
        """This node and all element descendants, in document order."""
        yield self
        for child in self.children:
            if isinstance(child, Node):
                yield from child.iter()

    def find_all(self, tag: str) -> "list[Node]":
        return [node for node in self.iter() if node.tag == tag and node is not self]

    def find(self, tag: str) -> "Node | None":
        return next(iter(self.find_all(tag)), None)

    def raw_text(self) -> str:
        """Text content with ``<br>`` as a newline, whitespace untouched."""
        parts: list[str] = []
        for child in self.children:
            if isinstance(child, str):
                parts.append(child)
            elif child.tag == "br":
                parts.append("\n")
            else:
                parts.append(child.raw_text())
        return "".join(parts)

    def text(self) -> str:
        """Text content with runs of whitespace collapsed."""
        return " ".join(self.raw_text().split())


class StreamParser(HTMLParser):
    """Base class: collects wanted elements inside ``<main>`` as they arrive.

    Subclasses implement `wants` (should this start tag begin a fragment?) and
    `on_fragment` (the element just closed). `done` flips to True once nothing
    further in the document matters, so callers can stop feeding.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.done = False
        self._in_main = False
        self._stack: list[Node] = []

    # -- hooks ------------------------------------------------------------- #

    def wants(self, tag: str, attrs: Attrs) -> bool:
        raise NotImplementedError

    def on_fragment(self, node: Node) -> None:
        raise NotImplementedError

    # -- HTMLParser -------------------------------------------------------- #

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.done:
            return
        if not self._in_main:
            self._in_main = tag == "main"
            return
        attributes = {name: value or "" for name, value in attrs}
        if self._stack:
            node = Node(tag, attributes)
            self._stack[-1].children.append(node)
            if tag not in _VOID:
                self._stack.append(node)
            return
        if tag not in _VOID and self.wants(tag, attributes):
            self._stack.append(Node(tag, attributes))

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Self-closing syntax: record the element but never descend into it.
        if self.done or not self._in_main or not self._stack:
            return
        self._stack[-1].children.append(Node(tag, {name: value or "" for name, value in attrs}))

    def handle_endtag(self, tag: str) -> None:
        if self.done or not self._in_main:
            return
        if not self._stack:
            if tag == "main":
                self.done = True
            return
        # Tolerate unclosed inner elements: unwind to the matching open tag.
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index].tag == tag:
                break
        else:
            if tag in _VOID:
                return
            # The tag closes an ancestor of the fragment, so the fragment's
            # own end tag is missing: it ends here.
            index = 0
        root = self._stack[0]
        del self._stack[index:]
        if not self._stack:
            self.on_fragment(root)
            if tag == "main":
                self.done = True

    def handle_data(self, data: str) -> None:
        if self._stack and not self.done:
            self._stack[-1].children.append(data)


def path_of(href: str) -> str:
    """Path component of an absolute or relative link, without a trailing slash."""
    return urlsplit(href).path.rstrip("/")


_PAGE = re.compile(r"[?&]page=(\d+)")


def last_page_of(nav: Node) -> int:
    """Number of pages according to a pagination ``<nav>``; at least 1.

    Other pages are links carrying ``page=N``; the current page is a plain
    ``aria-current`` element, which matters on the last page.
    """
    pages = [
        int(match.group(1))
        for link in nav.find_all("a")
        if (match := _PAGE.search(link.attrs.get("href", "")))
    ]
    pages += [
        number
        for node in nav.iter()
        if node.attrs.get("aria-current") == "page"
        and (number := first_int(node.text())) is not None
    ]
    return max(pages, default=1)


def first_int(text: str) -> int | None:
    match = re.search(r"\d+", text)
    return int(match.group()) if match else None
