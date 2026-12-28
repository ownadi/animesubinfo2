"""Finding subtitles for a video file.

Covers the old animesubinfo `find_best_subtitles` / `find_subtitles` cases on the new
site's flow: search, then the anime's listing, then each subtitle's page.
"""

import asyncio
from datetime import timedelta

import httpx
import pytest

from animesubinfo2 import (
    AnimeType,
    CacheTTL,
    ClientConfig,
    MatchScore,
    ResponseError,
    VideoFile,
)
from fakesite import FAST, FakeSite, anime_html, search_html, subtitle_html

HIGURASHI = "higurashi-no-naku-koro-ni-kai-tv"
EVANGELION = "evangelion-10-you-are-not-alone-film"


def show(site: FakeSite, entries: list[tuple[str, str, str, str]], *, episode: int | None = 1, **details: str) -> None:
    """Register a one-anime site: search, listing and a page per subtitle.

    `details` maps a subtitle slug (with "-" as "_") to its description.
    """
    query = "" if episode is None else f"?odcinek={episode}"
    site.add("/szukaj?q=Show", search_html([("show-tv", "Show")]))
    site.add(f"/anime/show-tv{query}", anime_html("show-tv", "Show", entries))
    for slug, label, author, _ in entries:
        site.add(
            f"/anime/show-tv/napisy/{slug}",
            subtitle_html(
                "show-tv",
                slug,
                "Show",
                label=f"Napisy: {label}",
                author=author,
                description=details.get(slug.replace("-", "_"), ""),
            ),
        )


class TestRealPages:
    async def test_episode_of_a_series(self, site: FakeSite):
        site.add_fixture("/szukaj?q=Higurashi no Naku Koro ni Kai", "search_higurashi_kai")
        site.add_fixture(f"/anime/{HIGURASHI}?odcinek=1", "anime_higurashi_kai_episode1")
        site.add_fixture(f"/anime/{HIGURASHI}/napisy/odc-1-shizu", "subtitle_higurashi_kai_shizu")
        site.add_fixture(f"/anime/{HIGURASHI}/napisy/odc-1-lb333", "subtitle_higurashi_kai_lb333")

        async with site.client() as client:
            matches = await client.find_matches(
                "[Naraku_no_Hana] Higurashi no Naku Koro ni Kai - 01 [ASS].mkv"
            )

        assert [match.subtitle.slug for match in matches] == ["odc-1-shizu", "odc-1-lb333"]
        best = matches[0]
        # The group that released the video is credited in the description.
        assert best.subtitle.added_by == "Naraku_no_Hana"
        assert best.subtitle.anime_title == "Higurashi no Naku Koro ni Kai"
        assert best.subtitle.episode == 1
        assert best.score.title == 100
        assert best.score.group == 1
        assert matches[1].score.group == 0
        # One search, one listing, one page per listed subtitle.
        assert site.count() == 4

    async def test_exact_release_is_recognised_as_synced(self, site: FakeSite):
        site.add_fixture("/szukaj?q=Higurashi no Naku Koro ni Kai", "search_higurashi_kai")
        site.add_fixture(f"/anime/{HIGURASHI}?odcinek=1", "anime_higurashi_kai_episode1")
        site.add_fixture(f"/anime/{HIGURASHI}/napisy/odc-1-shizu", "subtitle_higurashi_kai_shizu")
        site.add_fixture(f"/anime/{HIGURASHI}/napisy/odc-1-lb333", "subtitle_higurashi_kai_lb333")

        async with site.client() as client:
            best = await client.find_best(
                "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE].mkv"
            )

        assert best is not None
        assert best.subtitle.slug == "odc-1-shizu"
        assert best.is_probably_synced
        assert best.score.file >= 2  # checksum and file name are both in the file list

    async def test_movie_found_through_an_alternative_title(self, site: FakeSite):
        site.add_fixture("/szukaj?q=Evangelion Shin Gekijouban Jo", "search_evangelion_jo")
        site.add_fixture(f"/anime/{EVANGELION}", "anime_evangelion_movie")
        for slug, name in [
            ("odc-1-koltom", "subtitle_evangelion_movie_koltom"),
            ("special-groozin", "subtitle_evangelion_movie_special"),
            ("special-koltom", "subtitle_evangelion_movie_special_koltom"),
            ("special-koltom-2", "subtitle_evangelion_movie_special_koltom_2"),
        ]:
            site.add_fixture(f"/anime/{EVANGELION}/napisy/{slug}", name)

        async with site.client() as client:
            matches = await client.find_matches(
                "[Group] Evangelion Shin Gekijouban Jo [BD 1080p].mkv"
            )

        # A film's subtitles are either unnumbered or its single "episode 1".
        assert {match.subtitle.slug for match in matches} == {
            "odc-1-koltom",
            "special-groozin",
            "special-koltom",
            "special-koltom-2",
        }
        assert all(match.subtitle.anime_type is AnimeType.MOVIE for match in matches)
        assert all(match.score.title == 100 for match in matches)
        # The Blu-ray 1080p releases outrank the cinema rip.
        assert matches[0].subtitle.is_special
        assert matches[-1].subtitle.slug == "odc-1-koltom"


class TestResolution:
    async def test_single_exact_result(self, site: FakeSite):
        site.add_fixture("/szukaj?q=Platinum End", "search_platinum_end")
        site.add(
            "/anime/platinum-end-tv?odcinek=1",
            anime_html("platinum-end-tv", "Platinum End", [("odc-1-x", "Odcinek 1", "X", "08.10.2021")]),
        )
        site.add(
            "/anime/platinum-end-tv/napisy/odc-1-x",
            subtitle_html("platinum-end-tv", "odc-1-x", "Platinum End"),
        )

        async with site.client() as client:
            from_name = await client.find_best("[SubsPlease] Platinum End - 01 [1080p].mkv")
            from_parsed = await client.find_best(VideoFile(title="Platinum End", episode=1))

        assert from_name is not None and from_parsed is not None
        assert from_name.subtitle == from_parsed.subtitle
        assert from_name.subtitle.anime_title == "Platinum End"
        assert from_name.subtitle.covers(1)

    async def test_no_search_results(self, site: FakeSite):
        site.add_fixture("/szukaj?q=Empty Results", "search_empty")

        async with site.client() as client:
            assert await client.find_best("[Group] Empty Results - 01.mkv") is None
            assert await client.find_matches("[Group] Empty Results - 01.mkv") == []

        assert site.count() == 1

    async def test_no_title_makes_no_requests(self, site: FakeSite):
        async with site.client() as client:
            assert await client.find_matches(VideoFile(title="")) == []
            assert await client.find_best("") is None

        assert site.requests == []

    async def test_unrelated_results_are_rejected(self, site: FakeSite):
        # The site's search is fuzzy and may return anything for nonsense.
        site.add(
            "/szukaj?q=ZZZ Nonexistent Anime",
            search_html([("anime-de-training-tv", "Anime de Training! XX"), ("other-tv", "Other")]),
        )
        site.add("/anime/anime-de-training-tv?odcinek=1", anime_html("anime-de-training-tv", "Anime de Training! XX"))
        site.add("/anime/other-tv?odcinek=1", anime_html("other-tv", "Other"))

        async with site.client() as client:
            assert await client.find_best("[Group] ZZZ Nonexistent Anime - 01.mkv") is None

        assert site.count("/anime/anime-de-training-tv/napisy") == 0

    async def test_sequel_found_through_an_alternative_title(self, site: FakeSite):
        # None of the result titles is "Bakuman II"; only the second
        # season's own page lists "Bakuman. 2" among its titles.
        site.add_fixture("/szukaj?q=Bakuman II", "search_bakuman_ii")
        site.add("/anime/bakuman-tv?odcinek=3", anime_html("bakuman-tv", "Bakuman", [("odc-3-a", "Odcinek 3", "A", "01.01.2011")]))
        site.add_fixture("/anime/bakuman-2011-tv?odcinek=3", "anime_bakuman_2011_episode3")
        site.add("/anime/bakuman-2012-tv?odcinek=3", anime_html("bakuman-2012-tv", "Bakuman. (2012)", alt_titles=["Bakuman. 3"]))
        for slug in ("odc-3-bobek784", "odc-3-kurara", "odc-3-yuki88"):
            site.add(
                f"/anime/bakuman-2011-tv/napisy/{slug}",
                subtitle_html("bakuman-2011-tv", slug, "Bakuman. (2011)", label="Napisy do odcinka 3", alt_titles=["Bakuman. 2"]),
            )

        async with site.client() as client:
            matches = await client.find_matches("Bakuman II - 03.mkv")

        assert {match.subtitle.anime_slug for match in matches} == {"bakuman-2011-tv"}
        assert len(matches) == 3
        assert all(match.score.title == 100 for match in matches)
        assert site.count("/anime/bakuman-tv/napisy") == 0

    async def test_season_picks_the_sequel_over_the_first_season(self, site: FakeSite):
        site.add_fixture("/szukaj?q=Yuru Camp", "search_yuru_camp")
        for slug, title in [("yuru-camp-season-2-tv", "Yuru Camp Season 2"), ("laid-back-camp-s2-tv", "Laid-Back Camp S2")]:
            site.add(f"/anime/{slug}?odcinek=4", anime_html(slug, title, [("odc-4-a", "Odcinek 4", "A", "01.02.2021")]))
            site.add(f"/anime/{slug}/napisy/odc-4-a", subtitle_html(slug, "odc-4-a", title, label="Napisy do odcinka 4"))

        async with site.client() as client:
            matches = await client.find_matches("[SubsPlease] Yuru Camp S2 - 04 (1080p).mkv")

        # The catalogue has two entries for the second season; both count,
        # the first season and the third do not.
        assert {match.subtitle.anime_slug for match in matches} == {
            "yuru-camp-season-2-tv",
            "laid-back-camp-s2-tv",
        }
        assert site.count("/anime/laid-back-camp-tv") == 0
        assert site.count("/anime/laid-back-camp-season-3-tv") == 0

    async def test_best_fuzzy_candidate_wins_when_nothing_is_exact(self, site: FakeSite):
        site.add("/szukaj?q=Elf Princess Ren", search_html([("other-tv", "Elf Tale"), ("elf-princess-rane-tv", "Elf Princess Rane")]))
        site.add("/anime/other-tv?odcinek=1", anime_html("other-tv", "Elf Tale", [("odc-1-o", "Odcinek 1", "O", "01.01.2000")]))
        site.add("/anime/elf-princess-rane-tv?odcinek=1", anime_html("elf-princess-rane-tv", "Elf Princess Rane", [("odc-1-a", "Odcinek 1", "A", "01.01.2000")]))
        site.add("/anime/elf-princess-rane-tv/napisy/odc-1-a", subtitle_html("elf-princess-rane-tv", "odc-1-a", "Elf Princess Rane"))

        async with site.client() as client:
            matches = await client.find_matches("Elf Princess Ren - 01.mkv")

        assert [match.subtitle.id for match in matches] == ["elf-princess-rane-tv/odc-1-a"]
        assert 85 <= matches[0].score.title < 100

    async def test_candidates_examined_are_capped(self, site: FakeSite):
        results = [(f"show-{index}-tv", f"Show Variant {index}") for index in range(8)]
        site.add("/szukaj?q=Show", search_html(results))
        for slug, title in results:
            site.add(f"/anime/{slug}?odcinek=1", anime_html(slug, title))

        async with site.client(ClientConfig(rate_limit=None, max_candidates=2)) as client:
            await client.find_matches("Show - 01.mkv")

        assert site.count("/anime/") == 2


class TestEpisodes:
    async def test_only_the_requested_episode_is_listed(self, site: FakeSite):
        show(site, [("odc-5-a", "Odcinek 5", "A", "01.01.2020")], episode=5)

        async with site.client() as client:
            best = await client.find_best("Show - 05.mkv")

        assert best is not None and best.subtitle.episode == 5
        assert "/anime/show-tv?odcinek=5" in site.requests

    async def test_entries_for_other_episodes_are_skipped_unread(self, site: FakeSite):
        show(
            site,
            [("odc-1-a", "Odcinek 1", "A", "01.01.2020"), ("odc-2-a", "Odcinek 2", "A", "01.01.2020")],
        )

        async with site.client() as client:
            matches = await client.find_matches("Show - 01.mkv")

        assert [match.subtitle.slug for match in matches] == ["odc-1-a"]
        assert site.count("/anime/show-tv/napisy/odc-2-a") == 0

    async def test_multi_episode_subtitle_covers_its_range(self, site: FakeSite):
        show(site, [("odc-1-a", "Odcinki 1-12", "A", "01.01.2020")], episode=7)

        async with site.client() as client:
            best = await client.find_best("Show - 07.mkv")

        assert best is not None
        assert (best.subtitle.episode, best.subtitle.to_episode) == (1, 12)

    async def test_episode_file_does_not_match_specials(self, site: FakeSite):
        show(site, [("special-a", "Special", "A", "01.01.2020")])

        async with site.client() as client:
            assert await client.find_matches("Show - 01.mkv") == []

    async def test_file_without_episode_matches_only_specials_of_a_series(self, site: FakeSite):
        show(
            site,
            [("odc-1-a", "Odcinek 1", "A", "01.01.2020"), ("special-b", "Special", "B", "01.01.2020")],
            episode=None,
        )

        async with site.client() as client:
            matches = await client.find_matches("[Group] Show [BD 1080p].mkv")

        assert [match.subtitle.slug for match in matches] == ["special-b"]

    async def test_all_listing_pages_are_read(self, site: FakeSite):
        site.add("/szukaj?q=Show", search_html([("show-tv", "Show")]))
        for number in (1, 2, 3):
            slug = f"odc-1-author{number}"
            suffix = "" if number == 1 else f"&page={number}"
            site.add(
                f"/anime/show-tv?odcinek=1{suffix}",
                anime_html("show-tv", "Show", [(slug, "Odcinek 1", f"Author {number}", "01.01.2020")], current=number, last=3),
            )
            site.add(f"/anime/show-tv/napisy/{slug}", subtitle_html("show-tv", slug, "Show"))

        async with site.client() as client:
            matches = await client.find_matches("Show - 01.mkv")
        assert len(matches) == 3

        site.requests.clear()
        async with site.client(ClientConfig(rate_limit=None, max_listing_pages=2)) as client:
            assert len(await client.find_matches("Show - 01.mkv")) == 2
        assert "/anime/show-tv?odcinek=1&page=3" not in site.requests

    async def test_subtitle_removed_after_listing_is_skipped(self, site: FakeSite):
        show(site, [("odc-1-a", "Odcinek 1", "A", "01.01.2020")])
        site.add(
            "/anime/show-tv?odcinek=1",
            anime_html(
                "show-tv",
                "Show",
                [("odc-1-a", "Odcinek 1", "A", "01.01.2020"), ("odc-1-gone", "Odcinek 1", "G", "01.01.2020")],
            ),
        )

        async with site.client() as client:
            matches = await client.find_matches("Show - 01.mkv")

        assert [match.subtitle.slug for match in matches] == ["odc-1-a"]


class TestRanking:
    async def test_ordered_by_score_then_newest(self, site: FakeSite):
        site.add("/szukaj?q=Show", search_html([("show-tv", "Show")]))
        entries = [
            ("odc-1-plain-old", "Odcinek 1", "A", "01.01.2023"),
            ("odc-1-group", "Odcinek 1", "B", "01.01.2021"),
            ("odc-1-plain-new", "Odcinek 1", "C", "01.01.2025"),
            ("odc-1-synced", "Odcinek 1", "D", "01.01.2020"),
        ]
        site.add("/anime/show-tv?odcinek=1", anime_html("show-tv", "Show", entries))
        details = {
            "odc-1-plain-old": ("2023-01-01T00:00:00+01:00", ""),
            "odc-1-group": ("2021-01-01T00:00:00+01:00", "Synchro: SubsPlease"),
            "odc-1-plain-new": ("2025-01-01T00:00:00+01:00", ""),
            "odc-1-synced": ("2020-01-01T00:00:00+01:00", "Do wersji [SubsPlease] [ABCD1234]"),
        }
        for slug, (added, description) in details.items():
            site.add(
                f"/anime/show-tv/napisy/{slug}",
                subtitle_html("show-tv", slug, "Show", added=added, description=description),
            )

        async with site.client() as client:
            matches = await client.find_matches("[SubsPlease] Show - 01 [ABCD1234].mkv")

        assert [match.subtitle.slug for match in matches] == [
            "odc-1-synced",
            "odc-1-group",
            "odc-1-plain-new",
            "odc-1-plain-old",
        ]
        assert matches[0].score == MatchScore(title=100, file=1, group=1)
        assert [match.is_probably_synced for match in matches] == [True, False, False, False]

    async def test_find_best_is_the_first_match(self, site: FakeSite):
        show(
            site,
            [("odc-1-a", "Odcinek 1", "A", "01.01.2020"), ("odc-1-b", "Odcinek 1", "B", "01.01.2020")],
            odc_1_b="Synchro: BD",
        )

        async with site.client() as client:
            matches = await client.find_matches("[Group] Show - 01 [BD].mkv")
            best = await client.find_best("[Group] Show - 01 [BD].mkv")

        assert best == matches[0]
        assert best is not None and best.subtitle.slug == "odc-1-b"


class TestErrors:
    async def test_search_error_propagates(self, site: FakeSite):
        site.add("/szukaj?q=Test Anime", httpx.Response(500))

        async with site.client() as client:
            with pytest.raises(ResponseError) as error:
                await client.find_best("[Group] Test Anime - 01.mkv")

        assert error.value.status_code == 500

    async def test_listing_error_propagates(self, site: FakeSite):
        site.add("/szukaj?q=Show", search_html([("show-tv", "Show")]))
        site.add("/anime/show-tv?odcinek=1", httpx.Response(503))

        async with site.client() as client:
            with pytest.raises(ResponseError):
                await client.find_best("Show - 01.mkv")

    async def test_subtitle_error_propagates(self, site: FakeSite):
        show(site, [("odc-1-a", "Odcinek 1", "A", "01.01.2020")])
        site.add("/anime/show-tv/napisy/odc-1-a", httpx.Response(500))

        async with site.client() as client:
            with pytest.raises(ResponseError):
                await client.find_matches("Show - 01.mkv")


class TestCaching:
    def season(self, site: FakeSite) -> None:
        site.add("/szukaj?q=Show", search_html([("show-tv", "Show")]))
        for episode in (1, 2, 3):
            slug = f"odc-{episode}-a"
            site.add(
                f"/anime/show-tv?odcinek={episode}",
                anime_html("show-tv", "Show", [(slug, f"Odcinek {episode}", "A", "01.01.2020")]),
            )
            site.add(
                f"/anime/show-tv/napisy/{slug}",
                subtitle_html("show-tv", slug, "Show", label=f"Napisy do odcinka {episode}"),
            )

    async def test_repeat_lookup_makes_no_requests(self, site: FakeSite):
        self.season(site)

        async with site.client() as client:
            first = await client.find_best("Show - 01.mkv")
            requests = site.count()
            second = await client.find_best("Show - 01.mkv")

        assert first == second
        assert site.count() == requests == 3

    async def test_episodes_of_one_title_share_the_search(self, site: FakeSite):
        self.season(site)

        async with site.client() as client:
            for episode in (1, 2, 3):
                best = await client.find_best(f"Show - {episode:02d}.mkv")
                assert best is not None and best.subtitle.episode == episode

        assert site.count("/szukaj") == 1
        assert site.count() == 7

    async def test_concurrent_lookups_share_requests(self, site: FakeSite):
        self.season(site)

        async with site.client(cache=None) as client:
            results = await asyncio.gather(
                *(client.find_best(f"Show - {episode:02d}.mkv") for episode in (1, 2, 3, 1, 2, 3))
            )

        assert [best.subtitle.episode for best in results if best] == [1, 2, 3, 1, 2, 3]
        # Even without a cache, identical requests in flight are sent once.
        assert site.count("/szukaj") == 1
        assert site.count() == 7

    async def test_different_titles_are_cached_separately(self, site: FakeSite):
        self.season(site)
        site.add("/szukaj?q=Other", search_html([("other-tv", "Other")]))
        site.add("/anime/other-tv?odcinek=1", anime_html("other-tv", "Other", [("odc-1-b", "Odcinek 1", "B", "01.01.2020")]))
        site.add("/anime/other-tv/napisy/odc-1-b", subtitle_html("other-tv", "odc-1-b", "Other"))

        async with site.client() as client:
            show_best = await client.find_best("Show - 01.mkv")
            other_best = await client.find_best("Other - 01.mkv")

        assert show_best is not None and show_best.subtitle.anime_slug == "show-tv"
        assert other_best is not None and other_best.subtitle.anime_slug == "other-tv"
        assert site.count("/szukaj") == 2

    async def test_empty_results_are_cached_too(self, site: FakeSite):
        site.add_fixture("/szukaj?q=Empty Results", "search_empty")

        async with site.client() as client:
            assert await client.find_best("[Group] Empty Results - 01.mkv") is None
            assert await client.find_best("[Group] Empty Results - 02.mkv") is None

        assert site.count() == 1

    async def test_updated_subtitle_is_refetched(self, site: FakeSite):
        """A listing showing a newer date invalidates the cached details."""
        config = ClientConfig(
            rate_limit=None, cache_ttl=CacheTTL(listing=timedelta(0), feed=None)
        )
        site.add("/szukaj?q=Show", search_html([("show-tv", "Show")]))

        def publish(listed: str, added: str, updated: str | None, description: str) -> None:
            site.add("/anime/show-tv?odcinek=1", anime_html("show-tv", "Show", [("odc-1-a", "Odcinek 1", "A", listed)]))
            site.add(
                "/anime/show-tv/napisy/odc-1-a",
                subtitle_html("show-tv", "odc-1-a", "Show", added=added, updated=updated, description=description),
            )

        async with site.client(config) as client:
            publish("01.05.2024", "2024-05-01T12:00:00+02:00", None, "v1")
            first = await client.find_best("Show - 01.mkv")
            again = await client.find_best("Show - 01.mkv")
            assert site.count("/anime/show-tv/napisy") == 1

            publish("09.05.2024", "2024-05-01T12:00:00+02:00", "2024-05-09T08:00:00+02:00", "v2")
            updated = await client.find_best("Show - 01.mkv")

        assert first is not None and again is not None and updated is not None
        assert (first.subtitle.description, again.subtitle.description) == ("v1", "v1")
        assert updated.subtitle.description == "v2"
        assert site.count("/anime/show-tv/napisy") == 2


async def test_cancelling_a_lookup_stops_its_requests(site: FakeSite):
    started = asyncio.Event()
    finished: list[str] = []

    async def slow_listing(request: httpx.Request) -> httpx.Response:
        started.set()
        await asyncio.sleep(10)
        finished.append("listing")
        return httpx.Response(200)

    site.add("/szukaj?q=Show", search_html([("show-tv", "Show")]))
    site.add("/anime/show-tv?odcinek=1", slow_listing)

    async with site.client(FAST) as client:
        lookup = asyncio.ensure_future(client.find_best("Show - 01.mkv"))
        await asyncio.wait_for(started.wait(), 1)
        lookup.cancel()
        with pytest.raises(asyncio.CancelledError):
            await lookup
        await asyncio.sleep(0.01)

    assert finished == []
