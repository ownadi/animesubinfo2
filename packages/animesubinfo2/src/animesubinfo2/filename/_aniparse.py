"""Adapter for aniparse, a maintained pure-Python parser descended from anitopy."""

from collections.abc import Mapping
from typing import Any

from ._parser import ParserAdapter
from ._video import VideoFile, strip_extension


def _strings(parsed: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = parsed.get(key)
    if not value:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if item)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return (str(value),)


def _number(sequences: Any) -> int | None:
    """First number of aniparse's sequence lists; a range counts from its start."""
    for sequence in sequences or ():
        number = sequence.get("start", sequence).get("number")
        if number is not None:
            return int(number)  # "3.5" style half episodes round down
    return None


def _resolution(entry: Mapping[str, Any]) -> str | None:
    """aniparse splits "1920x1080" and "1080p" into numbers; put them back."""
    width, height = entry.get("video_width"), entry.get("video_height")
    if width and height:
        return f"{width}x{height}"
    if height:
        return f"{height}{entry.get('scan_method') or 'p'}"
    return None


class AniparseParser(ParserAdapter):
    """Parses with `aniparse <https://pypi.org/project/aniparse/>`_.

    Pure Python. Only the first series of a name is used.
    """

    name = "aniparse"

    def __init__(self) -> None:
        try:
            import aniparse
        except ImportError as error:
            raise ImportError(
                "AniparseParser needs the aniparse package: `pip install animesubinfo2[aniparse]`"
            ) from error
        # One instance keeps aniparse's keyword tables loaded between calls.
        self._parse: Any = aniparse.Aniparse().parse

    def read(self, filename: str) -> VideoFile:
        parsed: Mapping[str, Any] = self._parse(filename) or {}
        series: Mapping[str, Any] = next(iter(parsed.get("series") or ()), {})
        resolutions = (_resolution(entry) for entry in parsed.get("video_resolution") or ())
        return VideoFile(
            title=str(series.get("title") or "").strip(),
            episode=_number(series.get("episode")),
            season=_number(series.get("season")),
            year=_number(series.get("year")),
            types=_strings(series, "type"),
            name=strip_extension(filename, str(parsed.get("file_extension") or "")),
            release_groups=_strings(parsed, "release_group"),
            checksums=_strings(parsed, "file_checksum"),
            sources=_strings(parsed, "source"),
            resolutions=tuple(value for value in resolutions if value),
            video_terms=_strings(parsed, "video_term"),
            audio_terms=_strings(parsed, "audio_term"),
        )
