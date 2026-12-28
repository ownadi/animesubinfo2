"""The parser seam: one protocol, and the adapters that ship with the library."""

import logging
from abc import ABC, abstractmethod
from functools import cache
from importlib import import_module
from importlib.util import find_spec
from typing import ClassVar, Protocol, runtime_checkable

from ._video import VideoFile

logger = logging.getLogger("animesubinfo2")


@runtime_checkable
class FilenameParser(Protocol):
    """Turns a file name into a `VideoFile`.

    Implement this to plug in a parser of your own; the bundled adapters are
    `AnitomyNgParser`, `AnitopyParser` and `AniparseParser`.
    """

    def parse(self, filename: str) -> VideoFile: ...


class ParserAdapter(ABC):
    """Shared behaviour of the bundled adapters."""

    #: The name the adapter is selected by, e.g. ``filename_parser="anitopy"``.
    name: ClassVar[str]

    def parse(self, filename: str) -> VideoFile:
        if not filename.strip():
            return VideoFile(title="")
        try:
            return self.read(filename)
        except Exception:
            # Third-party parsers do crash on odd names (anitopy on
            # "episode.ass", for one). One unreadable name among an archive's
            # members must not take the whole selection down with it.
            logger.warning("%s could not parse %r", self.name, filename, exc_info=True)
            return VideoFile(title="", name=filename)

    @abstractmethod
    def read(self, filename: str) -> VideoFile:
        """Parse a non-empty file name; may raise whatever the backend raises."""


#: name -> (module that needs importing, adapter module, adapter class)
_BUNDLED = {
    "anitomy-ng": ("anitomy_ng", "._anitomy_ng", "AnitomyNgParser"),
    "anitopy": ("anitopy", "._anitopy", "AnitopyParser"),
    "aniparse": ("aniparse", "._aniparse", "AniparseParser"),
}

#: The order in which "auto" looks for an installed parser.
AUTO_ORDER = ("anitomy-ng", "anitopy", "aniparse")


def available_parsers() -> tuple[str, ...]:
    """Names of the bundled adapters whose parser is installed, best first."""
    return tuple(name for name in AUTO_ORDER if find_spec(_BUNDLED[name][0]) is not None)


@cache
def _bundled(name: str) -> FilenameParser:
    _, module, adapter = _BUNDLED[name]
    return getattr(import_module(module, __package__), adapter)()


@cache
def _auto() -> FilenameParser:
    for name in AUTO_ORDER:
        try:
            return _bundled(name)
        except ImportError:
            continue
    raise ImportError(
        "No file name parser is installed. Install one of: "
        + ", ".join(AUTO_ORDER)
        + " (for example `pip install anitomy-ng`)."
    )


def get_parser(parser: FilenameParser | str | None = None) -> FilenameParser:
    """Resolve a parser choice to a parser.

    Args:
        parser: None or "auto" for the first installed of `AUTO_ORDER`, the
            name of a bundled adapter, or any object with a matching
            ``parse(filename)`` method, which is returned as is.

    Raises:
        ValueError: The name is not one of the bundled adapters.
        ImportError: The named parser (or, for "auto", any parser) is not
            installed.
    """
    if parser is None or parser == "auto":
        return _auto()
    if isinstance(parser, str):
        if parser not in _BUNDLED:
            known = ", ".join(("auto", *_BUNDLED))
            raise ValueError(f"Unknown file name parser {parser!r}; expected one of: {known}")
        return _bundled(parser)
    return parser


def as_video(
    video: str | VideoFile, parser: FilenameParser | str | None = None
) -> VideoFile:
    return get_parser(parser).parse(video) if isinstance(video, str) else video
