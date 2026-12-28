"""Reading video file names, through each bundled parser adapter."""

import logging
import sys

import pytest

from animesubinfo2 import (
    AniparseParser,
    AnitomyNgParser,
    AnitopyParser,
    FilenameParser,
    VideoFile,
    available_parsers,
    get_parser,
)
from animesubinfo2.filename import _parser
from conftest import PARSERS


@pytest.fixture(params=PARSERS)
def parser(request: pytest.FixtureRequest) -> FilenameParser:
    return get_parser(request.param)


class TestEveryAdapter:
    """What the rest of the library relies on, whichever parser is in use."""

    def test_parses_release_details(self, parser: FilenameParser):
        video = parser.parse(
            "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE].mkv"
        )

        assert video.title == "Higurashi no Naku Koro ni Kai"
        assert video.episode == 1
        assert video.release_groups == ("Hauu~",)
        assert video.checksums == ("FFA224FE",)
        assert video.video_terms == ("H264",)
        assert video.audio_terms == ("Vorbis",)
        assert video.name == "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE]"

    def test_parses_season_and_year_as_numbers(self, parser: FilenameParser):
        assert parser.parse("Fumetsu no Anata e S3 - 03 [1080p].mkv").season == 3
        video = parser.parse("Hunter x Hunter (2011) - 148 [720p].mkv")
        assert (video.title, video.year, video.episode) == ("Hunter x Hunter", 2011, 148)

    def test_movie_has_no_episode(self, parser: FilenameParser):
        video = parser.parse("[Group] Evangelion Shin Gekijouban Jo [BD 1080p].mkv")

        assert video.title == "Evangelion Shin Gekijouban Jo"
        assert video.episode is None
        assert video.sources == ("BD",)

    def test_episode_range_uses_first_episode(self, parser: FilenameParser):
        assert parser.parse("[SubsPlease] Yuru Camp S2 - 01-02 (1080p).mkv").episode == 1

    @pytest.mark.parametrize(
        ("name", "resolution"),
        [
            ("[Group] Some Show - 01 [1080p].mkv", "1080p"),
            ("[Group] Some Show - 01 (BD 1920x1080 x264).mkv", "1920x1080"),
        ],
    )
    def test_resolution_is_spelled_as_in_the_name(
        self, parser: FilenameParser, name: str, resolution: str
    ):
        assert parser.parse(name).resolutions == (resolution,)

    @pytest.mark.parametrize("source", ["WEB-DL", "AMZN", "NF"])
    def test_recognises_streaming_sources(self, parser: FilenameParser, source: str):
        video = parser.parse(f"[Group] Some Show - 01 [1080p {source}].mkv")

        assert source in video.sources

    def test_name_without_details(self, parser: FilenameParser):
        video = parser.parse("random_file.mkv")

        assert video.title == "random file"
        assert video.episode is None
        assert video.name == "random_file"

    @pytest.mark.parametrize("name", ["", "   "])
    def test_empty_name(self, parser: FilenameParser, name: str):
        assert parser.parse(name) == VideoFile(title="")

    def test_satisfies_the_protocol(self, parser: FilenameParser):
        assert isinstance(parser, FilenameParser)


class TestAnitomyNg:
    def test_year_after_the_title_is_not_part_of_it(self):
        video = AnitomyNgParser().parse("Yuru Camp 2021 S02E01-[1080p][BDRIP][x265.OPUS].mkv")

        assert (video.title, video.year, video.season, video.episode) == ("Yuru Camp", 2021, 2, 1)
        assert video.sources == ("BDRIP",)
        assert video.audio_terms == ("OPUS",)

    def test_scene_style_name(self):
        video = AnitomyNgParser().parse("Show.Name.S01E05.1080p.WEB-DL.AAC2.0.H.264-GROUP.mkv")

        assert (video.title, video.season, video.episode) == ("Show Name", 1, 5)
        assert video.release_groups == ("GROUP",)
        assert video.sources == ("WEB-DL",)

    def test_type_keywords(self):
        assert AnitomyNgParser().parse("[Group] Evangelion Shin Gekijouban Jo.mkv").types == (
            "Gekijouban",
        )

    @pytest.mark.parametrize("source", ["CR", "Crunchyroll", "NETFLIX", "WEBDL", "WEB"])
    def test_more_streaming_sources(self, source: str):
        video = AnitomyNgParser().parse(f"[Group] Some Show - 01 [1080p {source}].mkv")

        assert video.sources == (source,)


class TestAnitopy:
    @pytest.mark.parametrize("source", ["CR", "Crunchyroll", "NETFLIX", "WEBDL"])
    def test_is_taught_the_streaming_sources(self, source: str):
        video = AnitopyParser().parse(f"[Group] Some Show - 01 [1080p {source}].mkv")

        assert video.sources == (source,)

    def test_type_keywords(self):
        assert AnitopyParser().parse("[Group] Evangelion Shin Gekijouban Jo.mkv").types == (
            "Gekijouban",
        )

    def test_a_name_anitopy_crashes_on_is_left_unparsed(self, caplog: pytest.LogCaptureFixture):
        with caplog.at_level(logging.WARNING, logger="animesubinfo2"):
            video = AnitopyParser().parse("episode.ass")

        assert video == VideoFile(title="", name="episode.ass")
        assert "anitopy could not parse 'episode.ass'" in caplog.text

    def test_from_dict_accepts_lists_and_strings(self):
        video = AnitopyParser.from_dict(
            {
                "anime_title": "Some Show",
                "episode_number": ["04", "05"],
                "anime_season": "S2",
                "release_group": ["A", "B"],
                "file_name": "Some Show - 04.mkv",
                "file_extension": "mkv",
            }
        )

        assert (video.episode, video.season) == (4, 2)
        assert video.release_groups == ("A", "B")
        assert video.name == "Some Show - 04"

    def test_from_dict_with_nothing_parsed(self):
        video = AnitopyParser.from_dict({})

        assert video.title == ""
        assert video.episode is None
        assert video.name is None


class TestAniparse:
    def test_half_episode_rounds_down_and_type_is_split_off(self):
        video = AniparseParser().parse("[Group] Fate Zero OVA3.5 [BD].mkv")

        assert (video.title, video.episode, video.types) == ("Fate Zero", 3, ("ova",))

    def test_interlaced_resolution(self):
        assert AniparseParser().parse("[G] Show - 05 [480i].mkv").resolutions == ("480i",)


class TestChoosingAParser:
    @pytest.fixture
    def fresh(self):
        """Forget resolved parsers before and after, so imports can be faked."""

        def forget() -> None:
            _parser._auto.cache_clear()  # pyright: ignore[reportPrivateUsage]
            _parser._bundled.cache_clear()  # pyright: ignore[reportPrivateUsage]

        forget()
        yield
        forget()

    def test_by_name(self):
        assert isinstance(get_parser("anitomy-ng"), AnitomyNgParser)
        assert isinstance(get_parser("anitopy"), AnitopyParser)
        assert isinstance(get_parser("aniparse"), AniparseParser)
        assert get_parser("anitopy") is get_parser("anitopy")

    def test_auto_prefers_anitomy_ng(self, fresh: None, monkeypatch: pytest.MonkeyPatch):
        monkeypatch.setattr(_parser, "AUTO_ORDER", PARSERS)

        assert isinstance(get_parser(), AnitomyNgParser)
        assert get_parser("auto") is get_parser(None)

    def test_auto_falls_back_to_what_is_installed(
        self, fresh: None, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(_parser, "AUTO_ORDER", PARSERS)
        monkeypatch.setitem(sys.modules, "anitomy_ng", None)

        assert isinstance(get_parser(), AnitopyParser)

    def test_auto_without_any_parser(self, fresh: None, monkeypatch: pytest.MonkeyPatch):
        for module in ("anitomy_ng", "anitopy", "aniparse"):
            monkeypatch.setitem(sys.modules, module, None)

        with pytest.raises(ImportError, match="No file name parser is installed"):
            get_parser()

    @pytest.mark.parametrize(
        ("name", "module", "hint"),
        [
            ("anitomy-ng", "anitomy_ng", "pip install anitomy-ng"),
            ("anitopy", "anitopy", r"pip install animesubinfo2\[anitopy\]"),
            ("aniparse", "aniparse", r"pip install animesubinfo2\[aniparse\]"),
        ],
    )
    def test_missing_parser_says_how_to_install_it(
        self, fresh: None, monkeypatch: pytest.MonkeyPatch, name: str, module: str, hint: str
    ):
        monkeypatch.setitem(sys.modules, module, None)

        with pytest.raises(ImportError, match=hint):
            get_parser(name)

    def test_unknown_name(self):
        with pytest.raises(ValueError, match="Unknown file name parser 'guessit'"):
            get_parser("guessit")

    def test_own_parser_is_used_as_is(self):
        class Fixed:
            def parse(self, filename: str) -> VideoFile:
                return VideoFile(title="Fixed", episode=7, name=filename)

        own = Fixed()

        assert get_parser(own) is own
        assert VideoFile.parse("whatever.mkv", own) == VideoFile("Fixed", 7, name="whatever.mkv")

    def test_video_file_parse_takes_a_parser_name(self):
        name = "Yuru Camp 2021 S02E01-[1080p][BDRIP][x265.OPUS].mkv"

        assert VideoFile.parse(name, "anitomy-ng").title == "Yuru Camp"
        assert VideoFile.parse(name, "anitopy").title == "Yuru Camp 2021"

    def test_available_parsers_lists_installed_ones_best_first(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        monkeypatch.setattr(_parser, "AUTO_ORDER", PARSERS)

        assert available_parsers() == ("anitomy-ng", "anitopy", "aniparse")
