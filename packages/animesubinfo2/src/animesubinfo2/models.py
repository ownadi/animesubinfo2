"""Data returned by the client.

AnimeSub.info 2.0 separates anime from subtitles: an anime owns its titles and
type, a subtitle belongs to one anime and one episode, and both are addressed
by slugs. A subtitle's id is therefore ``"<anime-slug>/<subtitle-slug>"``.
"""

from dataclasses import dataclass
from datetime import date as Date
from datetime import datetime
from enum import StrEnum
from pathlib import PurePosixPath


class AnimeType(StrEnum):
    TV = "tv"
    MOVIE = "movie"
    OVA = "ova"
    TV_SPECIAL = "tv_special"
    WEB = "web"
    MUSIC_VIDEO = "music_video"
    LIVE_ACTION = "live_action"
    OTHER = "other"
    UNKNOWN = "unknown"

    @classmethod
    def from_label(cls, label: str) -> "AnimeType":
        """Map the site's (Polish) type label; unknown labels are UNKNOWN."""
        return _TYPE_LABELS.get(label.strip().casefold(), cls.UNKNOWN)


_TYPE_LABELS: dict[str, AnimeType] = {
    "serial tv": AnimeType.TV,
    "film": AnimeType.MOVIE,
    "ova": AnimeType.OVA,
    "tv special": AnimeType.TV_SPECIAL,
    "web": AnimeType.WEB,
    "teledysk": AnimeType.MUSIC_VIDEO,
    "live-action": AnimeType.LIVE_ACTION,
    "inne": AnimeType.OTHER,
}


def subtitle_id(anime_slug: str, slug: str) -> str:
    return f"{anime_slug}/{slug}"


def _covers(first: int | None, last: int | None, episode: int) -> bool:
    if first is None:
        return False
    return first <= episode <= (last if last is not None else first)


@dataclass(frozen=True, slots=True)
class AnimeSummary:
    """One anime in search results."""

    slug: str
    title: str
    type: AnimeType = AnimeType.UNKNOWN
    #: The alternative title the query matched, when the site reports one.
    matched_title: str | None = None
    subtitle_count: int = 0
    episode_count: int | None = None

    @property
    def titles(self) -> tuple[str, ...]:
        return (self.title, self.matched_title) if self.matched_title else (self.title,)


@dataclass(frozen=True, slots=True)
class AltTitle:
    title: str
    #: Site label of the title's kind, e.g. "Romaji" or "Polski".
    language: str | None = None


@dataclass(frozen=True, slots=True)
class Anime:
    slug: str
    title: str
    type: AnimeType = AnimeType.UNKNOWN
    alt_titles: tuple[AltTitle, ...] = ()
    translated_episodes: int | None = None
    #: None while the total is unknown (shown as "??" on the site).
    episode_count: int | None = None

    @property
    def titles(self) -> tuple[str, ...]:
        return (self.title, *(alt.title for alt in self.alt_titles))


@dataclass(frozen=True, slots=True)
class Rating:
    """Vote counts."""

    good: int = 0
    average: int = 0
    bad: int = 0

    @property
    def total(self) -> int:
        return self.good + self.average + self.bad


@dataclass(frozen=True, slots=True)
class SubtitleSummary:
    """A subtitle as listed on an anime page (no description, no files)."""

    anime_slug: str
    slug: str
    #: None for specials and movies that are not numbered.
    episode: int | None
    to_episode: int | None
    author: str
    date: Date
    downloads: int = 0
    rating: Rating = Rating()
    #: Video release the subtitles are timed to, when the author declared it.
    release: str | None = None

    @property
    def id(self) -> str:
        return subtitle_id(self.anime_slug, self.slug)

    @property
    def is_special(self) -> bool:
        return self.episode is None

    def covers(self, episode: int) -> bool:
        return _covers(self.episode, self.to_episode, episode)


@dataclass(frozen=True, slots=True)
class SubtitleFile:
    """One downloadable file of a subtitle."""

    id: int
    filename: str
    #: Detected format, e.g. "Advanced SSA" or "MicroDVD".
    format: str | None = None
    #: Human-readable size as shown on the site, e.g. "57 KB".
    size: str | None = None
    #: Video release this particular file is timed to.
    release: str | None = None

    @property
    def extension(self) -> str:
        return PurePosixPath(self.filename).suffix.lower()


@dataclass(frozen=True, slots=True)
class Subtitle:
    """Full subtitle details, as shown on the subtitle's own page."""

    anime_slug: str
    slug: str
    anime_title: str
    anime_alt_titles: tuple[str, ...]
    anime_type: AnimeType
    episode: int | None
    to_episode: int | None
    author: str
    added_by: str | None
    added_at: datetime
    updated_at: datetime | None = None
    downloads: int = 0
    rating: Rating = Rating()
    files: tuple[SubtitleFile, ...] = ()
    description: str = ""
    comment_count: int = 0

    @property
    def id(self) -> str:
        return subtitle_id(self.anime_slug, self.slug)

    @property
    def anime_titles(self) -> tuple[str, ...]:
        return (self.anime_title, *self.anime_alt_titles)

    @property
    def date(self) -> Date:
        """Day of the last change (upload or update)."""
        return (self.updated_at or self.added_at).date()

    @property
    def is_special(self) -> bool:
        return self.episode is None

    def covers(self, episode: int) -> bool:
        return _covers(self.episode, self.to_episode, episode)


@dataclass(frozen=True, slots=True)
class SearchPage:
    results: tuple[AnimeSummary, ...]
    page: int = 1
    last_page: int = 1


@dataclass(frozen=True, slots=True)
class AnimePage:
    """One page of an anime's subtitle listing, plus the anime itself."""

    anime: Anime
    subtitles: tuple[SubtitleSummary, ...]
    #: Subtitles across all pages of this listing.
    total: int
    page: int = 1
    last_page: int = 1


@dataclass(frozen=True, slots=True, order=True)
class MatchScore:
    """How well a subtitle fits a video file.

    Instances order by field, most significant first, so a better title match
    always outranks any amount of lower-tier evidence.

    Attributes:
        title: Title similarity, 0-100.
        file: Signs the subtitle targets this exact release (0-3): the file's
            checksum, its name, or its source (BD, WEB, ...) is mentioned.
        group: 1 when the release group is mentioned.
        details: Softer agreements (0-6): year, season, type, video term,
            resolution, audio term.
    """

    title: int
    file: int = 0
    group: int = 0
    details: int = 0


@dataclass(frozen=True, slots=True)
class SubtitleMatch:
    """A compatible subtitle together with its score."""

    subtitle: Subtitle
    score: MatchScore

    @property
    def is_probably_synced(self) -> bool:
        """Whether checksum, file name or source ties it to the video."""
        return self.score.file > 0


@dataclass(frozen=True, slots=True)
class SubtitleContent:
    """A downloaded subtitle file."""

    filename: str
    content: bytes
