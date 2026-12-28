"""Scoring a subtitle against a video file.

These are the fitness cases of the old animesubinfo library, restated for the ordered
`MatchScore` that replaced the bit-packed integer.
"""

from datetime import datetime, timezone
from typing import Any

from animesubinfo2 import (
    AnimeType,
    AnitopyParser,
    MatchScore,
    Subtitle,
    SubtitleFile,
    VideoFile,
    score_subtitle,
)


def subtitle(
    *,
    episode: int | None = 1,
    to_episode: int | None = None,
    title: str = "Kimetsu no Yaiba",
    alt_titles: tuple[str, ...] = ("Demon Slayer", "Pogromca demonów"),
    description: str = "",
    year: int = 2019,
    anime_type: AnimeType = AnimeType.UNKNOWN,
    files: tuple[SubtitleFile, ...] = (),
) -> Subtitle:
    return Subtitle(
        anime_slug="kimetsu-no-yaiba-tv",
        slug="odc-1-author",
        anime_title=title,
        anime_alt_titles=alt_titles,
        anime_type=anime_type,
        episode=episode,
        to_episode=to_episode,
        author="author",
        added_by="uploader",
        added_at=datetime(year, 1, 1, tzinfo=timezone.utc),
        files=files,
        description=description,
    )


def video(**parsed: Any) -> VideoFile:
    """A video described by anitopy-style keys."""
    parsed.setdefault("anime_title", "Kimetsu no Yaiba")
    parsed.setdefault("episode_number", "1")
    return AnitopyParser.from_dict(parsed)


def score(sub: Subtitle, target: VideoFile) -> MatchScore:
    result = score_subtitle(target, sub)
    assert result is not None
    return result


class TestHardRequirements:
    def test_episode_mismatch_is_incompatible(self):
        assert score_subtitle(video(episode_number="3"), subtitle(episode=5)) is None

    def test_episode_below_range_is_incompatible(self):
        sub = subtitle(episode=10, to_episode=15)
        assert score_subtitle(video(episode_number="9"), sub) is None

    def test_episode_above_range_is_incompatible(self):
        sub = subtitle(episode=10, to_episode=15)
        assert score_subtitle(video(episode_number="16"), sub) is None

    def test_title_below_threshold_is_incompatible(self):
        assert score_subtitle(video(anime_title="Attack on Titan"), subtitle()) is None

    def test_empty_title_is_incompatible(self):
        assert score_subtitle(video(anime_title=""), subtitle()) is None

    def test_file_without_episode_does_not_fit_an_episode(self):
        target = VideoFile(title="Kimetsu no Yaiba")
        assert score_subtitle(target, subtitle(episode=1)) is None

    def test_file_without_episode_fits_an_unnumbered_subtitle(self):
        target = VideoFile(title="Kimetsu no Yaiba")
        assert score_subtitle(target, subtitle(episode=None)) is not None

    def test_file_without_episode_fits_the_only_episode_of_a_film(self):
        target = VideoFile(title="Kimetsu no Yaiba")
        film = subtitle(episode=1, anime_type=AnimeType.MOVIE)
        assert score_subtitle(target, film) is not None

    def test_unnumbered_subtitle_does_not_fit_an_episode_file(self):
        assert score_subtitle(video(episode_number="1"), subtitle(episode=None)) is None

    def test_unparseable_episode_is_treated_as_missing(self):
        target = video(episode_number="not_a_number")
        assert target.episode is None
        assert score_subtitle(target, subtitle(episode=1)) is None


class TestEpisodeRanges:
    def test_lower_boundary(self):
        sub = subtitle(episode=5, to_episode=10)
        assert score_subtitle(video(episode_number="5"), sub) is not None

    def test_upper_boundary(self):
        sub = subtitle(episode=5, to_episode=10)
        assert score_subtitle(video(episode_number="10"), sub) is not None

    def test_middle(self):
        sub = subtitle(episode=5, to_episode=10)
        assert score_subtitle(video(episode_number="07"), sub) is not None


class TestTitle:
    def test_exact_main_title(self):
        assert score(subtitle(), video()).title == 100

    def test_exact_alternative_titles(self):
        assert score(subtitle(), video(anime_title="Demon Slayer")).title == 100
        assert score(subtitle(), video(anime_title="Pogromca demonów")).title == 100

    def test_best_of_all_titles_counts(self):
        sub = subtitle(
            title="Completely Different Title",
            alt_titles=("Demon Slayer", "Another Different Title"),
        )
        assert score(sub, video(anime_title="Demon Slayer")).title == 100

    def test_partial_match_scores_proportionally(self):
        sub = subtitle(title="Kimetsu no Yaiba Season 2", alt_titles=())
        assert 60 <= score(sub, video()).title < 100

    def test_case_insensitive(self):
        assert score(subtitle(), video(anime_title="KIMETSU NO YAIBA")).title == 100

    def test_season_in_file_matches_seasoned_title(self):
        sub = subtitle(title="Kimetsu no Yaiba Season 2", alt_titles=())
        assert score(sub, video(anime_season="2")).title == 100

    def test_no_titles_is_incompatible(self):
        sub = subtitle(title="", alt_titles=())
        assert score_subtitle(video(), sub) is None

    def test_custom_threshold(self):
        sub = subtitle(title="Kimetsu no Yaiba Season 2", alt_titles=())
        assert score_subtitle(video(), sub, title_threshold=0.95) is None


class TestFileTier:
    """Checksum, file name and source: evidence of the exact release."""

    def test_nothing_mentioned(self):
        target = video(file_checksum="ABCD1234", file_name="some_file.mkv", source="BluRay")
        assert score(subtitle(description="Generic description"), target).file == 0

    def test_checksum(self):
        sub = subtitle(description="File checksum: ABCD1234")
        assert score(sub, video(file_checksum="ABCD1234")).file == 1

    def test_file_name(self):
        sub = subtitle(description="For file: anime_episode_01_x264")
        target = video(
            file_name="anime_episode_01_x264.mkv", file_extension="mkv", video_term="x265"
        )
        assert score(sub, target).file == 1

    def test_file_name_that_names_no_release_proves_nothing(self):
        # Every subtitle for the episode is called this.
        sub = subtitle(files=(SubtitleFile(1, "Kimetsu no Yaiba - 01.ass"),))
        target = VideoFile.parse("Kimetsu no Yaiba - 01.mkv")
        assert score(sub, target).file == 0

    def test_source(self):
        sub = subtitle(description="Source: BluRay")
        assert score(sub, video(source="BluRay")).file == 1

    def test_two_of_three(self):
        sub = subtitle(description="BluRay ABCD1234")
        assert score(sub, video(file_checksum="ABCD1234", source="BluRay")).file == 2

    def test_all_three(self):
        sub = subtitle(description="BluRay my_anime_file ABCD1234")
        target = video(
            file_checksum="ABCD1234",
            file_name="my_anime_file.mkv",
            file_extension="mkv",
            source="BluRay",
        )
        assert score(sub, target).file == 3

    def test_any_of_several_checksums(self):
        sub = subtitle(description="ABCD1234")
        target = video(file_checksum=["FFFF0000", "ABCD1234", "12345678"])
        assert score(sub, target).file == 1

    def test_checksum_in_a_subtitle_file_name(self):
        sub = subtitle(
            files=(SubtitleFile(1, "[Hauu~].Show.01v2.(H264.Vorbis)[FFA224FE].ass"),)
        )
        assert score(sub, video(file_checksum="FFA224FE")).file == 1

    def test_short_source_must_start_a_word(self):
        # "BD" inside an unrelated word is not a Blu-ray mention.
        assert score(subtitle(description="Napisy od subdivision"), video(source="BD")).file == 0
        assert score(subtitle(description="Synchro do BDRip"), video(source="BD")).file == 1

    def test_empty_description(self):
        target = video(file_checksum="ABCD1234", source="BluRay")
        assert score(subtitle(description=""), target) == MatchScore(title=100)


class TestGroupTier:
    def test_not_mentioned(self):
        sub = subtitle(description="Generic description")
        assert score(sub, video(release_group="SubsPlease")).group == 0

    def test_mentioned_in_description(self):
        sub = subtitle(description="Release by SubsPlease")
        assert score(sub, video(release_group="SubsPlease")).group == 1

    def test_any_of_several_groups(self):
        sub = subtitle(description="By Erai-raws")
        target = video(release_group=["SubsPlease", "Erai-raws", "HorribleSubs"])
        assert score(sub, target).group == 1

    def test_declared_release_of_a_file(self):
        sub = subtitle(files=(SubtitleFile(1, "show - 01.ass", release="Erai-raws 1080p"),))
        target = video(release_group="Erai-raws", video_resolution="1080p")
        result = score(sub, target)
        assert (result.group, result.details) == (1, 1)

    def test_punctuation_is_ignored(self):
        sub = subtitle(description="Release: SubsPlease!!!")
        assert score(sub, video(release_group="SubsPlease")).group == 1

    def test_case_and_whitespace_are_ignored(self):
        sub = subtitle(description="  SUBSPLEASE  ")
        assert score(sub, video(release_group="subsplease")).group == 1


class TestDetailsTier:
    def test_nothing_agrees(self):
        target = video(
            anime_year="2019",
            anime_season="2",
            anime_type="TV",
            video_term="H264",
            video_resolution="1080p",
            audio_term="AAC",
        )
        assert score(subtitle(description="Generic description", year=2020), target).details == 0

    def test_year_of_upload(self):
        assert score(subtitle(year=2019), video(anime_year="2019")).details == 1

    def test_year_in_title(self):
        sub = subtitle(title="Kimetsu no Yaiba (2019)", alt_titles=("Kimetsu no Yaiba",), year=2020)
        assert score(sub, video(anime_year="2019")).details == 1

    def test_season(self):
        sub = subtitle(description="Season 2", alt_titles=("Kimetsu no Yaiba 2",))
        result = score(sub, video(anime_season="2"))
        assert result.details == 1

    def test_season_is_not_any_stray_digit(self):
        sub = subtitle(description="1080p x264 2 pliki", alt_titles=("Kimetsu no Yaiba 2",))
        # Only the numbered title counts, not the digits in the description.
        assert score(sub, video(anime_season="2")).details == 1
        plain = subtitle(description="1080p x264 2 pliki", alt_titles=("Kimetsu no Yaiba S2",))
        assert score(plain, video(anime_season="2")).details == 1
        unrelated = subtitle(
            title="Kimetsu no Yaiba Season 3", alt_titles=("Kimetsu no Yaiba 2",)
        )
        assert score(unrelated, video(anime_season="2")).details == 1

    def test_type_in_description(self):
        assert score(subtitle(description="TV series"), video(anime_type="TV")).details == 1

    def test_type_of_the_anime(self):
        film = subtitle(anime_type=AnimeType.MOVIE, episode=None)
        target = VideoFile(title="Kimetsu no Yaiba", types=("Movie",))
        assert score(film, target).details == 1

    def test_video_term(self):
        assert score(subtitle(description="H264 encoded"), video(video_term="H264")).details == 1

    def test_any_of_several_video_terms(self):
        target = video(video_term=["H264", "H265", "x264"])
        assert score(subtitle(description="H265"), target).details == 1

    def test_resolution(self):
        sub = subtitle(description="1080p quality")
        assert score(sub, video(video_resolution="1080p")).details == 1

    def test_audio_term(self):
        assert score(subtitle(description="AAC audio"), video(audio_term="AAC")).details == 1

    def test_three_agreements(self):
        target = video(anime_year="2019", video_resolution="1080p", audio_term="AAC")
        assert score(subtitle(description="1080p AAC", year=2019), target).details == 3

    def test_all_six_agreements(self):
        sub = subtitle(description="2019 Season 2 TV H264 1080p AAC", year=2019)
        target = video(
            anime_title="Kimetsu no Yaiba",
            anime_year="2019",
            anime_season="2",
            anime_type="TV",
            video_term="H264",
            video_resolution="1080p",
            audio_term="AAC",
        )
        sub_with_season = subtitle(
            description=sub.description, year=2019, alt_titles=("Kimetsu no Yaiba Season 2",)
        )
        assert score(sub_with_season, target).details == 6


class TestOrdering:
    def test_maximum_score(self):
        sub = subtitle(
            alt_titles=("Kimetsu no Yaiba Season 2",),
            description="BluRay my_file ABCD1234 SubsPlease 2019 TV H264 1080p AAC",
            year=2019,
        )
        target = video(
            file_checksum="ABCD1234",
            file_name="my_file.mkv",
            file_extension="mkv",
            source="BluRay",
            release_group="SubsPlease",
            anime_year="2019",
            anime_season="2",
            anime_type="TV",
            video_term="H264",
            video_resolution="1080p",
            audio_term="AAC",
        )
        assert score(sub, target) == MatchScore(title=100, file=3, group=1, details=6)

    def test_better_title_beats_any_lower_tier_evidence(self):
        exact = subtitle(description="")
        loose = subtitle(
            title="Kimetsu no Yaiba Movie Train",
            alt_titles=(),
            description="BluRay ABCD SubsPlease TV H264 1080p AAC",
        )
        target = video(
            file_checksum="ABCD",
            source="BluRay",
            release_group="SubsPlease",
            anime_type="TV",
            video_term="H264",
            video_resolution="1080p",
            audio_term="AAC",
        )
        assert 60 <= score(loose, target).title < 100
        assert score(loose, target).file == 2
        assert score(exact, target) > score(loose, target)

    def test_title_score_can_be_supplied_by_the_caller(self):
        unrelated = subtitle(title="Demon Slayer", alt_titles=())
        assert score_subtitle(video(), unrelated) is None
        assert score_subtitle(video(), unrelated, title_score=90) == MatchScore(title=90)

    def test_tiers_do_not_leak_into_each_other(self):
        with_source = score(
            subtitle(description="BluRay 1080p AAC"),
            video(source="BluRay", video_resolution="1080p", audio_term="AAC"),
        )
        without_source = score(
            subtitle(description="1080p AAC"),
            video(video_resolution="1080p", audio_term="AAC"),
        )
        assert with_source.details == without_source.details == 2
        assert with_source.file > without_source.file

    def test_higher_tiers_outrank_lower_ones(self):
        baseline = score(subtitle(), video())
        details = score(subtitle(description="1080p"), video(video_resolution="1080p"))
        group = score(subtitle(description="SubsPlease"), video(release_group="SubsPlease"))
        file = score(subtitle(description="BluRay"), video(source="BluRay"))

        assert file > group > details > baseline


def test_filename_string_is_scored_like_its_parsed_form():
    sub = subtitle(description="ABCD1234 SubsPlease 1080p")
    target = VideoFile.parse("[SubsPlease] Kimetsu no Yaiba - 01 (1080p) [ABCD1234].mkv")

    result = score(sub, target)

    assert result.file >= 1
    assert result.group == 1
    assert result.details >= 1
