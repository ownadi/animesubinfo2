"""Searches and listings stay cached until the site's feed changes."""

import asyncio
import logging
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from animesubinfo2 import CacheTTL, ClientConfig, MemoryCache
from animesubinfo2.cache import SqliteCache
from fakesite import CHECKED, FEED, FakeSite, anime_html, feed_xml, search_html, subtitle_html

SEARCH = "/szukaj?q=Show"
LISTING = "/anime/show-tv?odcinek=1"
SUBTITLE = "/anime/show-tv/napisy/odc-1-a"
VIDEO = "Show - 01.mkv"
MINUTE = 60.0
HOUR = 60 * MINUTE


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def cache(clock: Clock) -> MemoryCache:
    return MemoryCache(clock=clock)


@pytest.fixture
def show(site: FakeSite) -> FakeSite:
    """One anime with one subtitle, and a feed."""
    site.add(FEED, feed_xml("show-tv/napisy/odc-1-a"))
    site.add(SEARCH, search_html([("show-tv", "Show")]))
    site.add(LISTING, anime_html("show-tv", "Show", [("odc-1-a", "Odcinek 1", "A", "01.01.2024")]))
    site.add(SUBTITLE, subtitle_html("show-tv", "odc-1-a", "Show"))
    return site


class TestFeedCheck:
    async def test_feed_is_read_first_and_once(self, show: FakeSite, cache: MemoryCache):
        async with show.client(CHECKED, cache=cache) as client:
            assert await client.find_best(VIDEO) is not None
            assert await client.find_best(VIDEO) is not None

        assert show.requests == [FEED, SEARCH, LISTING, SUBTITLE]

    async def test_unchanged_feed_keeps_pages_cached(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        async with show.client(CHECKED, cache=cache) as client:
            await client.find_best(VIDEO)
            for _ in range(5):
                clock.now += 31 * MINUTE
                assert await client.find_best(VIDEO) is not None

        # Five more looks at the feed, and nothing else.
        assert show.count(FEED) == 6
        assert show.count() == 6 + 3

    async def test_feed_is_checked_at_most_once_per_interval(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        async with show.client(CHECKED, cache=cache) as client:
            await client.find_best(VIDEO)
            clock.now += 29 * MINUTE
            await client.find_best(VIDEO)
            assert show.count(FEED) == 1
            clock.now += 2 * MINUTE
            await client.find_best(VIDEO)
            assert show.count(FEED) == 2

    async def test_changed_feed_drops_searches_and_listings(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        async with show.client(CHECKED, cache=cache) as client:
            first = await client.find_best(VIDEO)

            show.add(FEED, feed_xml("show-tv/napisy/odc-1-b", "show-tv/napisy/odc-1-a"))
            show.add(
                LISTING,
                anime_html(
                    "show-tv",
                    "Show",
                    [("odc-1-b", "Odcinek 1", "B", "02.01.2024"), ("odc-1-a", "Odcinek 1", "A", "01.01.2024")],
                ),
            )
            show.add("/anime/show-tv/napisy/odc-1-b", subtitle_html("show-tv", "odc-1-b", "Show", author="B"))
            clock.now += 31 * MINUTE
            matches = await client.find_matches(VIDEO)

        assert first is not None and first.subtitle.slug == "odc-1-a"
        assert {match.subtitle.slug for match in matches} == {"odc-1-a", "odc-1-b"}
        assert show.count(SEARCH) == 2
        assert show.count(LISTING) == 2
        # The subtitle page read before the change is still good.
        assert show.count(SUBTITLE) == 1

    async def test_change_is_noticed_at_the_next_check_not_before(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        async with show.client(CHECKED, cache=cache) as client:
            await client.find_best(VIDEO)
            show.add(FEED, feed_xml("other-tv/napisy/odc-9-z"))

            clock.now += 10 * MINUTE
            await client.find_best(VIDEO)
            assert show.count(LISTING) == 1

            clock.now += 21 * MINUTE
            await client.find_best(VIDEO)
            assert show.count(LISTING) == 2

    async def test_only_the_newest_entry_matters(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        show.add(FEED, feed_xml("a", "b", "c"))
        async with show.client(CHECKED, cache=cache) as client:
            await client.find_best(VIDEO)
            # Older entries dropping off the end is not a change.
            show.add(FEED, feed_xml("a", "b"))
            clock.now += 31 * MINUTE
            await client.find_best(VIDEO)

        assert show.count(LISTING) == 1

    async def test_lifetimes_are_still_an_upper_bound(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        async with show.client(CHECKED, cache=cache) as client:
            await client.find_best(VIDEO)
            clock.now += 23 * HOUR
            await client.find_best(VIDEO)
            assert (show.count(SEARCH), show.count(LISTING)) == (1, 1)

            clock.now += 2 * HOUR
            await client.find_best(VIDEO)
            assert (show.count(SEARCH), show.count(LISTING)) == (2, 2)

        assert show.count(SUBTITLE) == 1

    async def test_concurrent_lookups_read_the_feed_once(self, show: FakeSite, cache: MemoryCache):
        async with show.client(CHECKED, cache=cache) as client:
            await asyncio.gather(*(client.find_best(VIDEO) for _ in range(5)))

        assert show.count(FEED) == 1
        assert show.count() == 4

    async def test_browsing_goes_through_the_same_check(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        async with show.client(CHECKED, cache=cache) as client:
            await client.search_page("Show")
            await client.get_anime_page("show-tv", episode=1)
            show.add(FEED, feed_xml("something-new"))
            clock.now += 31 * MINUTE
            await client.search_page("Show")
            await client.get_anime_page("show-tv", episode=1)

        assert show.requests == [FEED, SEARCH, LISTING, FEED, SEARCH, LISTING]

    async def test_state_is_shared_through_a_persistent_cache(self, show: FakeSite, tmp_path: Path):
        async with SqliteCache(tmp_path / "cache.db") as storage:
            async with show.client(CHECKED, cache=storage) as first:
                await first.find_best(VIDEO)
            async with show.client(CHECKED, cache=storage) as second:
                assert await second.find_best(VIDEO) is not None

        assert show.requests == [FEED, SEARCH, LISTING, SUBTITLE]


class TestWithoutTheFeed:
    @pytest.mark.parametrize(
        "answer",
        [
            httpx.Response(404),
            httpx.Response(503),
            httpx.Response(200, content=b"<html><body><main>Przerwa techniczna</main></body></html>"),
        ],
        ids=["missing", "failing", "not a feed"],
    )
    async def test_unreadable_feed_does_not_fail_lookups(
        self,
        show: FakeSite,
        cache: MemoryCache,
        clock: Clock,
        caplog: pytest.LogCaptureFixture,
        answer: httpx.Response,
    ):
        show.add(FEED, answer)

        with caplog.at_level(logging.WARNING, logger="animesubinfo2"):
            async with show.client(CHECKED, cache=cache) as client:
                assert await client.find_best(VIDEO) is not None
                attempts = show.count(FEED)
                # Pages are cached all the same, and the feed is left alone for a minute.
                assert await client.find_best(VIDEO) is not None
                assert show.count(FEED) == attempts
                assert show.count() == attempts + 3

                clock.now += 61
                await client.find_best(VIDEO)
                assert show.count(FEED) == 2 * attempts
                assert show.count(LISTING) == 1

        assert "Could not read the site's feed" in caplog.text

    async def test_unverified_pages_live_only_briefly(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        show.add(FEED, httpx.Response(404))

        async with show.client(CHECKED, cache=cache) as client:
            await client.find_best(VIDEO)
            clock.now += 14 * MINUTE
            await client.find_best(VIDEO)
            assert (show.count(SEARCH), show.count(LISTING)) == (1, 1)

            clock.now += 2 * MINUTE
            await client.find_best(VIDEO)
            assert (show.count(SEARCH), show.count(LISTING)) == (2, 2)

    async def test_feed_coming_back_is_picked_up(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        working = feed_xml("show-tv/napisy/odc-1-a")
        show.add(FEED, httpx.Response(404))

        async with show.client(CHECKED, cache=cache) as client:
            await client.find_best(VIDEO)
            show.add(FEED, working)
            clock.now += 61
            await client.find_best(VIDEO)
            # From here on the day-long lifetimes apply again.
            clock.now += 31 * MINUTE
            await client.find_best(VIDEO)

        assert show.count(LISTING) == 2

    async def test_check_can_be_turned_off(self, show: FakeSite, cache: MemoryCache, clock: Clock):
        config = ClientConfig(rate_limit=None, cache_ttl=CacheTTL(feed=None))

        async with show.client(config, cache=cache) as client:
            await client.find_best(VIDEO)
            clock.now += 14 * MINUTE
            await client.find_best(VIDEO)
            assert show.count() == 3

            clock.now += 2 * MINUTE
            await client.find_best(VIDEO)

        assert show.count(FEED) == 0
        assert (show.count(SEARCH), show.count(LISTING), show.count(SUBTITLE)) == (2, 2, 1)

    async def test_unverified_lifetime_is_configurable(
        self, show: FakeSite, cache: MemoryCache, clock: Clock
    ):
        ttl = CacheTTL(feed=None, unverified=timedelta(hours=2), listing=timedelta(hours=1))
        config = ClientConfig(rate_limit=None, cache_ttl=ttl)

        async with show.client(config, cache=cache) as client:
            await client.find_best(VIDEO)
            clock.now += 61 * MINUTE
            await client.find_best(VIDEO)

        # The shorter of the two bounds wins: the listing's own hour.
        assert (show.count(SEARCH), show.count(LISTING)) == (1, 2)

    async def test_no_cache_means_no_feed_requests(self, show: FakeSite):
        async with show.client(CHECKED, cache=None) as client:
            await client.find_best(VIDEO)
            await client.find_best(VIDEO)

        assert show.count(FEED) == 0
        assert show.count() == 6
