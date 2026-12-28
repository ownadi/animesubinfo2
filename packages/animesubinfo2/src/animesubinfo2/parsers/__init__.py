"""Streaming parsers for AnimeSub.info pages."""

from .anime import AnimePageParser
from .feed import FeedParser
from .search import SearchParser
from .subtitle import SubtitlePageParser

__all__ = ["AnimePageParser", "FeedParser", "SearchParser", "SubtitlePageParser"]
