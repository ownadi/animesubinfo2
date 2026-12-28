"""Cache storage for parsed pages.

The client talks to storage through the small `CacheStorage` protocol, so any
backend (Redis, a file tree, Kodi's own storage, ...) can be plugged in by
implementing three coroutines. Two implementations ship with the library:

* `MemoryCache`: in-process, the client's default.
* `SqliteCache`: persistent; needs the ``cache`` extra
  (``pip install animesubinfo2[cache]``).

The private modules are the client's side of caching: `_codec` turns models
into the stored bytes and back, `_loader` reads through a storage and decides
how long an entry stays good.
"""

from typing import TYPE_CHECKING, Any

from ._memory import MemoryCache
from ._storage import CacheStorage

if TYPE_CHECKING:
    from .sqlite import SqliteCache

__all__ = ["CacheStorage", "MemoryCache", "SqliteCache"]


def __getattr__(name: str) -> Any:
    # Imported on demand so the optional dependency stays optional.
    if name == "SqliteCache":
        from .sqlite import SqliteCache

        return SqliteCache
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
