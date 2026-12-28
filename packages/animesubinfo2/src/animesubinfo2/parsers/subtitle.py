"""Parser for subtitle pages (``/anime/<slug>/napisy/<slug>``)."""

import re
from datetime import datetime

from ..errors import ParseError
from ..models import AnimeType, Rating, Subtitle, SubtitleFile
from ._base import Attrs, Node, StreamParser, first_int, path_of
from .anime import parse_episodes, parse_rating

_FILE_KEY = re.compile(r"^file-(\d+)$")
_DOWNLOAD_PATH = re.compile(r"/pobierz/(\d+)$")
_SEPARATOR = " · "


def _timestamp(value: Node) -> datetime | None:
    time = value.find("time")
    if time is None:
        return None
    try:
        return datetime.fromisoformat(time.attrs.get("datetime", ""))
    except ValueError:
        return None


class SubtitlePageParser(StreamParser):
    """Reads a subtitle's details; done once the comments section begins."""

    def __init__(self, anime_slug: str, slug: str) -> None:
        super().__init__()
        self._anime_slug = anime_slug
        self._slug = slug
        self._anime_title: str | None = None
        self._alt_titles: tuple[str, ...] = ()
        self._anime_type = AnimeType.UNKNOWN
        self._episodes: tuple[int | None, int | None] = (None, None)
        self._author = ""
        self._added_by: str | None = None
        self._added_at: datetime | None = None
        self._updated_at: datetime | None = None
        self._downloads = 0
        self._rating = Rating()
        self._files: list[SubtitleFile] = []
        self._description: list[str] = []
        self._comments = 0
        self._section = "header"
        self._expect_tagline = False

    def wants(self, tag: str, attrs: Attrs) -> bool:
        if tag in ("h1", "h2", "dl"):
            return True
        if tag == "li":
            return bool(_FILE_KEY.match(attrs.get("wire:key", "")))
        if tag == "p":
            return self._expect_tagline or self._section in ("description", "rating")
        return False

    def on_fragment(self, node: Node) -> None:
        if node.tag == "h1":
            self._on_title(node)
        elif node.tag == "h2":
            self._on_heading(node.text())
        elif node.tag == "dl":
            self._on_properties(node)
        elif node.tag == "li":
            self._on_file(node)
        elif self._expect_tagline:
            self._on_tagline(node.text())
        elif self._section == "description":
            self._description.append(node.raw_text())
        else:
            rating = parse_rating(node.text())
            if rating.total:
                self._rating = rating

    def result(self) -> Subtitle:
        page = f"subtitle page {self._anime_slug}/{self._slug}"
        if self._anime_title is None:
            raise ParseError(page, "no title heading found")
        if self._added_at is None:
            raise ParseError(page, "no upload date found")
        return Subtitle(
            anime_slug=self._anime_slug,
            slug=self._slug,
            anime_title=self._anime_title,
            anime_alt_titles=self._alt_titles,
            anime_type=self._anime_type,
            episode=self._episodes[0],
            to_episode=self._episodes[1],
            author=self._author,
            added_by=self._added_by,
            added_at=self._added_at,
            updated_at=self._updated_at,
            downloads=self._downloads,
            rating=self._rating,
            files=tuple(self._files),
            description=_clean_description(self._description),
            comment_count=self._comments,
        )

    def _on_title(self, heading: Node) -> None:
        if self._anime_title is not None:
            return
        link, label = heading.find("a"), heading.find("span")
        self._anime_title = (link or heading).text()
        if label is not None:
            self._episodes = parse_episodes(label.text())
        self._expect_tagline = True

    def _on_tagline(self, text: str) -> None:
        # "Alt title · Another alt title · Serial TV"
        self._expect_tagline = False
        parts = [part.strip() for part in text.split(_SEPARATOR) if part.strip()]
        if parts and (anime_type := AnimeType.from_label(parts[-1])) is not AnimeType.UNKNOWN:
            self._anime_type = anime_type
            parts.pop()
        self._alt_titles = tuple(parts)

    def _on_heading(self, text: str) -> None:
        self._expect_tagline = False
        label = text.casefold()
        if label.startswith("opis"):
            self._section = "description"
        elif label.startswith("oceń"):
            self._section = "rating"
        elif label.startswith("komentarze"):
            self._comments = first_int(text) or 0
            self.done = True  # nothing below the comments heading is needed
        else:
            self._section = "other"

    def _on_properties(self, properties: Node) -> None:
        for term, value in zip(properties.find_all("dt"), properties.find_all("dd")):
            label = term.text().casefold()
            if label == "autor":
                self._author = value.text()
            elif label == "dodano przez":
                self._added_by = value.text() or None
            elif label == "dodano":
                self._added_at = _timestamp(value)
            elif label == "zaktualizowano":
                self._updated_at = _timestamp(value)
            elif label == "pobrania":
                self._downloads = first_int(value.text()) or 0
            elif label == "oceny":
                self._rating = parse_rating(value.text())

    def _on_file(self, item: Node) -> None:
        key = _FILE_KEY.match(item.attrs["wire:key"])
        assert key is not None  # guaranteed by wants()
        # The download link's label is the one place the file name always is.
        filename = ""
        for link in item.find_all("a"):
            label = link.find("span")
            if label is not None and _DOWNLOAD_PATH.search(path_of(link.attrs.get("href", ""))):
                filename = label.text()
        heading = item.find("p")
        spans = [span.text() for span in heading.find_all("span")] if heading else []
        first = spans[0] if spans else ""
        file_format, _, size = (spans[1] if len(spans) > 1 else "").partition(_SEPARATOR)
        # Drop the "(.ass)" suffix: the extension is already in the file name.
        file_format = re.sub(r"\s*\(\.[^)]*\)\s*$", "", file_format).strip()
        self._files.append(
            SubtitleFile(
                id=int(key.group(1)),
                filename=filename or first,
                format=file_format or None,
                size=size.strip() or None,
                # When a release is declared it takes the place of the name.
                release=first if filename and first and first != filename else None,
            )
        )


def _clean_description(paragraphs: list[str]) -> str:
    text = "\n".join(paragraphs).replace("\r\n", "\n").replace("\r", "\n")
    return "\n".join(line.rstrip() for line in text.split("\n")).strip()
