import asyncio
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

import pytest

from animesubinfo2 import CacheStorage, MemoryCache, NotFoundError
from animesubinfo2._aio import gather_all
from animesubinfo2.cache import SqliteCache
from animesubinfo2.cache._loader import CachedLoader, SingleFlight


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture(params=["memory", "sqlite"])
async def storage(request: pytest.FixtureRequest, tmp_path: Path, clock: Clock):
    if request.param == "memory":
        yield MemoryCache(clock=clock)
    else:
        async with SqliteCache(tmp_path / "nested" / "cache.db", clock=clock) as cache:
            yield cache


class TestStorages:
    """Behaviour every `CacheStorage` must have."""

    async def test_implements_the_protocol(self, storage: CacheStorage):
        assert isinstance(storage, CacheStorage)

    async def test_missing_key(self, storage: CacheStorage):
        assert await storage.get("missing") is None

    async def test_round_trip(self, storage: CacheStorage):
        await storage.set("key", b"\x00value\xff", 60)

        assert await storage.get("key") == b"\x00value\xff"

    async def test_overwrite(self, storage: CacheStorage):
        await storage.set("key", b"old", 60)
        await storage.set("key", b"new", 60)

        assert await storage.get("key") == b"new"

    async def test_expiry(self, storage: CacheStorage, clock: Clock):
        await storage.set("key", b"value", 60)

        clock.now += 59
        assert await storage.get("key") == b"value"
        clock.now += 1
        assert await storage.get("key") is None

    async def test_delete(self, storage: CacheStorage):
        await storage.set("key", b"value", 60)
        await storage.delete("key")
        await storage.delete("never-existed")

        assert await storage.get("key") is None


def test_memory_cache_evicts_least_recently_used():
    async def scenario() -> None:
        cache = MemoryCache(max_entries=2)
        await cache.set("a", b"1", 60)
        await cache.set("b", b"2", 60)
        await cache.get("a")  # "b" is now the least recently used
        await cache.set("c", b"3", 60)

        assert await cache.get("b") is None
        assert await cache.get("a") == b"1"
        assert await cache.get("c") == b"3"
        assert len(cache) == 2

    asyncio.run(scenario())


async def test_sqlite_cache_persists_between_instances(tmp_path: Path, clock: Clock):
    path = tmp_path / "cache.db"
    async with SqliteCache(path, clock=clock) as first:
        await first.set("kept", b"value", 60)
        await first.set("short", b"value", 1)

    clock.now += 30
    async with SqliteCache(path, clock=clock) as second:
        assert await second.get("kept") == b"value"
        assert await second.get("short") is None


async def test_sqlite_cache_deletes_expired_rows_while_running(tmp_path: Path, clock: Clock):
    """Not only when the file is opened: a long-running process must not grow it forever."""
    path = tmp_path / "cache.db"

    def rows() -> list[str]:
        with sqlite3.connect(path) as connection:
            return [key for (key,) in connection.execute("SELECT key FROM entries ORDER BY key")]

    async with SqliteCache(path, purge_interval=3600, clock=clock) as cache:
        await cache.set("short", b"value", 60)
        await cache.set("long", b"value", 86400)

        clock.now += 1800
        await cache.set("later", b"value", 86400)
        # Expired but still on disk: the last purge was under an hour ago.
        assert await cache.get("short") is None
        assert rows() == ["later", "long", "short"]

        clock.now += 1800
        await cache.set("latest", b"value", 86400)
        assert rows() == ["later", "latest", "long"]


async def test_sqlite_cache_opens_lazily_and_reopens_after_close(tmp_path: Path):
    path = tmp_path / "cache.db"
    cache = SqliteCache(path)
    assert not path.exists()

    await cache.set("key", b"value", 60)
    await cache.close()
    assert await cache.get("key") == b"value"
    await cache.clear()
    assert await cache.get("key") is None
    await cache.close()


class TestSingleFlight:
    async def test_concurrent_callers_share_one_load(self):
        flights = SingleFlight()
        calls = 0
        release = asyncio.Event()

        async def load() -> int:
            nonlocal calls
            calls += 1
            await release.wait()
            return 42

        tasks = [asyncio.ensure_future(flights.run("key", load)) for _ in range(5)]
        await asyncio.sleep(0)
        release.set()

        assert await asyncio.gather(*tasks) == [42] * 5
        assert calls == 1

    async def test_keys_are_independent_and_reusable(self):
        flights = SingleFlight()
        calls: list[str] = []

        async def load(key: str) -> str:
            calls.append(key)
            return key

        assert await flights.run("a", lambda: load("a")) == "a"
        assert await flights.run("b", lambda: load("b")) == "b"
        assert await flights.run("a", lambda: load("a")) == "a"
        assert calls == ["a", "b", "a"]

    async def test_error_reaches_every_waiter(self):
        flights = SingleFlight()
        release = asyncio.Event()

        async def load() -> int:
            await release.wait()
            raise RuntimeError("boom")

        tasks = [asyncio.ensure_future(flights.run("key", load)) for _ in range(3)]
        await asyncio.sleep(0)
        release.set()
        results = await asyncio.gather(*tasks, return_exceptions=True)

        assert [type(result) for result in results] == [RuntimeError] * 3

    async def test_one_cancelled_waiter_does_not_fail_the_others(self):
        flights = SingleFlight()
        release = asyncio.Event()

        async def load() -> int:
            await release.wait()
            return 7

        first = asyncio.ensure_future(flights.run("key", load))
        second = asyncio.ensure_future(flights.run("key", load))
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.sleep(0)
        release.set()

        assert await second == 7
        assert first.cancelled()

    async def test_load_is_cancelled_with_its_last_waiter(self):
        flights = SingleFlight()
        cancelled = asyncio.Event()

        async def load() -> int:
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
            return 0

        waiter = asyncio.ensure_future(flights.run("key", load))
        await asyncio.sleep(0)
        waiter.cancel()
        await asyncio.wait_for(cancelled.wait(), 1)

        # A new caller starts fresh instead of joining the cancelled load.
        async def quick() -> int:
            return 1

        assert await flights.run("key", quick) == 1


@dataclass
class Model:
    value: int


def decode_model(raw: bytes) -> Model:
    return Model(**json.loads(raw))


class TestCachedLoader:
    async def test_fetches_once_then_serves_from_storage(self):
        loader = CachedLoader(MemoryCache())
        calls = 0

        async def fetch() -> Model:
            nonlocal calls
            calls += 1
            return Model(calls)

        first = await loader.load("key", ttl=60.0, fetch=fetch, decode=decode_model)
        second = await loader.load("key", ttl=60.0, fetch=fetch, decode=decode_model)

        assert first == second == Model(1)
        assert calls == 1

    async def test_lifetime_can_depend_on_what_was_fetched(self):
        clock = Clock()
        loader = CachedLoader(MemoryCache(clock=clock))
        values = iter([0, 5, 6])

        async def fetch() -> Model:
            return Model(next(values))

        async def load() -> Model:
            return await loader.load(
                "key", ttl=lambda model: 60.0 if model.value else 1.0, fetch=fetch, decode=decode_model
            )

        assert await load() == Model(0)
        clock.now += 2
        assert await load() == Model(5)
        clock.now += 59
        assert await load() == Model(5)
        clock.now += 2
        assert await load() == Model(6)

    async def test_stale_entry_is_refetched(self):
        loader = CachedLoader(MemoryCache())
        versions = iter([1, 2])

        async def fetch() -> Model:
            return Model(next(versions))

        def recent(model: Model) -> bool:
            return model.value >= 2

        await loader.load("key", ttl=60.0, fetch=fetch, decode=decode_model)
        refreshed = await loader.load(
            "key", ttl=60.0, fetch=fetch, decode=decode_model, is_fresh=recent
        )
        kept = await loader.load("key", ttl=60.0, fetch=fetch, decode=decode_model, is_fresh=recent)

        assert refreshed == kept == Model(2)

    async def test_without_storage_only_concurrent_loads_are_shared(self):
        loader = CachedLoader(None)
        calls = 0

        async def fetch() -> Model:
            nonlocal calls
            calls += 1
            await asyncio.sleep(0)
            return Model(calls)

        together = await gather_all(
            loader.load("key", ttl=60.0, fetch=fetch, decode=decode_model) for _ in range(3)
        )
        later = await loader.load("key", ttl=60.0, fetch=fetch, decode=decode_model)

        assert together == [Model(1)] * 3
        assert later == Model(2)

    async def test_broken_storage_never_fails_a_lookup(self, caplog: pytest.LogCaptureFixture):
        class Broken:
            async def get(self, key: str) -> bytes | None:
                raise OSError("disk on fire")

            async def set(self, key: str, value: bytes, ttl: float) -> None:
                raise OSError("disk on fire")

            async def delete(self, key: str) -> None:
                raise OSError("disk on fire")

        loader = CachedLoader(Broken())

        async def fetch() -> Model:
            return Model(5)

        assert await loader.load("key", ttl=60.0, fetch=fetch, decode=decode_model) == Model(5)
        assert "cache entry" in caplog.text

    async def test_undecodable_entry_counts_as_a_miss(self):
        storage = MemoryCache()
        await storage.set("v1:key", b"not json", 60)
        loader = CachedLoader(storage)

        async def fetch() -> Model:
            return Model(9)

        assert await loader.load("key", ttl=60.0, fetch=fetch, decode=decode_model) == Model(9)
        assert await storage.get("v1:key") == b'{"value":9}'


class TestLoadCurrent:
    """Models kept only until the site's feed changes; the feed is a plain function here."""

    class Feed:
        def __init__(self) -> None:
            self.newest: str | Exception = "a"
            self.reads = 0

        async def __call__(self) -> str:
            self.reads += 1
            if isinstance(self.newest, Exception):
                raise self.newest
            return self.newest

    class Pages:
        def __init__(self) -> None:
            self.fetched = 0

        async def __call__(self) -> Model:
            self.fetched += 1
            return Model(self.fetched)

    def loader(
        self, feed: "TestLoadCurrent.Feed", clock: Clock, check_interval: float | None = 1800.0
    ) -> CachedLoader:
        return CachedLoader(
            MemoryCache(clock=clock),
            read_feed=feed,
            check_interval=check_interval,
            unverified_ttl=900.0,
        )

    async def test_kept_while_the_feed_is_unchanged(self, clock: Clock):
        feed, pages = self.Feed(), self.Pages()
        loader = self.loader(feed, clock)

        for _ in range(3):
            assert await loader.load_current("key", ttl=86400.0, fetch=pages, decode=decode_model) == Model(1)
            clock.now += 1801

        assert (feed.reads, pages.fetched) == (3, 1)

    async def test_dropped_when_the_feed_changes(self, clock: Clock):
        feed, pages = self.Feed(), self.Pages()
        loader = self.loader(feed, clock)

        await loader.load_current("key", ttl=86400.0, fetch=pages, decode=decode_model)
        feed.newest = "b"
        clock.now += 1801
        reloaded = await loader.load_current("key", ttl=86400.0, fetch=pages, decode=decode_model)
        plain = await loader.load("other", ttl=86400.0, fetch=pages, decode=decode_model)
        clock.now += 1801
        feed.newest = "c"

        assert reloaded == Model(2)
        # `load` is not tied to the feed.
        assert await loader.load("other", ttl=86400.0, fetch=pages, decode=decode_model) == plain

    async def test_unreadable_feed_shortens_the_lifetime_and_is_retried(self, clock: Clock):
        feed, pages = self.Feed(), self.Pages()
        feed.newest = NotFoundError("https://animesub.info/rss/napisy", 404)
        loader = self.loader(feed, clock)

        await loader.load_current("key", ttl=86400.0, fetch=pages, decode=decode_model)
        clock.now += 59
        await loader.load_current("key", ttl=86400.0, fetch=pages, decode=decode_model)
        assert (feed.reads, pages.fetched) == (1, 1)

        clock.now += 842  # 901 seconds in: past the unverified lifetime
        await loader.load_current("key", ttl=86400.0, fetch=pages, decode=decode_model)
        assert (feed.reads, pages.fetched) == (2, 2)

    async def test_other_errors_from_the_feed_reader_are_not_swallowed(self, clock: Clock):
        feed = self.Feed()
        feed.newest = RuntimeError("a bug, not an outage")
        loader = self.loader(feed, clock)

        with pytest.raises(RuntimeError):
            await loader.load_current("key", ttl=60.0, fetch=self.Pages(), decode=decode_model)

    @pytest.mark.parametrize("off", ["no storage", "no interval", "no reader"])
    async def test_feed_is_not_read_when_it_cannot_help(self, clock: Clock, off: str):
        feed, pages = self.Feed(), self.Pages()
        loader = {
            "no storage": CachedLoader(None, read_feed=feed, check_interval=1800.0),
            "no interval": self.loader(feed, clock, check_interval=None),
            "no reader": CachedLoader(MemoryCache(clock=clock), check_interval=1800.0),
        }[off]

        await loader.load_current("key", ttl=86400.0, fetch=pages, decode=decode_model)
        await loader.load_current("key", ttl=86400.0, fetch=pages, decode=decode_model)

        assert feed.reads == 0
        assert pages.fetched == (2 if off == "no storage" else 1)
