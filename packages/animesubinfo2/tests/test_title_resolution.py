"""Matching a video's title against catalogue titles.

The old animesubinfo catalogue-parser cases, restated: the site's search now returns the
candidates, and these functions decide which candidate is the right anime.
"""

from animesubinfo2 import VideoFile
from animesubinfo2.matching import match_title, title_variants

ELF_PRINCESS_RANE = ("Elf Princess Rane", "Fairy Princess Ren", "Yousei Hime Ren")
YURU_CAMP = {
    "base": ("Laid-Back Camp", "Yuru Camp"),
    "season 2": ("Yuru Camp Season 2",),
    "season 3": ("Laid-Back Camp season 3", "Yuru Camp Season 3"),
    "movie": ("Laid-Back Camp The Movie", "Yuru Camp The Movie"),
}
BAKUMAN = {
    "first": ("Bakuman.",),
    "second": ("Bakuman. (2011)", "Bakuman. 2"),
    "third": ("Bakuman. (2012)", "Bakuman. 3"),
}


def match(video: VideoFile, titles: tuple[str | None, ...]):
    return match_title(title_variants(video), titles)


def best(video: VideoFile, catalogue: dict[str, tuple[str, ...]]) -> str:
    return max(catalogue, key=lambda key: (match(video, catalogue[key]).exact, match(video, catalogue[key]).ratio))


def test_main_title():
    assert match(VideoFile("Elf Princess Rane"), ELF_PRINCESS_RANE).exact


def test_alternative_titles():
    assert match(VideoFile("Fairy Princess Ren"), ELF_PRINCESS_RANE).exact
    assert match(VideoFile("Yousei Hime Ren"), ELF_PRINCESS_RANE).exact


def test_unrelated_title():
    assert match(VideoFile("Nonexistent Title"), ELF_PRINCESS_RANE).ratio < 0.6


def test_fuzzy_match_above_threshold():
    result = match(VideoFile("Elf Princess Ren"), ("Elf Princess Rane",))

    assert not result.exact
    assert result.ratio > 0.85


def test_fuzzy_match_below_threshold():
    assert match(VideoFile("Elf"), ELF_PRINCESS_RANE).ratio < 0.6


def test_missing_and_untranscribable_titles_are_skipped():
    assert match(VideoFile("Kyoufu Collector"), (None, "", "恐怖コレクター")).ratio == 0
    assert match(VideoFile(""), ("Anything",)).ratio == 0


def test_season_selects_the_matching_sequel():
    assert best(VideoFile("Yuru Camp", season=3), YURU_CAMP) == "season 3"
    assert best(VideoFile("Yuru Camp", season=2), YURU_CAMP) == "season 2"
    assert match(VideoFile("Yuru Camp", season=3), YURU_CAMP["season 3"]).exact


def test_season_is_not_satisfied_by_the_base_title():
    assert not match(VideoFile("Yuru Camp", season=3), YURU_CAMP["base"]).exact


def test_no_season_selects_the_base_title():
    assert best(VideoFile("Yuru Camp"), YURU_CAMP) == "base"
    assert match(VideoFile("Yuru Camp"), YURU_CAMP["base"]).exact


def test_first_season_is_found_under_the_base_title():
    assert match(VideoFile("Yuru Camp", season=1), YURU_CAMP["base"]).exact
    assert best(VideoFile("Yuru Camp", season=1), YURU_CAMP) == "base"


def test_season_spellings():
    video = VideoFile("Black Clover", season=2)

    for title in ("Black Clover 2", "Black Clover Season 2", "Black Clover 2nd Season", "Black Clover S2"):
        assert match(video, (title,)).exact, title


def test_movie_matches_fuzzily():
    result = match(VideoFile("Yuru Camp Movie"), YURU_CAMP["movie"])

    assert not result.exact
    assert result.ratio > 0.85
    assert best(VideoFile("Yuru Camp Movie"), YURU_CAMP) == "movie"


def test_trailing_punctuation_is_ignored():
    assert match(VideoFile("Bakuman"), BAKUMAN["first"]).exact
    assert best(VideoFile("Bakuman"), BAKUMAN) == "first"


def test_roman_numeral_sequel():
    assert match(VideoFile("Bakuman II"), BAKUMAN["second"]).exact
    assert best(VideoFile("Bakuman II"), BAKUMAN) == "second"


def test_year_selects_the_remake():
    catalogue = {"old": ("Hunter X Hunter (TV)",), "new": ("Hunter x Hunter (2011)",)}

    assert best(VideoFile("Hunter x Hunter", year=2011), catalogue) == "new"
    assert match(VideoFile("Hunter x Hunter", year=2011), catalogue["new"]).exact


def test_parsed_filenames_resolve_too():
    assert match(VideoFile.parse("Fumetsu no Anata e S3 - 03 [1080p].mkv"), ("Fumetsu no Anata e Season 3",)).exact
    assert match(
        VideoFile.parse("[Group] Evangelion Shin Gekijouban Jo [BD 1080p].mkv"),
        ("Evangelion: 1.0 You Are (Not) Alone", "Evangelion Shin Gekijouban: Jo"),
    ).exact
