"""Deciding how well subtitles fit a video file.

Everything here is pure: no network, no client state. The client uses these
functions to pick an anime among search results, rank an anime's subtitles and
choose a file within a subtitle.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from pathlib import PurePosixPath

from .filename import FilenameParser, VideoFile, get_parser
from .models import AnimeType, MatchScore, Subtitle, SubtitleFile

# --------------------------------------------------------------------------- #
# Text normalisation
# --------------------------------------------------------------------------- #

# Roman numerals 1-39; larger ones would mostly catch ordinary words ("mix").
_ROMAN = re.compile(r"\b(?=[ivx])(x{0,3})(ix|iv|v?i{0,3})\b", re.IGNORECASE)
_NO_DECOMPOSITION = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "ß": "ss"})


def _roman_to_arabic(match: re.Match[str]) -> str:
    tens, units = match.group(1).lower(), match.group(2).lower()
    if units == "ix":
        value = 9
    elif units == "iv":
        value = 4
    else:
        value = 5 * units.count("v") + units.count("i")
    return str(10 * len(tens) + value)


def _strip_leading_zeros(token: str) -> str:
    digits = len(token) - len(token.lstrip("0123456789"))
    if digits == 0:
        return token
    return (token[:digits].lstrip("0") or "0") + token[digits:]


def _fold(text: str) -> str:
    """Lowercase ASCII with Roman numerals turned into Arabic ones."""
    text = unicodedata.normalize("NFKD", text.translate(_NO_DECOMPOSITION))
    text = "".join(char for char in text if not unicodedata.combining(char))
    return _ROMAN.sub(_roman_to_arabic, text).lower()


def normalize(text: str) -> str:
    """Reduce text to a comparison key.

    Diacritics are dropped, Roman numerals become Arabic, case and leading
    zeros of numbers are ignored and everything but ``a-z0-9`` is removed, so
    ``"Bakuman. II"`` and ``"bakuman 02"`` compare equal.
    """
    text = re.sub(r"\S+", lambda m: _strip_leading_zeros(m.group()), _fold(text))
    return re.sub(r"[^a-z0-9]", "", text)


def _tokens(text: str) -> frozenset[str]:
    return frozenset(
        _strip_leading_zeros(token) for token in re.findall(r"[a-z0-9]+", _fold(text))
    )


class _Haystack:
    """Free text (descriptions, file names) searched for release keywords."""

    # Needles this short ("BD", "CR", "AAC") appear inside unrelated words far
    # too often, so they must start a word instead of matching anywhere.
    _SHORT = 3

    def __init__(self, texts: Iterable[str | None]) -> None:
        joined = "\n".join(text for text in texts if text)
        self._squashed = normalize(joined)
        self.tokens = _tokens(joined)

    def has(self, needle: str) -> bool:
        key = normalize(needle)
        if not key:
            return False
        if len(key) <= self._SHORT:
            return any(token.startswith(key) for token in self.tokens)
        return key in self._squashed

    def has_any(self, needles: Iterable[str]) -> bool:
        return any(self.has(needle) for needle in needles)


# --------------------------------------------------------------------------- #
# Titles
# --------------------------------------------------------------------------- #


@dataclass(frozen=True, slots=True)
class TitleMatch:
    #: Best similarity between a file-title variant and a candidate title, 0-1.
    ratio: float
    #: True when a variant equals a candidate title after normalisation.
    exact: bool = False


def _ordinal(number: int) -> str:
    if 10 <= number % 100 <= 20:
        return f"{number}th"
    suffix = {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")
    return f"{number}{suffix}"


def title_variants(video: VideoFile) -> tuple[str, ...]:
    """Normalised spellings under which the video's anime may be catalogued.

    A file that names a season or a year is looked up under season- or
    year-qualified titles only, so the first season cannot shadow a sequel.
    Season 1 is the exception: it is usually catalogued under the bare title.
    """
    title = video.title
    spellings: list[str] = []
    if video.season is not None:
        season = video.season
        spellings += [
            f"{title} {season}",
            f"{title} Season {season}",
            f"{title} {season} Season",
            f"{title} {_ordinal(season)} Season",
            f"{title} S{season}",
        ]
        if season == 1:
            spellings.append(title)
    if video.year is not None:
        spellings.append(f"{title} {video.year}")
    if not spellings:
        spellings.append(title)
    return tuple(dict.fromkeys(key for key in map(normalize, spellings) if key))


def match_title(variants: Sequence[str], titles: Iterable[str | None]) -> TitleMatch:
    """Compare normalised file-title variants against an anime's titles."""
    best = 0.0
    for title in titles:
        key = normalize(title) if title else ""
        if not key:
            continue
        for variant in variants:
            if variant == key:
                return TitleMatch(1.0, exact=True)
            best = max(best, SequenceMatcher(None, variant, key).ratio())
    return TitleMatch(best)


# --------------------------------------------------------------------------- #
# Subtitles
# --------------------------------------------------------------------------- #

_TYPE_KEYWORDS: dict[str, AnimeType] = {
    "movie": AnimeType.MOVIE,
    "gekijouban": AnimeType.MOVIE,
    "ova": AnimeType.OVA,
    "oav": AnimeType.OVA,
    "oad": AnimeType.OVA,
    "ona": AnimeType.WEB,
    "tv": AnimeType.TV,
    "special": AnimeType.TV_SPECIAL,
    "specials": AnimeType.TV_SPECIAL,
    "sp": AnimeType.TV_SPECIAL,
}


def episode_fits(
    video: VideoFile,
    episode: int | None,
    to_episode: int | None,
    anime_type: AnimeType,
) -> bool:
    """Whether a subtitle's episode span can belong to the video.

    A file without an episode number is a movie or a special: it fits
    unnumbered subtitles, and the single "episode 1" of a film.
    """
    if video.episode is None:
        if episode is None:
            return True
        return anime_type is AnimeType.MOVIE and episode == 1 and to_episode in (None, 1)
    if episode is None:
        return False
    return episode <= video.episode <= (to_episode if to_episode is not None else episode)


def _names_a_release(video: VideoFile) -> bool:
    """Whether the file name identifies a release, not just title and episode.

    "Show - 03" is what any subtitle for that episode is called, so finding
    it proves nothing; "[Group] Show - 03 [1080p][ABCD1234]" does.
    """
    return bool(
        video.release_groups
        or video.checksums
        or video.sources
        or video.resolutions
        or video.video_terms
    )


def _mentions_season(text: str, season: int, *, is_title: bool = False) -> bool:
    folded = _fold(text)
    number = f"0*{season}"
    pattern = (
        rf"(?<![a-z0-9])(?:(?:season|sezon|seria)\s*{number}|s{number}"
        rf"|{number}(?:st|nd|rd|th)?\s*(?:season|sezon))(?![a-z0-9])"
    )
    if re.search(pattern, folded):
        return True
    # Sequels are often just numbered: "Bakuman. 2".
    return is_title and re.search(rf"\s{number}\W*$", folded) is not None


def _type_matches(video: VideoFile, subtitle: Subtitle, words: frozenset[str]) -> bool:
    for keyword in map(normalize, video.types):
        expected = _TYPE_KEYWORDS.get(keyword)
        if expected is not None and expected is subtitle.anime_type:
            return True
        if keyword and keyword in words:
            return True
    return False


def score_subtitle(
    video: VideoFile,
    subtitle: Subtitle,
    *,
    title_threshold: float = 0.6,
    title_score: int | None = None,
) -> MatchScore | None:
    """Score a subtitle against a video file; None means incompatible.

    The episode and a sufficiently similar title are hard requirements. Beyond
    those, the subtitle's description, file names and declared releases are
    searched for what the video's name says about its release.

    Pass `title_score` (0-100) when the anime has already been established as
    the video's, to skip the title comparison.
    """
    if not episode_fits(video, subtitle.episode, subtitle.to_episode, subtitle.anime_type):
        return None

    if title_score is None:
        title = match_title(title_variants(video), subtitle.anime_titles)
        if title.ratio < title_threshold:
            return None
        title_score = int(title.ratio * 100)

    evidence = _Haystack(
        [
            subtitle.description,
            *(file.filename for file in subtitle.files),
            *(file.release for file in subtitle.files),
        ]
    )
    title_words = frozenset().union(*map(_tokens, subtitle.anime_titles))

    file = (
        evidence.has_any(video.checksums)
        + (_names_a_release(video) and evidence.has(video.name or ""))
        + evidence.has_any(video.sources)
    )
    group = int(evidence.has_any(video.release_groups))

    year = str(video.year)
    year_matches = video.year is not None and (
        year in title_words or year in evidence.tokens or subtitle.added_at.year == video.year
    )
    season_matches = video.season is not None and (
        _mentions_season(subtitle.description, video.season)
        or any(
            _mentions_season(name, video.season, is_title=True)
            for name in subtitle.anime_titles
        )
    )
    details = (
        year_matches
        + season_matches
        + _type_matches(video, subtitle, title_words | evidence.tokens)
        + evidence.has_any(video.video_terms)
        + evidence.has_any(video.resolutions)
        + evidence.has_any(video.audio_terms)
    )

    return MatchScore(title=title_score, file=file, group=group, details=details)


# --------------------------------------------------------------------------- #
# Files within a subtitle
# --------------------------------------------------------------------------- #

_SUBTITLE_EXTENSIONS = frozenset({".ass", ".ssa", ".srt", ".sub", ".vtt"})


@dataclass(frozen=True, slots=True, order=True)
class FileScore:
    """How well one file of a subtitle fits a video; orders by field."""

    #: The file name carries the same episode number (or neither has one).
    episode: int
    #: The extension is a well-known subtitle format (not a readme or font).
    subtitle_format: int
    #: Checksum and source agreements (0-2).
    release: int
    #: Release group agreement.
    group: int
    #: Resolution and video term agreements (0-2).
    details: int
    #: Advanced SSA keeps styling, so it wins ties.
    ass: int


def score_file(
    video: VideoFile,
    filename: str,
    release: str | None = None,
    *,
    parser: FilenameParser | str | None = None,
) -> FileScore:
    """Score a file name (optionally with its declared release) for a video.

    The file name is read with ``parser``; use the one the video was parsed
    with, so both sides spell their details the same way.
    """
    basename = PurePosixPath(filename.replace("\\", "/")).name
    candidate = get_parser(parser).parse(basename)
    declared = _Haystack([release])

    def agree(wanted: Sequence[str], found: Sequence[str]) -> bool:
        if not wanted:
            return False
        keys = {normalize(value) for value in found}
        return any(normalize(value) in keys for value in wanted) or declared.has_any(wanted)

    extension = PurePosixPath(basename).suffix.lower()
    return FileScore(
        episode=int(candidate.episode == video.episode),
        subtitle_format=int(extension in _SUBTITLE_EXTENSIONS),
        release=agree(video.checksums, candidate.checksums)
        + agree(video.sources, candidate.sources),
        group=int(agree(video.release_groups, candidate.release_groups)),
        details=agree(video.resolutions, candidate.resolutions)
        + agree(video.video_terms, candidate.video_terms),
        ass=int(extension == ".ass"),
    )


def best_file_index(
    video: VideoFile,
    candidates: Sequence[tuple[str, str | None]],
    *,
    parser: FilenameParser | str | None = None,
) -> int:
    """Index of the best ``(filename, release)`` candidate; earliest wins ties."""
    if not candidates:
        raise ValueError("no files to choose from")
    if len(candidates) == 1:
        return 0
    reader = get_parser(parser)
    scores = [score_file(video, name, release, parser=reader) for name, release in candidates]
    return scores.index(max(scores))


def select_file(
    video: VideoFile,
    files: Sequence[SubtitleFile],
    *,
    parser: FilenameParser | str | None = None,
) -> SubtitleFile:
    """Pick the file of a subtitle that fits the video best."""
    candidates = [(file.filename, file.release) for file in files]
    return files[best_file_index(video, candidates, parser=parser)]
