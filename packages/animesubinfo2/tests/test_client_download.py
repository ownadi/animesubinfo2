"""Downloading subtitles."""

import io
import zipfile

import httpx
import pytest

from animesubinfo2 import (
    Download,
    DownloadError,
    NotFoundError,
    RateLimitedError,
    Subtitle,
    SubtitleContent,
)
from fakesite import FakeSite, subtitle_html

SUB = "/anime/show-tv/napisy/odc-5-a"


def file_response(content: bytes, filename: str, content_type: str = "application/octet-stream") -> httpx.Response:
    return httpx.Response(
        200,
        content=content,
        headers={
            "content-type": content_type,
            "content-disposition": f'attachment; filename="{filename}"',
        },
    )


def zip_of(*members: tuple[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, content in members:
            bundle.writestr(name, content)
    return buffer.getvalue()


class TestDownload:
    async def test_single_file(self, site: FakeSite):
        site.add(f"{SUB}/pobierz", file_response(b"[Script Info]", "Show - 05.ass"))

        async with site.client() as client:
            async with client.download("show-tv/odc-5-a") as download:
                assert isinstance(download, Download)
                assert download.filename == "Show - 05.ass"
                assert download.content_type == "application/octet-stream"
                assert download.size == 13
                assert not download.is_archive
                chunks = [chunk async for chunk in download.aiter_bytes()]

        assert b"".join(chunks) == b"[Script Info]"

    async def test_several_files_arrive_as_an_archive(self, site: FakeSite):
        data = zip_of(("a.ass", b"a"), ("b.ass", b"b"))
        site.add(f"{SUB}/pobierz", file_response(data, "Show ep5 [A].zip", "application/zip"))

        async with site.client() as client:
            async with client.download("show-tv/odc-5-a") as download:
                assert download.is_archive
                assert await download.read() == data

    async def test_one_file_by_id(self, site: FakeSite):
        site.add(f"{SUB}/pobierz/22437", file_response(b"dialogue", "Show - 05.ass"))
        site.add(SUB, subtitle_html("show-tv", "odc-5-a", "Show", files=[(22437, "Show - 05.ass")]))

        async with site.client() as client:
            subtitle = await client.get_subtitle("show-tv/odc-5-a")
            async with client.download(subtitle, file=subtitle.files[0]) as by_model:
                first = await by_model.read()
            async with client.download("show-tv/odc-5-a", file=22437) as by_id:
                second = await by_id.read()

        assert first == second == b"dialogue"
        assert site.requests.count(f"{SUB}/pobierz/22437") == 2

    async def test_content_is_streamed_lazily(self, site: FakeSite):
        produced: list[int] = []

        async def body():
            for index in range(5):
                produced.append(index)
                yield b"x" * 1024

        site.add(
            f"{SUB}/pobierz",
            lambda request: httpx.Response(
                200, content=body(), headers={"content-type": "application/octet-stream"}
            ),
        )

        async with site.client() as client:
            async with client.download("show-tv/odc-5-a") as download:
                assert produced == []  # nothing is read before the caller asks
                async for _ in download.aiter_bytes():
                    break
                assert len(produced) < 5

        assert len(produced) < 5  # leaving early does not drain the body

    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            ('attachment; filename="Show - 05.ass"', "Show - 05.ass"),
            ("attachment; filename=plain.srt", "plain.srt"),
            ("attachment; filename=\"fallback.ass\"; filename*=UTF-8''Za%C5%BC%C3%B3%C5%82%C4%87.ass", "Zażółć.ass"),
            ('attachment; filename="../../etc/passwd"', "passwd"),
            ('attachment; filename="..\\\\..\\\\evil.ass"', "evil.ass"),
        ],
    )
    async def test_filename_from_header(self, site: FakeSite, header: str, expected: str):
        site.add(
            f"{SUB}/pobierz",
            httpx.Response(200, content=b"x", headers={"content-disposition": header}),
        )

        async with site.client() as client:
            async with client.download("show-tv/odc-5-a") as download:
                assert download.filename == expected

    async def test_filename_falls_back_to_something_usable(self, site: FakeSite):
        site.add(f"{SUB}/pobierz/7", httpx.Response(200, content=b"x"))

        async with site.client() as client:
            async with client.download("show-tv/odc-5-a", file=7) as download:
                assert download.filename == "7"
                assert download.size == 1

    async def test_page_instead_of_a_file(self, site: FakeSite):
        site.add(f"{SUB}/pobierz", "<html><body><main>Zaloguj się</main></body></html>")

        async with site.client() as client:
            with pytest.raises(DownloadError):
                async with client.download("show-tv/odc-5-a"):
                    pass

    async def test_missing_subtitle(self, site: FakeSite):
        async with site.client() as client:
            with pytest.raises(NotFoundError):
                async with client.download("show-tv/odc-5-a"):
                    pass

    async def test_rate_limited(self, site: FakeSite):
        site.add(f"{SUB}/pobierz", httpx.Response(429, headers={"retry-after": "600"}))

        async with site.client() as client:
            with pytest.raises(RateLimitedError) as error:
                async with client.download("show-tv/odc-5-a"):
                    pass

        assert error.value.retry_after == 600

    async def test_read_refuses_oversized_content(self, site: FakeSite):
        site.add(f"{SUB}/pobierz", file_response(b"x" * 2048, "big.ass"))

        async with site.client() as client:
            async with client.download("show-tv/odc-5-a") as download:
                with pytest.raises(DownloadError):
                    await download.read(max_size=1024)


class TestDownloadBestFile:
    FILES = [(1, "Czytaj to.txt"), (2, "[GroupB] Show - 05 [720p].ass"), (3, "[GroupA] Show - 05 [1080p].ass")]

    async def test_only_the_best_file_is_downloaded(self, site: FakeSite):
        site.add(SUB, subtitle_html("show-tv", "odc-5-a", "Show", files=self.FILES))
        site.add(f"{SUB}/pobierz/3", file_response(b"GroupA 1080p", "[GroupA] Show - 05 [1080p].ass"))

        async with site.client() as client:
            result = await client.download_best_file(
                "show-tv/odc-5-a", "[GroupA] Show - 05 [1080p].mkv"
            )

        assert result == SubtitleContent("[GroupA] Show - 05 [1080p].ass", b"GroupA 1080p")
        assert site.requests == [SUB, f"{SUB}/pobierz/3"]

    async def test_accepts_a_match_or_a_subtitle(self, site: FakeSite):
        site.add(SUB, subtitle_html("show-tv", "odc-5-a", "Show", files=self.FILES))
        site.add(f"{SUB}/pobierz/2", file_response(b"GroupB 720p", "[GroupB] Show - 05 [720p].ass"))

        async with site.client() as client:
            subtitle = await client.get_subtitle("show-tv/odc-5-a")
            site.requests.clear()
            result = await client.download_best_file(subtitle, "[GroupB] Show - 05 [720p].mkv")

        assert isinstance(subtitle, Subtitle)
        assert result.content == b"GroupB 720p"
        assert site.requests == [f"{SUB}/pobierz/2"]  # details were already at hand

    async def test_declared_release_picks_the_file(self, site: FakeSite):
        files = [(1, "Show - 05.ass", "SubsPlease 1080p"), (2, "Show - 05.ass", "Erai-raws 1080p")]
        site.add(SUB, subtitle_html("show-tv", "odc-5-a", "Show", files=files))
        site.add(f"{SUB}/pobierz/2", file_response(b"erai", "Show - 05.ass"))

        async with site.client() as client:
            result = await client.download_best_file(
                "show-tv/odc-5-a", "[Erai-raws] Show - 05 [1080p].mkv"
            )

        assert result.content == b"erai"

    async def test_subtitle_without_a_file_list_downloads_everything(self, site: FakeSite):
        site.add(SUB, subtitle_html("show-tv", "odc-5-a", "Show", files=[]))
        data = zip_of(("Show - 04.ass", b"four"), ("Show - 05.ass", b"five"))
        site.add(f"{SUB}/pobierz", file_response(data, "Show [A].zip", "application/zip"))

        async with site.client() as client:
            result = await client.download_best_file("show-tv/odc-5-a", "Show - 05.mkv")

        assert result == SubtitleContent("Show - 05.ass", b"five")

    async def test_file_that_is_itself_an_archive_is_unpacked(self, site: FakeSite):
        site.add(SUB, subtitle_html("show-tv", "odc-5-a", "Show", files=[(9, "Show 01-12.zip")]))
        data = zip_of(("EP 05/", b""), ("EP 04/Show - 04.ass", b"four"), ("EP 05/Show - 05.ass", b"five"))
        site.add(f"{SUB}/pobierz/9", file_response(data, "Show 01-12.zip", "application/zip"))

        async with site.client() as client:
            result = await client.download_best_file("show-tv/odc-5-a", "Show - 05.mkv")

        assert result == SubtitleContent("Show - 05.ass", b"five")

    async def test_single_unpacked_file_is_returned_as_is(self, site: FakeSite):
        site.add(SUB, subtitle_html("show-tv", "odc-5-a", "Show", files=[]))
        site.add(f"{SUB}/pobierz", file_response(b"dialogue", "Show - 05.srt"))

        async with site.client() as client:
            result = await client.download_best_file("show-tv/odc-5-a", "Show - 05.mkv")

        assert result == SubtitleContent("Show - 05.srt", b"dialogue")
