"""The add-on's logic on its own."""

from pathlib import Path

import pytest

from animesubinfo2 import Rating, SubtitleContent, VideoFile
from animesubinfo2_kodi import service

NOTHING = VideoFile(title="")
FILE = "[SubsPlease] Platinum End - 05 [1080p].mkv"


@pytest.mark.parametrize(
    ("path", "name"),
    [
        (f"/anime/{FILE}", FILE),
        (f"C:\\Anime\\{FILE}", FILE),
        (f"smb://nas/anime/{FILE}", FILE),
        ("smb://nas/anime/100%25 Title - 01.mkv", "100%25 Title - 01.mkv"),
        ("https://host/a/Platinum%20End%20-%2005.mkv?token=a/b|User-Agent=x", "Platinum End - 05.mkv"),
        ("stack:///films/Eva cd1.avi , /films/Eva cd2.avi", "Eva cd1.avi"),
        ("plugin://plugin.video.example/?play=12", ""),
        ("", ""),
    ],
)
def test_file_name(path: str, name: str):
    assert service.file_name(path) == name


def test_the_file_name_comes_before_the_library():
    library = VideoFile(title="Platinum End TV", season=1, episode=5)

    by_name, by_library = service.candidates(FILE, library)

    assert (by_name.title, by_name.season, by_name.episode) == ("Platinum End", None, 5)
    assert (by_library.title, by_library.season, by_library.episode) == ("Platinum End TV", 1, 5)
    assert by_library.release_groups == ("SubsPlease",)


def test_nothing_to_search_for():
    assert service.candidates("", NOTHING) == []


def test_a_typed_title_keeps_the_playing_episode_and_release():
    first, second = service.candidates(FILE, NOTHING, "Bakuman")

    assert (first.title, first.episode) == ("Bakuman", 5)
    assert first.release_groups == ("SubsPlease",)
    # Failing that, the title may be a film's.
    assert (second.title, second.episode) == ("Bakuman", None)


def test_a_typed_episode_wins():
    (video,) = service.candidates(FILE, NOTHING, "Bakuman - 12")

    assert (video.title, video.episode) == ("Bakuman", 12)


def test_video_survives_the_url():
    video = VideoFile.parse(FILE, service.PARSER)

    assert service.load_video(service.dump_video(video)) == video


@pytest.mark.parametrize(
    ("rating", "stars"),
    [(Rating(), 0), (Rating(good=3), 5), (Rating(bad=2), 1), (Rating(1, 1, 1), 3)],
)
def test_stars(rating: Rating, stars: int):
    assert service.stars(rating) == stars


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("Zażółć gęślą jaźń".encode("cp1250"), "Zażółć gęślą jaźń".encode()),
        ("Zażółć".encode(), "Zażółć".encode()),
        ("Zażółć".encode("utf-16"), "Zażółć".encode("utf-16")),
        (b"\x00\x00\x01\xba\xff", b"\x00\x00\x01\xba\xff"),
        (b"\xb9\x81", b"\xb9\x81"),  # not cp1250 either
    ],
)
def test_to_utf8(content: bytes, expected: bytes):
    assert service.to_utf8(content) == expected


def test_save_uses_only_the_extension(tmp_path: Path):
    path = service.save(SubtitleContent("../../Zły.ASS", b"text"), tmp_path / "new")

    assert path == tmp_path / "new" / "subtitle.ass"
    assert path.read_bytes() == b"text"
