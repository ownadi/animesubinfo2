"""Adapter for anitopy, the long-standing pure-Python port of Anitomy."""

from collections.abc import Mapping
from typing import Any

from ._parser import ParserAdapter
from ._video import VideoFile, first_int, strip_extension

# Streaming sources anitopy does not know about. Upper case, because that is
# how anitopy looks keywords up; the name's own spelling is what it returns.
_EXTRA_SOURCES = ("WEBDL", "WEB-DL", "AMZN", "CR", "CRUNCHYROLL", "NETFLIX", "NF")


def _values(parsed: Mapping[str, Any], key: str) -> tuple[str, ...]:
    """anitopy gives a string for one value and a list for several."""
    value = parsed.get(key)
    if not value:
        return ()
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value if item)  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
    return (str(value),)


class AnitopyParser(ParserAdapter):
    """Parses with `anitopy <https://pypi.org/project/anitopy/>`_.

    Pure Python, so it runs where a native extension cannot (Kodi add-ons).
    """

    name = "anitopy"

    def __init__(self) -> None:
        try:
            import anitopy  # type: ignore[import-untyped]
            import anitopy.keyword as keyword  # type: ignore[import-untyped]
        except ImportError as error:
            raise ImportError(
                "AnitopyParser needs the anitopy package: `pip install animesubinfo2[anitopy]`"
            ) from error
        self._parse: Any = anitopy.parse  # pyright: ignore[reportUnknownMemberType]
        self._teach_sources(keyword)

    @staticmethod
    def _teach_sources(keyword: Any) -> None:
        """Add the streaming sources to anitopy's keyword table.

        The table is process-wide and anitopy offers no other hook; entries
        are only added, and adding one twice is harmless.
        """
        manager = keyword.keyword_manager
        manager.add(
            keyword.ElementCategory.SOURCE, keyword.KeywordOption(), list(_EXTRA_SOURCES)
        )
        # "WEB" alone is too generic to be recognised outside of brackets.
        manager.add(
            keyword.ElementCategory.SOURCE,
            keyword.KeywordOption(identifiable=False),
            ["WEB"],
        )

    def read(self, filename: str) -> VideoFile:
        return self.from_dict(self._parse(filename) or {})

    @staticmethod
    def from_dict(parsed: Mapping[str, Any]) -> VideoFile:
        """Build from a dictionary produced by ``anitopy.parse``.

        Does not need anitopy itself, so it also serves code that already
        holds such dictionaries.
        """
        return VideoFile(
            title=str(parsed.get("anime_title") or "").strip(),
            episode=first_int(_values(parsed, "episode_number")),
            season=first_int(_values(parsed, "anime_season")),
            year=first_int(_values(parsed, "anime_year")),
            types=_values(parsed, "anime_type"),
            name=strip_extension(
                str(parsed.get("file_name") or ""), str(parsed.get("file_extension") or "")
            ),
            release_groups=_values(parsed, "release_group"),
            checksums=_values(parsed, "file_checksum"),
            sources=_values(parsed, "source"),
            resolutions=_values(parsed, "video_resolution"),
            video_terms=_values(parsed, "video_term"),
            audio_terms=_values(parsed, "audio_term"),
        )
