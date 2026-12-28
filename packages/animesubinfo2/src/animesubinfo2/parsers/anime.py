"""Parser for anime pages (``/anime/<slug>``): the anime and its subtitles."""

import re
from datetime import date

from ..errors import ParseError
from ..models import AltTitle, Anime, AnimePage, AnimeType, Rating, SubtitleSummary
from ._base import Attrs, Node, StreamParser, first_int, last_page_of, path_of

_SUBTITLE_PATH = re.compile(r"^/anime/([^/]+)/napisy/([^/]+)$")
_DATE = re.compile(r"^(\d{2})\.(\d{2})\.(\d{4})$")
_DOWNLOADS = re.compile(r"^(\d+)\s+pobra")
_ALT_TITLES_HEADING = "alternatywne tytuły"


def parse_episodes(label: str) -> tuple[int | None, int | None]:
    """Episode span of a label such as "Odcinek 5"; ``(None, None)`` for specials."""
    numbers = [int(number) for number in re.findall(r"\d+", label)]
    if not numbers:
        return None, None
    return numbers[0], numbers[-1] if len(numbers) > 1 else None


def parse_rating(text: str) -> Rating:
    """Vote counts from either wording the site uses.

    Listings say "Oceny: dobre 9, średnie 1, słabe 0" (label, then count);
    subtitle pages say "9 dobrych · 1 średnia · 0 słabych" (count, then label).
    """
    label_first = text.lstrip().casefold().startswith("oceny")

    def count(word: str) -> int:
        pattern = rf"{word}\w*\W+(\d+)" if label_first else rf"(\d+)\s+{word}"
        match = re.search(pattern, text)
        return int(match.group(1)) if match else 0

    return Rating(good=count("dobr"), average=count("średni"), bad=count("słab"))


def _leaf_spans(node: Node, *, skip: Node | None) -> list[str]:
    """Texts of innermost ``<span>`` elements outside the `skip` subtree."""
    texts: list[str] = []
    for child in node.children:
        if isinstance(child, str) or child is skip:
            continue
        if child.tag == "span" and not child.find_all("span"):
            texts.append(child.text())
        else:
            texts.extend(_leaf_spans(child, skip=skip))
    return texts


class AnimePageParser(StreamParser):
    """Reads one page of an anime's subtitle listing."""

    def __init__(self, slug: str, *, page: int = 1) -> None:
        super().__init__()
        self._slug = slug
        self._page = page
        self._title: str | None = None
        self._type = AnimeType.UNKNOWN
        self._translated: int | None = None
        self._episodes: int | None = None
        self._alt_titles: list[AltTitle] = []
        self._subtitles: list[SubtitleSummary] = []
        self._total: int | None = None
        self._last_page = 1
        self._expect_alt_titles = False

    def wants(self, tag: str, attrs: Attrs) -> bool:
        if tag in ("h1", "h2", "dl"):
            return True
        if tag == "a":
            return bool(_SUBTITLE_PATH.match(path_of(attrs.get("href", ""))))
        if tag == "div":
            return self._expect_alt_titles
        return tag == "nav" and attrs.get("role") == "navigation"

    def on_fragment(self, node: Node) -> None:
        if node.tag == "h1":
            if self._title is None:
                self._title = node.text()
        elif node.tag == "h2":
            self._on_heading(node.text())
        elif node.tag == "dl":
            self._on_info(node)
        elif node.tag == "a":
            self._on_subtitle(node)
        elif node.tag == "div":
            self._on_alt_titles(node)
        else:
            self._last_page = max(self._last_page, last_page_of(node))

    def result(self) -> AnimePage:
        if self._title is None:
            raise ParseError(f"anime page {self._slug!r}", "no title heading found")
        anime = Anime(
            slug=self._slug,
            title=self._title,
            type=self._type,
            alt_titles=tuple(self._alt_titles),
            translated_episodes=self._translated,
            episode_count=self._episodes,
        )
        return AnimePage(
            anime=anime,
            subtitles=tuple(self._subtitles),
            total=self._total if self._total is not None else len(self._subtitles),
            page=self._page,
            last_page=max(self._last_page, self._page),
        )

    def _on_heading(self, text: str) -> None:
        self._expect_alt_titles = text.casefold() == _ALT_TITLES_HEADING
        # "Napisy (154)" or "Napisy do odcinka 5 (8)"
        match = re.match(r"^Napisy\b.*\((\d+)\)$", text)
        if match:
            self._total = int(match.group(1))

    def _on_info(self, info: Node) -> None:
        terms, values = info.find_all("dt"), info.find_all("dd")
        for term, value in zip(terms, values):
            label = term.text().casefold()
            if label == "typ":
                self._type = AnimeType.from_label(value.text())
            elif label.startswith("przetłumaczone"):
                translated, _, total = value.text().partition("/")
                self._translated = first_int(translated)
                self._episodes = first_int(total)

    def _on_alt_titles(self, container: Node) -> None:
        self._expect_alt_titles = False
        for row in container.iter():
            spans = [child for child in row.children if isinstance(child, Node) and child.tag == "span"]
            if spans and (title := spans[0].text()):
                language = spans[1].text() if len(spans) > 1 else ""
                self._alt_titles.append(AltTitle(title, language or None))

    def _on_subtitle(self, link: Node) -> None:
        match = _SUBTITLE_PATH.match(path_of(link.attrs["href"]))
        assert match is not None  # guaranteed by wants()
        rating_box = next(
            (node for node in link.iter() if node.attrs.get("title", "").startswith("Oceny")),
            None,
        )
        spans = _leaf_spans(link, skip=rating_box)
        if not spans:
            return  # a bare link to a subtitle, not a listing row

        uploaded: date | None = None
        author = ""
        downloads = 0
        for index, text in enumerate(spans):
            if (found := _DATE.match(text)) and uploaded is None:
                day, month, year = map(int, found.groups())
                uploaded = date(year, month, day)
                # The author sits right before the date; index 0 is the label.
                author = spans[index - 1] if index > 1 else ""
            elif found := _DOWNLOADS.match(text):
                downloads = int(found.group(1))
        if uploaded is None:
            return

        episode, to_episode = parse_episodes(spans[0])
        release = link.find("p")
        self._subtitles.append(
            SubtitleSummary(
                anime_slug=match.group(1),
                slug=match.group(2),
                episode=episode,
                to_episode=to_episode,
                author=author,
                date=uploaded,
                downloads=downloads,
                rating=parse_rating(rating_box.attrs["title"]) if rating_box else Rating(),
                release=(release.text() or None) if release else None,
            )
        )
