"""Choosing the right file of a subtitle (or member of an archive).

The cases come from the old animesubinfo `download_and_extract_subtitle` tests. They run
twice: against plain file lists, which is what subtitle pages now provide,
and against ZIP archives, which the site still sends for multi-file
subtitles.
"""

import io
import zipfile

import pytest

from animesubinfo2 import (
    AnitopyParser,
    DownloadError,
    EmptyArchiveError,
    SubtitleFile,
    VideoFile,
    extract_best,
    score_file,
    select_file,
)

CODE_GEASS_CHECKSUMS = ["C492DB24", "BCFB4B0C", "CAC7BC65", "C1A515B8", "CECEA65E"]

# (video file, candidate names in order, expected choice)
CASES: dict[str, tuple[str, list[str], str]] = {
    "single file": (
        "Fumetsu no Anata e S3 - 03 [1080p].mkv",
        ["Fumetsu no Anata e S3 - 03.ass"],
        "Fumetsu no Anata e S3 - 03.ass",
    ),
    "single file is taken even when nothing matches": (
        "[ToonsHub] Black Clover S2 - 12 [1080p].mkv",
        ["Black Clover - 182.ass"],
        "Black Clover - 182.ass",
    ),
    "episode match": (
        "End of Evangelion - 26.mkv",
        ["End of Evangelion - 25.srt", "End of Evangelion - 26.srt"],
        "End of Evangelion - 26.srt",
    ),
    "pack with many episodes": (
        "[SubGroup] GTO - 05 [1080p].mkv",
        [f"GTO - {episode:02d} [DVDRip 768x576 x264 AC3].ass" for episode in range(1, 11)],
        "GTO - 05 [DVDRip 768x576 x264 AC3].ass",
    ),
    "readme and wrong episode are passed over": (
        "Attack on Titan - 12.mkv",
        ["Attack on Titan - 12.ass", "Attack on Titan - 11.ass", "README.txt"],
        "Attack on Titan - 12.ass",
    ),
    "release group": (
        "[GroupA] Anime Title - 01 [1080p].mkv",
        ["[GroupA] Anime Title - 01 [1080p].ass", "[GroupB] Anime Title - 01 [720p].ass"],
        "[GroupA] Anime Title - 01 [1080p].ass",
    ),
    "movie without episode number": (
        "[SubGroup] Your Name [1080p BluRay].mkv",
        ["Your Name [1080p].srt"],
        "Your Name [1080p].srt",
    ),
    "no matching episode falls back to the first file": (
        "Anime - 10.mkv",
        [f"Anime - {episode}.srt" for episode in range(1, 6)],
        "Anime - 1.srt",
    ),
    "episode numbers compare as numbers": (
        "Anime - 03.mkv",
        ["Anime - 1.srt", "Anime - 3.srt"],
        "Anime - 3.srt",
    ),
    "ass preferred over other formats": (
        "Anime - 01.mkv",
        ["Anime - 01.srt", "Anime - 01.sub", "Anime - 01.ass"],
        "Anime - 01.ass",
    ),
    "release details outrank the ass preference": (
        "[GroupA] Anime - 01 [1080p].mkv",
        ["[GroupB] Anime - 01 [720p].ass", "[GroupA] Anime - 01 [1080p].srt"],
        "[GroupA] Anime - 01 [1080p].srt",
    ),
    "resolution": (
        "Anime - 01 [1080p].mkv",
        ["Anime - 01 [720p].ass", "Anime - 01 [1080p].ass"],
        "Anime - 01 [1080p].ass",
    ),
    "checksum": (
        "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE].mkv",
        [
            "Czytaj to!!!.txt",
            "[Other] Higurashi no Naku Koro ni Kai - 01 [00000000].ass",
            "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE].ass",
            "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE].txt",
        ],
        "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE].ass",
    ),
    "a subtitle is preferred to a readme when no episode matches": (
        "[ToonsHub] Black Clover S2 - 12 [1080p].mkv",
        ["Czytaj to.txt", "Black Clover - 182.ass"],
        "Black Clover - 182.ass",
    ),
}


def files(names: list[str]) -> list[SubtitleFile]:
    return [SubtitleFile(id=index, filename=name) for index, name in enumerate(names, start=1)]


def archive(*members: tuple[str, bytes]) -> bytes:
    """A ZIP built in memory; names ending in "/" become directory entries."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as bundle:
        for name, content in members:
            bundle.writestr(name, content)
    return buffer.getvalue()


@pytest.mark.parametrize("case", CASES)
def test_select_file(case: str):
    video, names, expected = CASES[case]

    assert select_file(VideoFile.parse(video), files(names)).filename == expected


@pytest.mark.parametrize("case", CASES)
def test_extract_best_from_archive(case: str):
    video, names, expected = CASES[case]
    data = archive(*((name, name.encode()) for name in names))

    result = extract_best(data, video)

    assert result.filename == expected
    assert result.content == expected.encode()


def test_accepts_a_parsed_video():
    video = AnitopyParser.from_dict(
        {"anime_title": "Attack on Titan", "episode_number": "12", "video_resolution": "1080p"}
    )
    candidates = files(["Attack on Titan - 11.srt", "Attack on Titan - 12.srt"])

    assert select_file(video, candidates).filename == "Attack on Titan - 12.srt"


def test_declared_release_decides_between_identically_named_files():
    video = VideoFile.parse("[Erai-raws] Kyoufu Collector - 01 [1080p].mkv")
    candidates = [
        SubtitleFile(1, "[Ani-Neko] Kyoufu Collector - 01.ass", release="SubsPlease 720p"),
        SubtitleFile(2, "[Ani-Neko] Kyoufu Collector - 01.ass", release="Erai-raws 1080p"),
    ]

    assert select_file(video, candidates).id == 2


def test_score_orders_episode_before_everything_else():
    video = VideoFile.parse("[GroupA] Anime - 02 [1080p].mkv")

    right_episode = score_file(video, "Anime - 02.srt")
    right_release = score_file(video, "[GroupA] Anime - 01 [1080p].ass")

    assert right_episode > right_release


def test_no_files_to_choose_from():
    with pytest.raises(ValueError):
        select_file(VideoFile.parse("Anime - 01.mkv"), [])


class TestArchiveLayout:
    def test_episodes_grouped_in_directories(self):
        members: list[tuple[str, bytes]] = []
        for episode, checksum in enumerate(CODE_GEASS_CHECKSUMS, start=1):
            members.append((f"EP {episode:02d}/", b""))
            for extension in ("ass", "sub"):
                members.append(
                    (
                        (
                            f"EP {episode:02d}/[Anime-Shichi] Code Geass {episode:02d} "
                            f"(BD 1920x1080 x264 AAC) [{checksum}].{extension}"
                        ),
                        f"episode {episode} {extension}".encode(),
                    )
                )

        result = extract_best(
            archive(*members),
            "[Anime-Shichi] Code Geass 03 (BD 1920x1080 x264 AAC) [CAC7BC65].mkv",
        )

        # The directory prefix must not be read as the episode number, and
        # the .ass wins the tie against its .sub sibling.
        assert result.filename == (
            "[Anime-Shichi] Code Geass 03 (BD 1920x1080 x264 AAC) [CAC7BC65].ass"
        )
        assert result.content == b"episode 3 ass"

    def test_directory_entries_are_never_selected(self):
        data = archive(("EP 01/", b""), ("EP 01/Anime - 01.srt", b"episode 1"))

        result = extract_best(data, "Anime - 10.mkv")

        assert result.filename == "Anime - 01.srt"
        assert result.content == b"episode 1"

    def test_empty_archive(self):
        with pytest.raises(EmptyArchiveError):
            extract_best(archive(), "Anime - 01.mkv")

    def test_directory_only_archive(self):
        with pytest.raises(EmptyArchiveError):
            extract_best(archive(("EP 01/", b"")), "Anime - 01.mkv")

    def test_not_an_archive(self):
        with pytest.raises(DownloadError):
            extract_best(b"<html>not a zip</html>", "Anime - 01.mkv")
