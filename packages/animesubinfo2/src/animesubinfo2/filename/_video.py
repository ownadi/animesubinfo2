"""What a video file name says about its content."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ._parser import FilenameParser


@dataclass(frozen=True, slots=True)
class VideoFile:
    """What a video file name says about its content.

    This is the only shape the rest of the library knows: whichever parser
    read the file name, matching works from these fields.
    """

    title: str
    #: None for movies and other unnumbered releases.
    episode: int | None = None
    season: int | None = None
    year: int | None = None
    #: Type keywords found in the name, e.g. ("Movie",) or ("OVA",).
    types: tuple[str, ...] = ()
    #: File name without its extension.
    name: str | None = None
    release_groups: tuple[str, ...] = ()
    checksums: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    resolutions: tuple[str, ...] = ()
    video_terms: tuple[str, ...] = ()
    audio_terms: tuple[str, ...] = ()

    @classmethod
    def parse(
        cls, filename: str, parser: "FilenameParser | str | None" = None
    ) -> "VideoFile":
        """Parse a file name such as ``[Group] Title - 01 [1080p].mkv``.

        Args:
            filename: The file name; a directory part is not expected.
            parser: A parser name ("anitomy-ng", "anitopy", "aniparse"), your
                own `FilenameParser`, or None for the best installed one.
        """
        from ._parser import get_parser

        return get_parser(parser).parse(filename)


def first_int(values: Iterable[object]) -> int | None:
    """First whole number among parser values such as ("01v2", "02")."""
    for value in values:
        match = re.search(r"\d+", str(value))
        if match:
            return int(match.group())
    return None


def strip_extension(filename: str, extension: str | None) -> str | None:
    """The file name without the extension its parser recognised."""
    if extension and filename.lower().endswith(f".{extension.lower()}"):
        filename = filename[: -len(extension) - 1]
    return filename or None
