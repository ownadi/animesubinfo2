"""Kodi's side: the subtitle plug-in protocol.

Kodi runs the add-on anew for every action, passing the plug-in URL, a handle
and a query string. A search answers with one list item per subtitle, whose URL
Kodi calls back to download it; a download answers with the path of the file.
"""

import asyncio
import traceback
from collections.abc import AsyncIterator, Callable, Coroutine, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import parse_qsl, urlencode

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from animesubinfo2 import AnimeSubInfo, ClientConfig, VideoFile
from animesubinfo2.cache import SqliteCache

from . import service

T = TypeVar("T")
OpenClient = Callable[[Path], AbstractAsyncContextManager[AnimeSubInfo]]

_SEARCH_FAILED = 32001


@asynccontextmanager
async def open_client(profile: Path) -> AsyncIterator[AnimeSubInfo]:
    addon = xbmcaddon.Addon()
    config = ClientConfig(
        user_agent=f"{addon.getAddonInfo('id')}/{addon.getAddonInfo('version')} (Kodi)"
    )
    # On disk, because nothing in memory outlives a single action.
    async with (
        SqliteCache(profile / "cache.db") as cache,
        AnimeSubInfo(config, cache=cache, filename_parser=service.PARSER) as client,
    ):
        yield client


def run(argv: Sequence[str], open_client: OpenClient = open_client) -> None:
    """Handle one call from Kodi."""
    url, handle, params = argv[0], int(argv[1]), dict(parse_qsl(argv[2].lstrip("?")))
    action = params.get("action")
    profile = Path(xbmcvfs.translatePath(xbmcaddon.Addon().getAddonInfo("profile")))
    try:
        if action == "download":
            _download(handle, params, open_client(profile), profile)
        elif action in ("search", "manualsearch"):
            _search(url, handle, params.get("searchstring", "").strip(), open_client(profile))
    except Exception:  # noqa: BLE001 - Kodi must get an answer whatever happens
        xbmc.log(f"[{url}] {action} failed\n{traceback.format_exc()}", xbmc.LOGERROR)
        if action != "download":  # Kodi reports failed downloads itself
            addon = xbmcaddon.Addon()
            xbmcgui.Dialog().notification(
                addon.getAddonInfo("name"),
                addon.getLocalizedString(_SEARCH_FAILED),
                xbmcgui.NOTIFICATION_ERROR,
            )
    finally:
        xbmcplugin.endOfDirectory(handle)


def _search(
    url: str, handle: int, typed: str, opening: AbstractAsyncContextManager[AnimeSubInfo]
) -> None:
    player = xbmc.Player()
    name = service.file_name(player.getPlayingFile())
    videos = service.candidates(name, _library_video(player.getVideoInfoTag()), typed)

    async def find():
        async with opening as client:
            return await service.search(client, videos)

    found = _run_async(find())
    if found is None:
        return
    video, matches = found
    for match in matches:
        # The label is the language, by its English name; everything on the
        # site is Polish.
        item = xbmcgui.ListItem(label="Polish", label2=service.describe(match, video))
        item.setArt({"icon": str(service.stars(match.subtitle.rating)), "thumb": "pl"})
        item.setProperty("sync", "true" if match.is_probably_synced else "false")
        query = urlencode(
            {"action": "download", "id": match.subtitle.id, "video": service.dump_video(video)}
        )
        xbmcplugin.addDirectoryItem(handle, f"{url}?{query}", item, isFolder=False)


def _download(
    handle: int,
    params: dict[str, str],
    opening: AbstractAsyncContextManager[AnimeSubInfo],
    profile: Path,
) -> None:
    video = service.load_video(params["video"])

    async def fetch():
        async with opening as client:
            return await client.download_best_file(params["id"], video)

    path = str(service.save(_run_async(fetch()), profile / "download"))
    xbmcplugin.addDirectoryItem(handle, path, xbmcgui.ListItem(label=path), isFolder=False)


def _library_video(tag: xbmc.InfoTagVideo) -> VideoFile:
    """What Kodi's library, or the add-on playing the video, says about it."""

    def known(number: int) -> int | None:
        return number if number > 0 else None

    show = tag.getTVShowTitle()
    return VideoFile(
        title=show or tag.getOriginalTitle() or tag.getTitle(),
        season=known(tag.getSeason()) if show else None,
        episode=known(tag.getEpisode()) if show else None,
        # An episode's year is when it aired, not part of the show's title.
        year=None if show else known(tag.getYear()),
    )


def _run_async(work: Coroutine[Any, Any, T]) -> T:
    """Run a coroutine on a thread of its own.

    Kodi runs add-ons in sub-interpreters, whose main thread is not the
    process's. asyncio assumes it is and, on Windows, fails to set up its
    signal handling there; on any other thread it does not try.
    """
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, work).result()
