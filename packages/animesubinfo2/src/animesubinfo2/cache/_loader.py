"""Read-through caching with request coalescing."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, TypeVar

from ..errors import AnimeSubInfoError
from ._codec import SCHEMA_VERSION, decoder, encode
from ._storage import CacheStorage

T = TypeVar("T")

logger = logging.getLogger("animesubinfo2")

#: Seconds before a feed that could not be read is tried again.
FEED_RETRY_AFTER = 60.0


@dataclass(frozen=True, slots=True)
class FeedState:
    """What the last look at the site's feed found."""

    #: Fingerprint of the newest entry; None when the feed could not be read.
    newest: str | None


def _consume_exception(future: "asyncio.Future[Any]") -> None:
    # Marks the exception as retrieved when every waiter has already left.
    if not future.cancelled():
        future.exception()


class SingleFlight:
    """Runs one loader per key at a time; concurrent callers share its result.

    The shared work is cancelled only when its last waiter gives up, so one
    caller being cancelled never fails the others.
    """

    def __init__(self) -> None:
        self._flights: dict[str, tuple[asyncio.Future[Any], int]] = {}

    async def run(self, key: str, load: Callable[[], Awaitable[T]]) -> T:
        flight = self._flights.get(key)
        if flight is None:
            future: asyncio.Future[T] = asyncio.ensure_future(load())
            future.add_done_callback(_consume_exception)
            future.add_done_callback(lambda done: self._discard(key, done))
            waiters = 0
        else:
            future, waiters = flight
        self._flights[key] = (future, waiters + 1)
        try:
            return await asyncio.shield(future)
        finally:
            current = self._flights.get(key)
            if current is not None and current[0] is future:
                if current[1] > 1:
                    self._flights[key] = (future, current[1] - 1)
                else:
                    # Last waiter: forget the flight right away so a caller
                    # arriving now starts fresh instead of joining work that
                    # is being cancelled.
                    del self._flights[key]
                    if not future.done():
                        future.cancel()

    def _discard(self, key: str, future: "asyncio.Future[Any]") -> None:
        current = self._flights.get(key)
        if current is not None and current[0] is future:
            del self._flights[key]

    async def aclose(self) -> None:
        futures = [future for future, _ in self._flights.values()]
        self._flights.clear()
        for future in futures:
            future.cancel()
        await asyncio.gather(*futures, return_exceptions=True)


class CachedLoader:
    """Loads models through an optional cache storage.

    Storage trouble never fails a lookup: an unreadable or undecodable entry
    counts as a miss and a failed write is only logged.

    Args:
        storage: Where models are kept; None keeps nothing.
        read_feed: Returns a fingerprint of the site's newest change. With it
            and `check_interval`, `load_current` keeps models only until that
            fingerprint changes.
        check_interval: Seconds between two reads of the feed; None turns the
            check off.
        unverified_ttl: Upper bound, in seconds, for models `load_current`
            stores while no fingerprint is known.
    """

    def __init__(
        self,
        storage: CacheStorage | None,
        *,
        read_feed: Callable[[], Awaitable[str]] | None = None,
        check_interval: float | None = None,
        unverified_ttl: float = 900.0,
    ) -> None:
        self._storage = storage
        self._flights = SingleFlight()
        self._read_feed = read_feed
        self._check_interval = check_interval
        self._unverified_ttl = unverified_ttl

    async def load_current(
        self,
        key: str,
        *,
        ttl: float,
        fetch: Callable[[], Awaitable[T]],
        decode: Callable[[bytes], T],
    ) -> T:
        """Like `load`, for models that are only good until the site changes.

        The feed's fingerprint is part of the cache key, so a changed feed
        leaves every earlier copy unreachable; they expire on their own.
        The fingerprint is read before the model is fetched, never alongside
        it, so a stored model is at least as new as the key it is stored under.
        """
        newest = await self._newest_change()
        if newest is None:
            ttl = min(ttl, self._unverified_ttl)
        return await self.load(f"{newest or '-'}:{key}", ttl=ttl, fetch=fetch, decode=decode)

    async def _newest_change(self) -> str | None:
        """Fingerprint of the site's latest change; None when it is unknown."""
        read_feed, interval = self._read_feed, self._check_interval
        # Without a storage there is nothing to keep fresh, so no feed request.
        if self._storage is None or read_feed is None or interval is None:
            return None

        async def fetch() -> FeedState:
            try:
                return FeedState(await read_feed())
            except AnimeSubInfoError:
                # The feed only saves requests; without it lookups still work.
                logger.warning(
                    "Could not read the site's feed; searches and listings "
                    "are cached only briefly until it is back",
                    exc_info=True,
                )
                return FeedState(None)

        state = await self.load(
            "feed",
            ttl=lambda found: FEED_RETRY_AFTER if found.newest is None else interval,
            fetch=fetch,
            decode=decoder(FeedState),
        )
        return state.newest

    async def load(
        self,
        key: str,
        *,
        ttl: float | Callable[[T], float],
        fetch: Callable[[], Awaitable[T]],
        decode: Callable[[bytes], T],
        is_fresh: Callable[[T], bool] | None = None,
    ) -> T:
        """Return the cached model for `key`, fetching and storing it on a miss.

        `ttl` is a number of seconds, or a function of the fetched model for
        lifetimes that depend on what was fetched. `is_fresh` may reject a
        cached model that is known to be outdated.
        """
        key = f"v{SCHEMA_VERSION}:{key}"
        cached = await self._read(key, decode)
        if cached is not None and (is_fresh is None or is_fresh(cached)):
            return cached

        async def fetch_and_store() -> T:
            model = await fetch()
            await self._write(key, model, ttl(model) if callable(ttl) else ttl)
            return model

        return await self._flights.run(key, fetch_and_store)

    async def aclose(self) -> None:
        await self._flights.aclose()

    async def _read(self, key: str, decode: Callable[[bytes], T]) -> T | None:
        if self._storage is None:
            return None
        try:
            raw = await self._storage.get(key)
            return decode(raw) if raw is not None else None
        except Exception:
            logger.warning("Ignoring unusable cache entry %r", key, exc_info=True)
            return None

    async def _write(self, key: str, model: Any, ttl: float) -> None:
        if self._storage is None or ttl <= 0:
            return
        try:
            await self._storage.set(key, encode(model), ttl)
        except Exception:
            logger.warning("Could not store cache entry %r", key, exc_info=True)
