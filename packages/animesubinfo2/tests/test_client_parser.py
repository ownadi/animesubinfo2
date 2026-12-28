"""The client reads file names with the parser it was given."""

import io
import zipfile

import httpx
import pytest

from animesubinfo2 import (
    AnimeSubInfo,
    AnitopyParser,
    SubtitleFile,
    VideoFile,
    extract_best,
    get_parser,
    select_file,
)
from fakesite import FakeSite, anime_html, search_html, subtitle_html

YURU_CAMP = "Yuru Camp 2021 S02E01-[1080p][BDRIP][x265.OPUS].mkv"
SUB = "/anime/show-tv/napisy/odc-5-a"


class Recording:
    """Delegates to a real parser and remembers what it was asked to read."""

    def __init__(self) -> None:
        self.seen: list[str] = []

    def parse(self, filename: str) -> VideoFile:
        self.seen.append(filename)
        return get_parser("anitomy-ng").parse(filename)


def test_unknown_parser_name_is_rejected_up_front():
    with pytest.raises(ValueError, match="Unknown file name parser"):
        AnimeSubInfo(filename_parser="guessit")


async def test_parser_is_exposed(site: FakeSite):
    async with site.client(filename_parser="anitopy") as client:
        assert isinstance(client.filename_parser, AnitopyParser)


@pytest.mark.parametrize(
    ("parser", "query"),
    [("anitomy-ng", "Yuru Camp"), ("anitopy", "Yuru Camp 2021")],
)
async def test_named_parser_decides_what_is_searched_for(site: FakeSite, parser: str, query: str):
    site.add(f"/szukaj?q={query}", search_html([]))

    async with site.client(filename_parser=parser) as client:
        assert await client.find_matches(YURU_CAMP) == []

    assert site.requests == [f"/szukaj?q={query}"]


async def test_own_parser_reads_the_video_name(site: FakeSite):
    class Fixed:
        def parse(self, filename: str) -> VideoFile:
            return VideoFile(title="Show", episode=1, name=filename)

    site.add("/szukaj?q=Show", search_html([("show-tv", "Show")]))
    site.add(
        "/anime/show-tv?odcinek=1",
        anime_html("show-tv", "Show", [("odc-1-a", "Odcinek 1", "A", "01.01.2024")]),
    )
    site.add("/anime/show-tv/napisy/odc-1-a", subtitle_html("show-tv", "odc-1-a", "Show"))

    async with site.client(filename_parser=Fixed()) as client:
        best = await client.find_best("a name no parser would understand")

    assert best is not None
    assert best.subtitle.id == "show-tv/odc-1-a"


async def test_subtitle_file_names_go_through_the_same_parser(site: FakeSite):
    files = [(2, "[GroupB] Show - 05 [720p].ass"), (3, "[GroupA] Show - 05 [1080p].ass")]
    site.add(SUB, subtitle_html("show-tv", "odc-5-a", "Show", files=files))
    site.add(
        f"{SUB}/pobierz/3",
        httpx.Response(
            200,
            content=b"GroupA 1080p",
            headers={"content-disposition": 'attachment; filename="[GroupA] Show - 05 [1080p].ass"'},
        ),
    )
    parser = Recording()

    async with site.client(filename_parser=parser) as client:
        content = await client.download_best_file(
            "show-tv/odc-5-a", "[GroupA] Show - 05 [1080p].mkv"
        )

    assert content.content == b"GroupA 1080p"
    assert parser.seen == ["[GroupA] Show - 05 [1080p].mkv", *(name for _, name in files)]


def test_select_file_and_extract_best_take_a_parser():
    parser = Recording()
    names = ["Show - 04.ass", "Show - 05.ass"]

    chosen = select_file(
        VideoFile("Show", episode=5),
        [SubtitleFile(number, name) for number, name in enumerate(names)],
        parser=parser,
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name in names:
            bundle.writestr(f"subs/{name}", name.encode())
    extracted = extract_best(buffer.getvalue(), "Show - 05.mkv", parser=parser)

    assert chosen.filename == extracted.filename == "Show - 05.ass"
    assert parser.seen == [*names, "Show - 05.mkv", *names]
