"""Searching and reading anime and subtitles through the client."""

from collections.abc import Callable
from datetime import timedelta
from pathlib import Path

import httpx
import pytest

from animesubinfo2 import (
    AnimeSubInfo,
    AnimeType,
    CacheTTL,
    ClientConfig,
    NotFoundError,
    ResponseError,
    parse_subtitle_ref,
)
from animesubinfo2.cache import SqliteCache
from fakesite import FakeSite, anime_html, search_html, subtitle_html


class TestSearch:
    async def test_single_page(self, site: FakeSite):
        site.add_fixture("/szukaj?q=Fairy Princess Ren", "search_fairy_princess_ren")

        async with site.client() as client:
            results = [anime async for anime in client.search("Fairy Princess Ren")]

        assert [(anime.slug, anime.title, anime.matched_title) for anime in results] == [
            ("elf-princess-rane-tv", "Elf Princess Rane", "Fairy Princess Ren")
        ]
        assert site.requests == ["/szukaj?q=Fairy Princess Ren"]

    async def test_follows_pages_in_order(self, site: FakeSite):
        site.add_fixture("/szukaj?q=naruto", "search_naruto")
        site.add_fixture("/szukaj?q=naruto&page=2", "search_naruto_page2")

        async with site.client() as client:
            results = [anime async for anime in client.search("naruto")]

        assert len(results) == 38
        assert results[0].slug == "naruto-tv"
        assert results[30].slug == "naruto-shippuden-the-movie-1-film"
        assert results[30].type is AnimeType.MOVIE
        assert site.requests == ["/szukaj?q=naruto", "/szukaj?page=2&q=naruto"]

    async def test_page_limit(self, site: FakeSite):
        site.add_fixture("/szukaj?q=naruto", "search_naruto")

        async with site.client() as client:
            results = [anime async for anime in client.search("naruto", max_pages=1)]

        assert len(results) == 30
        assert site.count() == 1

    async def test_later_pages_are_fetched_only_when_reached(self, site: FakeSite):
        site.add_fixture("/szukaj?q=naruto", "search_naruto")

        async with site.client() as client:
            async for anime in client.search("naruto"):
                if anime.slug == "naruto-tv":
                    break

        assert site.count() == 1

    async def test_no_results(self, site: FakeSite):
        site.add_fixture("/szukaj?q=qwxzvkjq", "search_empty")

        async with site.client() as client:
            assert [anime async for anime in client.search("qwxzvkjq")] == []

    async def test_single_page_object(self, site: FakeSite):
        site.add_fixture("/szukaj?q=naruto&page=2", "search_naruto_page2")

        async with site.client() as client:
            page = await client.search_page("naruto", page=2)

        assert (page.page, page.last_page, len(page.results)) == (2, 2, 8)

    async def test_http_error(self, site: FakeSite):
        site.add("/szukaj?q=test", httpx.Response(500))

        async with site.client() as client:
            with pytest.raises(ResponseError) as error:
                await client.search_page("test")

        assert error.value.status_code == 500

    async def test_equivalent_queries_share_a_cache_entry(self, site: FakeSite):
        site.add("/szukaj?q=Yuru Camp", search_html([("a", "Yuru Camp")]))

        async with site.client() as client:
            first = await client.search_page("Yuru Camp")
            second = await client.search_page("  yuru   camp ")

        assert first == second
        assert site.count() == 1


class TestAnime:
    async def test_get_anime(self, site: FakeSite):
        site.add_fixture("/anime/evangelion-10-you-are-not-alone-film", "anime_evangelion_movie")

        async with site.client() as client:
            anime = await client.get_anime("evangelion-10-you-are-not-alone-film")

        assert anime.title == "Evangelion: 1.0 You Are (Not) Alone"
        assert anime.type is AnimeType.MOVIE
        assert "Evangelion Shin Gekijouban: Jo" in anime.titles

    async def test_listing_pages(self, site: FakeSite):
        slug = "higurashi-no-naku-koro-ni-kai-tv"
        site.add_fixture(f"/anime/{slug}", "anime_higurashi_kai")
        site.add_fixture(f"/anime/{slug}?page=2", "anime_higurashi_kai_page2")

        async with site.client() as client:
            subtitles = [subtitle async for subtitle in client.iter_subtitles(slug)]

        assert len(subtitles) == 36
        assert subtitles[0].id == f"{slug}/odc-1-shizu"
        assert subtitles[-1].episode == 24

    async def test_episode_filter(self, site: FakeSite):
        site.add_fixture("/anime/neon-genesis-evangelion-tv?odcinek=5", "anime_nge_episode5")

        async with site.client() as client:
            page = await client.get_anime_page("neon-genesis-evangelion-tv", episode=5)

        assert page.total == 8
        assert all(subtitle.covers(5) for subtitle in page.subtitles)

    async def test_unknown_anime(self, site: FakeSite):
        async with site.client() as client:
            with pytest.raises(NotFoundError):
                await client.get_anime("does-not-exist")


class TestSubtitle:
    SLUG = "higurashi-no-naku-koro-ni-kai-tv"

    @pytest.mark.parametrize(
        "ref",
        [
            f"{SLUG}/odc-1-shizu",
            f"https://animesub.info/anime/{SLUG}/napisy/odc-1-shizu",
            f"https://animesub.info/anime/{SLUG}/napisy/odc-1-shizu/pobierz/22437",
            f"/anime/{SLUG}/napisy/odc-1-shizu#comments",
        ],
    )
    async def test_get_by_id_or_url(self, site: FakeSite, ref: str):
        site.add_fixture(f"/anime/{self.SLUG}/napisy/odc-1-shizu", "subtitle_higurashi_kai_shizu")

        async with site.client() as client:
            subtitle = await client.get_subtitle(ref)

        assert subtitle.id == f"{self.SLUG}/odc-1-shizu"
        assert subtitle.added_by == "Naraku_no_Hana"
        assert len(subtitle.files) == 3

    async def test_get_from_listing_entry(self, site: FakeSite):
        site.add_fixture(f"/anime/{self.SLUG}?odcinek=1", "anime_higurashi_kai_episode1")
        site.add_fixture(f"/anime/{self.SLUG}/napisy/odc-1-lb333", "subtitle_higurashi_kai_lb333")

        async with site.client() as client:
            entry = (await client.get_anime_page(self.SLUG, episode=1)).subtitles[1]
            subtitle = await client.get_subtitle(entry)

        assert subtitle.id == entry.id
        assert subtitle.author == entry.author == "lb333"

    async def test_unknown_subtitle(self, site: FakeSite):
        async with site.client() as client:
            with pytest.raises(NotFoundError):
                await client.get_subtitle("naruto-tv/nope")

    @pytest.mark.parametrize("ref", ["", "naruto-tv", "a/b/c", "https://animesub.info/katalog"])
    def test_invalid_reference(self, ref: str):
        with pytest.raises(ValueError):
            parse_subtitle_ref(ref)


class TestLegacyIds:
    async def test_old_id_redirects_to_the_new_subtitle(self, site: FakeSite):
        target = "https://animesub.info/anime/higurashi-no-naku-koro-ni-kai-tv/napisy/odc-1-shizu"
        site.add("/szukaj.php?ID=21684", httpx.Response(301, headers={"location": target}))

        async with site.client() as client:
            assert (
                await client.resolve_legacy_id(21684)
                == "higurashi-no-naku-koro-ni-kai-tv/odc-1-shizu"
            )

        assert site.count() == 1  # the redirect itself is not followed

    async def test_unknown_old_id(self, site: FakeSite):
        site.add("/szukaj.php?ID=2", httpx.Response(302, headers={"location": "https://animesub.info/szukaj"}))

        async with site.client() as client:
            assert await client.resolve_legacy_id(1) is None
            assert await client.resolve_legacy_id(2) is None


class TestCaching:
    def routes(self, site: FakeSite) -> None:
        site.add("/szukaj?q=show", search_html([("show-tv", "Show")]))
        site.add("/anime/show-tv", anime_html("show-tv", "Show"))
        site.add("/anime/show-tv/napisy/odc-1-a", subtitle_html("show-tv", "odc-1-a", "Show"))

    async def browse(self, client: AnimeSubInfo) -> None:
        await client.search_page("show")
        await client.get_anime("show-tv")
        await client.get_subtitle("show-tv/odc-1-a")

    async def test_default_memory_cache_serves_repeats(self, site: FakeSite):
        self.routes(site)

        async with site.client() as client:
            await self.browse(client)
            await self.browse(client)

        assert site.count() == 3

    async def test_caches_are_private_to_each_client(self, site: FakeSite):
        self.routes(site)

        async with site.client() as first, site.client() as second:
            await self.browse(first)
            await self.browse(second)

        assert site.count() == 6

    async def test_cache_can_be_disabled(self, site: FakeSite):
        self.routes(site)

        async with site.client(cache=None) as client:
            await self.browse(client)
            await self.browse(client)

        assert site.count() == 6

    async def test_zero_ttl_disables_one_kind(self, site: FakeSite):
        self.routes(site)
        config = ClientConfig(
            rate_limit=None, cache_ttl=CacheTTL(listing=timedelta(0), feed=None)
        )

        async with site.client(config) as client:
            await self.browse(client)
            await self.browse(client)

        assert site.count("/szukaj") == 1
        assert site.count("/anime/show-tv/napisy") == 1
        assert site.requests.count("/anime/show-tv") == 2

    async def test_sqlite_cache_is_shared_across_clients(self, site: FakeSite, tmp_path: Path):
        self.routes(site)

        async with SqliteCache(tmp_path / "cache.db") as cache:
            async with site.client(cache=cache) as first:
                await self.browse(first)
                subtitle = await first.get_subtitle("show-tv/odc-1-a")
            async with site.client(cache=cache) as second:
                await self.browse(second)
                assert await second.get_subtitle("show-tv/odc-1-a") == subtitle

        assert site.count() == 3


async def test_clients_work_without_a_context_manager(site: FakeSite):
    site.add("/szukaj?q=show", search_html([("show-tv", "Show")]))
    client = site.client()

    try:
        assert (await client.search_page("show")).results[0].slug == "show-tv"
    finally:
        await client.aclose()


@pytest.mark.parametrize(
    "build",
    [
        lambda: ClientConfig(concurrency=0),
        lambda: ClientConfig(max_retries=-1),
        lambda: ClientConfig(max_candidates=0),
        lambda: ClientConfig(max_listing_pages=0),
        lambda: ClientConfig(title_threshold=0.0),
    ],
)
def test_config_is_validated(build: Callable[[], ClientConfig]):
    with pytest.raises(ValueError):
        build()
