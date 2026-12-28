"""Parser for search result pages (``/szukaj?q=...``)."""

import re

from ..models import AnimeSummary, AnimeType
from ._base import Attrs, Node, StreamParser, last_page_of, path_of

_ANIME_PATH = re.compile(r"^/anime/([^/]+)$")
_FOUND_AS = "znaleziono jako:"


class SearchParser(StreamParser):
    """Collects the anime cards of a search (or catalogue) page.

    The page renders every result twice, as a card and as a table row; only
    the cards are read.
    """

    def __init__(self) -> None:
        super().__init__()
        self.results: list[AnimeSummary] = []
        self.last_page = 1

    def wants(self, tag: str, attrs: Attrs) -> bool:
        if tag == "a":
            return self._is_card(attrs)
        return tag == "nav" and attrs.get("role") == "navigation"

    def on_fragment(self, node: Node) -> None:
        if node.tag == "nav":
            self.last_page = max(self.last_page, last_page_of(node))
            return
        result = self._parse_card(node)
        if result is not None:
            self.results.append(result)

    @staticmethod
    def _is_card(attrs: Attrs) -> bool:
        # Cards carry the entry key on the link itself; table rows put it on
        # the <tr>, which is what keeps the duplicates out.
        return attrs.get("wire:key", "").startswith("entry-") and bool(
            _ANIME_PATH.match(path_of(attrs.get("href", "")))
        )

    @staticmethod
    def _parse_card(card: Node) -> AnimeSummary | None:
        match = _ANIME_PATH.match(path_of(card.attrs["href"]))
        heading = card.find("h2")
        if match is None or heading is None:
            return None

        title = heading.text()
        matched_title: str | None = None
        anime_type = AnimeType.UNKNOWN
        for node in card.iter():
            if node is heading:
                break
            if node.tag == "span" and anime_type is AnimeType.UNKNOWN:
                anime_type = AnimeType.from_label(node.text())

        for paragraph in card.find_all("p"):
            text = paragraph.text()
            if text.startswith(_FOUND_AS):
                matched_title = text[len(_FOUND_AS) :].strip() or None
            elif text.startswith("→"):
                # Catalogue pages list alternative titles as their own cards
                # pointing at the main title.
                matched_title, title = title, text[1:].strip() or title

        text = card.text()
        subtitles = re.search(r"(\d+)\s+napis", text)
        episodes = re.search(r"(\d+)\s+odc", text)
        return AnimeSummary(
            slug=match.group(1),
            title=title,
            type=anime_type,
            matched_title=matched_title,
            subtitle_count=int(subtitles.group(1)) if subtitles else 0,
            episode_count=int(episodes.group(1)) if episodes else None,
        )
