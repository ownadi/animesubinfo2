"""Checks against the real animesub.info.

Deselected by default; run them with ``uv run pytest -m live``. They use the
client's default rate limits and the whole module costs under a hundred page
requests. The single download test fetches one small file.

The expectations are the real-world cases of the old animesubinfo test-suite: every
subtitle of the old site was migrated, so the same files must still resolve.
"""

from collections.abc import AsyncIterator

import httpx
import pytest

from animesubinfo2 import AnimeSubInfo, AnimeType

pytestmark = pytest.mark.live


@pytest.fixture
async def client() -> AsyncIterator[AnimeSubInfo]:
    async with AnimeSubInfo() as instance:
        yield instance


async def test_feed_check_precedes_pages_and_is_not_repeated():
    requested: list[str] = []

    async def record(request: httpx.Request) -> None:
        requested.append(request.url.path)

    async with httpx.AsyncClient(event_hooks={"request": [record]}) as http:
        async with AnimeSubInfo(http_client=http) as instance:
            first = await instance.search_page("Bakuman")
            listing = await instance.get_anime_page("bakuman-tv", episode=3)
            assert await instance.search_page("Bakuman") == first

    assert requested == ["/rss/napisy", "/szukaj", "/anime/bakuman-tv"]
    assert listing.subtitles


async def test_search(client: AnimeSubInfo):
    results = [anime async for anime in client.search("naruto", max_pages=1)]

    assert results[0].slug == "naruto-tv"
    assert results[0].type is AnimeType.TV
    assert results[0].subtitle_count > 500


async def test_search_by_alternative_title(client: AnimeSubInfo):
    results = [anime async for anime in client.search("Fairy Princess Ren")]

    assert results[0].slug == "elf-princess-rane-tv"


@pytest.mark.parametrize(
    ("filename", "anime_slug", "episode"),
    [
        ("[Naraku_no_Hana] Higurashi no Naku Koro ni Kai - 01 [ASS].mkv", "higurashi-no-naku-koro-ni-kai-tv", 1),
        ("[SubsPlease] Platinum End - 01 [1080p].mkv", "platinum-end-tv", 1),
        ("Fumetsu no Anata e S3 - 03 [1080p].mkv", "to-your-eternity-season-3-tv", 3),
        ("Bakuman - 03.mkv", "bakuman-tv", 3),
        ("Bakuman II - 03.mkv", "bakuman-2011-tv", 3),
        ("[Group] Yuru Camp - 01.mkv", "laid-back-camp-tv", 1),
        ("[Group] Yuru Camp S3 - 01.mkv", "laid-back-camp-season-3-tv", 1),
        ("[SubGroup] GTO - 05 [1080p].mkv", "great-teacher-onizuka-tv", 5),
        ("Hunter x Hunter (2011) - 148 [720p].mkv", "hunter-x-hunter-2011-tv", 148),
        ("Elf Princess Rane - 01.mkv", "elf-princess-rane-tv", 1),
        ("Fairy Princess Ren - 01.mkv", "elf-princess-rane-tv", 1),
        ("Yousei Hime Ren - 01.mkv", "elf-princess-rane-tv", 1),
    ],
)
async def test_find_best(client: AnimeSubInfo, filename: str, anime_slug: str, episode: int):
    best = await client.find_best(filename)

    assert best is not None
    assert best.subtitle.anime_slug == anime_slug
    assert best.subtitle.covers(episode)
    assert best.score.title == 100


async def test_find_best_prefers_the_release_named_in_the_file(client: AnimeSubInfo):
    best = await client.find_best("[Naraku_no_Hana] Higurashi no Naku Koro ni Kai - 01 [ASS].mkv")

    # Subtitle 21684 of the old site.
    assert best is not None
    assert best.subtitle.id == "higurashi-no-naku-koro-ni-kai-tv/odc-1-shizu"
    assert best.subtitle.added_by == "Naraku_no_Hana"


async def test_find_best_recognises_the_exact_release(client: AnimeSubInfo):
    best = await client.find_best(
        "[Anime-Shichi] Code Geass 03 (BD 1920x1080 x264 AAC) [CAC7BC65].mkv"
    )

    assert best is not None
    assert best.subtitle.anime_slug == "code-geass-lelouch-of-the-rebellion-tv"
    assert best.is_probably_synced


async def test_find_movie(client: AnimeSubInfo):
    matches = await client.find_matches("[Group] Evangelion Shin Gekijouban Jo [BD 1080p].mkv")

    assert matches
    assert all(m.subtitle.anime_slug == "evangelion-10-you-are-not-alone-film" for m in matches)
    assert all(m.subtitle.anime_type is AnimeType.MOVIE for m in matches)


@pytest.mark.parametrize("filename", ["[Group] ZZZ Nonexistent Anime - 01.mkv", "random_file.mkv"])
async def test_find_nothing(client: AnimeSubInfo, filename: str):
    assert await client.find_best(filename) is None


async def test_legacy_id(client: AnimeSubInfo):
    assert await client.resolve_legacy_id(21684) == "higurashi-no-naku-koro-ni-kai-tv/odc-1-shizu"


async def test_download_best_file(client: AnimeSubInfo):
    video = "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE].mkv"

    best = await client.find_best(video)
    assert best is not None
    result = await client.download_best_file(best, video)

    assert result.filename == "[Hauu~].Higurashi.no.Naku.Koro.ni.Kai.01v2.(H264.Vorbis)[FFA224FE].ass"
    assert b"[Script Info]" in result.content
