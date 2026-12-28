"""Page parsers, run against pages captured from the live site."""

from datetime import date, datetime, timedelta, timezone

import pytest

from animesubinfo2 import AltTitle, AnimeType, ParseError, Rating, SubtitleFile
from animesubinfo2.parsers import AnimePageParser, FeedParser, SearchParser, SubtitlePageParser
from animesubinfo2.parsers._base import StreamParser
from fakesite import FIXTURES, anime_html, feed_xml, fixture, search_html, subtitle_html


def feed(parser: StreamParser | FeedParser, html: str, chunk_size: int | None = None) -> int:
    """Feed like the client does; returns how many characters were consumed."""
    size = chunk_size or len(html)
    consumed = 0
    for start in range(0, len(html), size):
        if parser.done:
            break
        parser.feed(html[start : start + size])
        consumed = min(start + size, len(html))
    if not parser.done:
        parser.close()
    return consumed


class TestSearch:
    def parse(self, name: str) -> SearchParser:
        parser = SearchParser()
        feed(parser, fixture(name))
        return parser

    def test_results(self):
        parser = self.parse("search_naruto")

        assert len(parser.results) == 30
        first = parser.results[0]
        assert (first.slug, first.title, first.type) == ("naruto-tv", "Naruto", AnimeType.TV)
        assert (first.subtitle_count, first.episode_count) == (803, 220)
        assert parser.last_page == 2

    def test_each_result_is_read_once(self):
        # Every anime appears as a card and again as a table row.
        slugs = [result.slug for result in self.parse("search_naruto").results]

        assert len(slugs) == len(set(slugs))

    def test_result_without_cover_or_episode_count(self):
        boruto = self.parse("search_naruto").results[3]

        assert boruto.title == "Boruto Naruto Next Generations"
        assert boruto.type is AnimeType.TV
        assert boruto.episode_count is None

    def test_last_page_is_known_on_the_last_page(self):
        parser = self.parse("search_naruto_page2")

        assert len(parser.results) == 8
        assert parser.last_page == 2

    def test_matched_alternative_title(self):
        results = {result.slug: result for result in self.parse("search_yuru_camp").results}

        assert results["laid-back-camp-tv"].matched_title == "Yuru Camp"
        assert results["laid-back-camp-tv"].titles == ("Laid-Back Camp", "Yuru Camp")
        assert results["yuru-camp-season-2-tv"].matched_title is None
        assert results["laid-back-camp-season-3-ova-6903"].type is AnimeType.OVA

    def test_no_results(self):
        parser = self.parse("search_empty")

        assert parser.results == []
        assert parser.last_page == 1

    def test_catalogue_lists_alternative_titles_under_the_main_one(self):
        parser = self.parse("catalog_e")
        results = {result.matched_title: result for result in parser.results}

        entry = results["Ecchi na Onee-chan ni Shiboraretai"]
        assert entry.title == "I Want to be Squeezed by My Lewd Older Sister"
        assert entry.slug == "i-want-to-be-squeezed-by-my-lewd-older-sister-tv"
        assert parser.last_page == 6

    @pytest.mark.parametrize("chunk_size", [1, 7, 1000, 65536])
    def test_streaming_gives_the_same_results(self, chunk_size: int):
        html = fixture("search_yuru_camp")
        whole, chunked = SearchParser(), SearchParser()
        feed(whole, html)

        feed(chunked, html, chunk_size)

        assert chunked.results == whole.results

    def test_stops_at_the_end_of_the_main_content(self):
        html = fixture("search_naruto")
        parser = SearchParser()

        consumed = feed(parser, html, 4096)

        assert parser.done
        assert consumed < len(html)


class TestAnimePage:
    def parse(self, name: str, slug: str = "slug", page: int = 1):
        parser = AnimePageParser(slug, page=page)
        feed(parser, fixture(name), 8192)
        return parser.result()

    def test_anime(self):
        anime = self.parse("anime_higurashi_kai", "higurashi-no-naku-koro-ni-kai-tv").anime

        assert anime.slug == "higurashi-no-naku-koro-ni-kai-tv"
        assert anime.title == "Higurashi no Naku Koro ni Kai"
        assert anime.type is AnimeType.TV
        assert anime.alt_titles == (AltTitle("When They Cry - Higurashi 2", "Polski"),)
        assert anime.titles == ("Higurashi no Naku Koro ni Kai", "When They Cry - Higurashi 2")
        assert (anime.translated_episodes, anime.episode_count) == (24, 24)

    def test_listing(self):
        listing = self.parse("anime_higurashi_kai")

        assert (listing.total, listing.page, listing.last_page) == (36, 1, 2)
        assert len(listing.subtitles) == 20
        first = listing.subtitles[0]
        assert first.id == "higurashi-no-naku-koro-ni-kai-tv/odc-1-shizu"
        assert (first.episode, first.to_episode) == (1, None)
        assert first.author == "shizu"
        assert first.date == date(2008, 8, 3)
        assert first.downloads == 3482
        assert first.rating == Rating(good=2)
        assert first.release is None

    def test_last_page(self):
        listing = self.parse("anime_higurashi_kai_page2", page=2)

        assert (listing.page, listing.last_page) == (2, 2)
        assert len(listing.subtitles) == 16
        assert listing.subtitles[2].rating == Rating(good=1, bad=1)

    def test_episode_filter(self):
        listing = self.parse("anime_nge_episode5")

        assert listing.total == 8
        assert listing.last_page == 1
        assert {subtitle.episode for subtitle in listing.subtitles} == {5}
        assert listing.subtitles[0].author == "Leviathan, Basaka"

    def test_many_pages(self):
        assert self.parse("anime_nge").last_page == 8

    def test_film_with_specials(self):
        listing = self.parse("anime_evangelion_movie")

        assert listing.anime.type is AnimeType.MOVIE
        assert [alt.title for alt in listing.anime.alt_titles] == [
            "Evangelion Shin Gekijouban: Jo",
            "Evangelion: 1.11 You Are (Not) Alone",
        ]
        numbered, *specials = listing.subtitles
        assert numbered.episode == 1 and not numbered.is_special
        assert [special.slug for special in specials] == [
            "special-groozin",
            "special-koltom-2",
            "special-koltom",
        ]
        assert all(special.is_special for special in specials)

    def test_declared_release_and_unknown_episode_total(self):
        listing = self.parse("anime_kyoufu_collector")

        assert listing.subtitles[0].release == "Erai-raws 1080p"
        assert listing.subtitles[0].author == "Dudu_AniNeko"
        assert (listing.anime.translated_episodes, listing.anime.episode_count) == (9, 12)
        assert listing.anime.alt_titles[1] == AltTitle("恐怖コレクター", "Japoński (日本語)")

    def test_covers(self):
        entry = self.parse("anime_nge_episode5").subtitles[0]

        assert entry.covers(5)
        assert not entry.covers(6)

    def test_page_without_a_title_is_a_parse_error(self):
        parser = AnimePageParser("slug")
        feed(parser, "<html><body><main><p>Coś poszło nie tak</p></main></body></html>")

        with pytest.raises(ParseError):
            parser.result()


class TestSubtitlePage:
    def parse(self, name: str, ref: tuple[str, str] = ("anime", "sub")):
        parser = SubtitlePageParser(*ref)
        feed(parser, fixture(name), 8192)
        return parser.result()

    def test_details(self):
        subtitle = self.parse(
            "subtitle_higurashi_kai_shizu", ("higurashi-no-naku-koro-ni-kai-tv", "odc-1-shizu")
        )

        assert subtitle.id == "higurashi-no-naku-koro-ni-kai-tv/odc-1-shizu"
        assert subtitle.anime_title == "Higurashi no Naku Koro ni Kai"
        assert subtitle.anime_alt_titles == ("When They Cry - Higurashi 2",)
        assert subtitle.anime_type is AnimeType.TV
        assert (subtitle.episode, subtitle.to_episode) == (1, None)
        assert subtitle.author == "shizu"
        assert subtitle.added_by == "Naraku_no_Hana"
        assert subtitle.added_at == datetime(
            2008, 8, 3, 21, 44, 21, tzinfo=timezone(timedelta(hours=2))
        )
        assert subtitle.updated_at is None
        assert subtitle.date == date(2008, 8, 3)
        assert subtitle.downloads == 3482
        assert subtitle.rating == Rating(good=2)
        assert subtitle.comment_count == 5

    def test_files(self):
        subtitle = self.parse("subtitle_higurashi_kai_shizu")
        name = "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE]"

        assert subtitle.files == (
            SubtitleFile(22436, "Czytaj to!!!.txt", "TMPlayer", "618 B"),
            SubtitleFile(22437, f"{name}.ass", "Advanced SSA", "57 KB", release="Hauu~"),
            SubtitleFile(22438, f"{name}.txt", "MicroDVD", "19 KB", release="Hauu~"),
        )
        assert subtitle.files[1].extension == ".ass"

    def test_description_keeps_lines_and_link_text(self):
        subtitle = self.parse("subtitle_black_clover_frixysubs")
        lines = subtitle.description.splitlines()

        assert lines[1] == "Tłumaczenie: Burn Wolfdog"
        assert "Synchro: [ToonsHub]" in lines
        assert "Czcionki: https://tinyurl.com/3awpmpcf" in lines
        assert subtitle.rating == Rating()
        assert subtitle.files == (
            SubtitleFile(116982, "Black Clover - 182.ass", "Advanced SSA", "287 KB"),
        )

    def test_description_decodes_entities(self):
        description = self.parse("subtitle_higurashi_kai_shizu").description

        assert "Typesetting: ~Tymek & Rein~" in description
        assert 'znajdujące się w pliku "Czytaj to."' in description

    def test_updated_subtitle_without_uploader(self):
        subtitle = self.parse("subtitle_kyoufu_collector")

        assert subtitle.added_by is None
        assert subtitle.updated_at is not None
        assert subtitle.date == date(2026, 12, 22)
        assert subtitle.anime_alt_titles == ("Horror Collector", "恐怖コレクター")
        assert subtitle.files[0].release == "Erai-raws 1080p"
        assert subtitle.files[0].filename == "[Ani-Neko] Kyoufu Collector - 01.ass"
        assert subtitle.files[0].size == "13 MB"

    def test_special(self):
        subtitle = self.parse("subtitle_evangelion_movie_special")

        assert subtitle.is_special
        assert subtitle.anime_type is AnimeType.MOVIE
        assert subtitle.rating == Rating(good=3)
        assert len(subtitle.files) == 2

    def test_rating_with_mixed_votes(self):
        assert self.parse("subtitle_higurashi_kai_lb333").rating == Rating(good=8)

    def test_stops_at_the_comments(self):
        html = fixture("subtitle_higurashi_kai_shizu")
        parser = SubtitlePageParser("anime", "sub")

        consumed = feed(parser, html, 64)

        assert parser.done
        # Comments and everything after them are never parsed.
        assert consumed < html.index("smoqqq")

    @pytest.mark.parametrize("chunk_size", [1, 13, 4096])
    def test_streaming_gives_the_same_result(self, chunk_size: int):
        html = fixture("subtitle_evangelion_movie_koltom")
        whole, chunked = SubtitlePageParser("a", "s"), SubtitlePageParser("a", "s")
        feed(whole, html)

        feed(chunked, html, chunk_size)

        assert chunked.result() == whole.result()

    def test_page_without_an_upload_date_is_a_parse_error(self):
        parser = SubtitlePageParser("a", "s")
        feed(parser, "<main><h1><a href='/anime/a'>Tytuł</a></h1></main>")

        with pytest.raises(ParseError):
            parser.result()


class TestRobustness:
    def test_unclosed_inner_tags_do_not_swallow_the_page(self):
        html = (
            "<main><h1>Tytuł <span>bez końca</h1>"
            "<dl><div><dt>Typ</dt><dd><b>Film</dd></div></dl>"
            "<h2>Napisy (1)</h2></main>"
        )
        parser = AnimePageParser("slug")
        feed(parser, html)
        listing = parser.result()

        assert listing.anime.title == "Tytuł bez końca"
        assert listing.anime.type is AnimeType.MOVIE
        assert listing.total == 1

    def test_content_outside_main_is_ignored(self):
        html = (
            '<body><header><a href="/anime/menu" wire:key="entry-0-main"><h2>Menu</h2></a></header>'
            '<main><a href="/anime/real" wire:key="entry-1-main"><h2>Real</h2></a></main>'
            '<footer><a href="/anime/footer" wire:key="entry-2-main"><h2>Footer</h2></a></footer>'
        )
        parser = SearchParser()
        feed(parser, html)

        assert [result.slug for result in parser.results] == ["real"]


class TestBuilders:
    """The synthetic pages used by the client tests parse like real ones."""

    def test_search(self):
        parser = SearchParser()
        feed(parser, search_html([("a-tv", "A"), ("b-tv", "B", "Bee")], current=1, last=3))

        assert [(r.slug, r.title, r.matched_title) for r in parser.results] == [
            ("a-tv", "A", None),
            ("b-tv", "B", "Bee"),
        ]
        assert parser.last_page == 3

    def test_anime(self):
        html = anime_html(
            "a-tv",
            "A",
            [("odc-1-x", "Odcinek 1", "X", "01.02.2024"), ("special-y", "Special", "Y", "03.02.2024", "BD")],
            alt_titles=["Ei"],
            last=2,
        )
        parser = AnimePageParser("a-tv")
        feed(parser, html)
        listing = parser.result()

        assert listing.anime.titles == ("A", "Ei")
        assert listing.last_page == 2
        assert [(s.slug, s.episode, s.author, s.release) for s in listing.subtitles] == [
            ("odc-1-x", 1, "X", None),
            ("special-y", None, "Y", "BD"),
        ]

    def test_subtitle(self):
        html = subtitle_html(
            "a-tv",
            "odc-1-x",
            "A",
            alt_titles=["Ei"],
            files=[(5, "A - 01.ass", "SubsPlease")],
            description="Synchro: SubsPlease",
            updated="2024-06-01T10:00:00+02:00",
        )
        parser = SubtitlePageParser("a-tv", "odc-1-x")
        feed(parser, html)
        subtitle = parser.result()

        assert subtitle.anime_titles == ("A", "Ei")
        assert subtitle.files == (SubtitleFile(5, "A - 01.ass", "Advanced SSA", "10 KB", "SubsPlease"),)
        assert subtitle.description == "Synchro: SubsPlease"
        assert subtitle.date == date(2024, 6, 1)


class TestFeed:
    REAL = (FIXTURES / "feed.xml").read_text(encoding="utf-8")

    def fingerprint(self, document: str, chunk_size: int | None = None) -> str:
        parser = FeedParser()
        feed(parser, document, chunk_size)
        return parser.fingerprint()

    def test_real_feed(self):
        fingerprint = self.fingerprint(self.REAL)

        assert len(fingerprint) == 12
        assert fingerprint == self.fingerprint(self.REAL, chunk_size=7)

    def test_stops_after_the_first_item(self):
        parser = FeedParser()

        consumed = feed(parser, self.REAL, chunk_size=64)

        assert parser.done
        assert consumed < self.REAL.index("</item>") + 64 + len("</item>")

    def test_changes_with_the_newest_entry_only(self):
        def of(*guids: str) -> str:
            return self.fingerprint(feed_xml(*guids).text)

        assert of("a", "b", "c") == of("a", "b") == of("a", "x", "y", "z")
        assert of("a", "b") != of("b", "a")
        assert of("a") != of("new", "a")

    def test_an_update_of_the_same_subtitle_is_a_change(self):
        """The site appends the update time to the id of an entry."""
        updated = self.REAL.replace("#1798232772<", "#1798239999<", 1)

        assert updated != self.REAL
        assert self.fingerprint(updated) != self.fingerprint(self.REAL)

    def test_feed_without_entries(self):
        empty = feed_xml().text

        assert self.fingerprint(empty) == self.fingerprint(empty)
        assert self.fingerprint(empty) != self.fingerprint(feed_xml("a").text)

    @pytest.mark.parametrize(
        "document",
        [" ", "<html><body><main><h1>Przerwa techniczna</h1></main></body></html>"],
    )
    def test_not_a_feed(self, document: str):
        parser = FeedParser()
        feed(parser, document)

        with pytest.raises(ParseError, match="feed"):
            parser.fingerprint()
