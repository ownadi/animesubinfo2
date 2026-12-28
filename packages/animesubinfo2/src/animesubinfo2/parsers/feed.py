"""The site's RSS feed of new and updated subtitles."""

import hashlib
from html.parser import HTMLParser

from ..errors import ParseError

_FIELDS = ("guid", "link", "pubdate")


class FeedParser(HTMLParser):
    """Reads the newest entry of ``/rss/napisy`` and stops.

    Only whether the feed changed matters, not what changed, so the first
    item is all that is looked at: a new or updated subtitle always becomes
    the first item, with an id that differs from every earlier one.

    The feed is XML, read here with the HTML tokenizer the page parsers use:
    it works on partial input and expands no entities of its own.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.done = False
        self._is_feed = False
        self._in_item = False
        self._field: str | None = None
        self._values: dict[str, str] = dict.fromkeys(_FIELDS, "")

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.done:
            return
        if tag == "channel":
            self._is_feed = True
        elif tag == "item":
            self._in_item = True
        elif self._in_item and tag in _FIELDS:
            self._field = tag

    def handle_data(self, data: str) -> None:
        if self._field is not None and not self.done:
            self._values[self._field] += data

    def handle_endtag(self, tag: str) -> None:
        if self.done:
            return
        if tag == self._field:
            self._field = None
        elif tag in ("item", "channel"):
            # The first item is complete, or the feed has no items at all.
            self.done = True

    def fingerprint(self) -> str:
        """A short token that changes whenever the newest entry does.

        Raises:
            ParseError: The document is not the feed.
        """
        if not self._is_feed:
            raise ParseError("feed", "no <channel> element")
        newest = "\n".join(self._values[field].strip() for field in _FIELDS)
        return hashlib.blake2s(newest.encode(), digest_size=6).hexdigest()
