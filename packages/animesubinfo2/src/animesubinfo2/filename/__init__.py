"""Reading video file names.

The library works from `VideoFile`; a `FilenameParser` produces one from a
file name. Adapters for three parsers are bundled, and anything with a
matching ``parse`` method can stand in for them.
"""

from ._aniparse import AniparseParser
from ._anitomy_ng import AnitomyNgParser
from ._anitopy import AnitopyParser
from ._parser import (
    AUTO_ORDER,
    FilenameParser,
    ParserAdapter,
    as_video,
    available_parsers,
    get_parser,
)
from ._video import VideoFile

__all__ = [
    "AUTO_ORDER",
    "AniparseParser",
    "AnitomyNgParser",
    "AnitopyParser",
    "FilenameParser",
    "ParserAdapter",
    "VideoFile",
    "as_video",
    "available_parsers",
    "get_parser",
]
