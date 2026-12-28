"""Whole calls from Kodi, against stand-ins for Kodi and the site."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from animesubinfo2 import AnimeSubInfo
from animesubinfo2_kodi import addon
from fakesite import FakeSite, anime_html, search_html, subtitle_html

URL = "plugin://service.subtitles.animesubinfo/"


class ListItem:
    def __init__(self, label: str = "", label2: str = "") -> None:
        self.label, self.label2 = label, label2
        self.art: dict[str, str] = {}
        self.properties: dict[str, str] = {}

    def setArt(self, art: dict[str, str]) -> None:
        self.art = art

    def setProperty(self, key: str, value: str) -> None:
        self.properties[key] = value


class Kodi:
    def __init__(self) -> None:
        self.playing = "/anime/[Group] Some Anime - 01 [BD 1080p].mkv"
        self.items: list[tuple[str, ListItem]] = []
        self.ended = 0
        self.log: list[str] = []
        self.notifications: list[str] = []


@pytest.fixture
def kodi(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Kodi:
    state = Kodi()

    def add(handle: int, url: str, listitem: ListItem, isFolder: bool) -> None:
        assert handle == 7 and not isFolder
        state.items.append((url, listitem))

    def end(handle: int) -> None:
        state.ended += 1

    info = {"id": "service.subtitles.animesubinfo", "version": "1", "name": "AnimeSub.info"}
    monkeypatch.setattr(xbmcaddon.Addon, "getAddonInfo", lambda self, key: info.get(key, ""))
    monkeypatch.setattr(xbmcvfs, "translatePath", lambda path: str(tmp_path))
    monkeypatch.setattr(xbmc.Player, "getPlayingFile", lambda self: state.playing)
    monkeypatch.setattr(xbmc, "log", lambda message, level: state.log.append(message))
    monkeypatch.setattr(
        xbmcgui.Dialog, "notification", lambda self, title, *rest: state.notifications.append(title)
    )
    monkeypatch.setattr(xbmcgui, "ListItem", ListItem)
    monkeypatch.setattr(xbmcplugin, "addDirectoryItem", add)
    monkeypatch.setattr(xbmcplugin, "endOfDirectory", end)
    return state


@pytest.fixture
def site() -> FakeSite:
    site = FakeSite()
    site.add("/szukaj?q=Some Anime", search_html([("some-anime", "Some Anime")]))
    entries = [("a", "Odcinek 1", "Ala", "01.05.2024"), ("b", "Odcinek 1", "Ola", "01.05.2024")]
    site.add("/anime/some-anime?odcinek=1", anime_html("some-anime", "Some Anime", entries))
    for slug, author, release in [("a", "Ala", "WEB"), ("b", "Ola", "[Group] BD")]:
        site.add(
            f"/anime/some-anime/napisy/{slug}",
            subtitle_html(
                "some-anime", slug, "Some Anime", author=author, files=[(9, "s.ass", release)]
            ),
        )
    site.add(
        "/anime/some-anime/napisy/b/pobierz/9",
        httpx.Response(
            200,
            content="Gżegżółka".encode("cp1250"),
            headers={"content-type": "application/octet-stream"},
        ),
    )
    return site


def call(site: FakeSite, query: str, url: str = URL) -> None:
    @asynccontextmanager
    async def open_client(profile: Path) -> AsyncIterator[AnimeSubInfo]:
        async with site.client(filename_parser="anitopy") as client:
            yield client

    addon.run([url, "7", query], open_client)


def test_search_then_download(kodi: Kodi, site: FakeSite):
    call(site, "?action=search&languages=English&preferredlanguage=English")

    assert not kodi.log
    assert [item.label for _, item in kodi.items] == ["Polish", "Polish"]
    url, best = kodi.items[0]
    assert best.label2 == "Ola · 2024-05-01 · [Group] BD"
    assert best.properties["sync"] == "true"
    assert kodi.items[1][1].properties["sync"] == "false"
    assert best.art == {"icon": "0", "thumb": "pl"}

    kodi.items.clear()
    call(site, "?" + urlsplit(url).query)

    ((path, _),) = kodi.items
    assert Path(path).suffix == ".ass"
    assert Path(path).read_text(encoding="utf-8") == "Gżegżółka"
    assert kodi.ended == 2


def test_manual_search(kodi: Kodi, site: FakeSite):
    kodi.playing = "/anime/Misspelt - 01.mkv"

    call(site, "?action=manualsearch&searchstring=Some%20Anime")

    assert len(kodi.items) == 2


def test_no_matches(kodi: Kodi, site: FakeSite):
    kodi.playing = "/anime/Unknown - 01.mkv"
    site.add("/szukaj?q=Unknown", search_html([]))

    call(site, "?action=search")

    assert (kodi.items, kodi.notifications, kodi.ended) == ([], [], 1)


@pytest.mark.parametrize(
    ("query", "notified"),
    [("?action=search", ["AnimeSub.info"]), ("?action=download&id=x/y&video={}", [])],
)
def test_failures_are_logged_and_end_the_listing(
    kodi: Kodi, query: str, notified: list[Any]
):
    call(FakeSite(), query)

    assert len(kodi.log) == 1 and "Traceback" in kodi.log[0]
    assert (kodi.items, kodi.notifications, kodi.ended) == ([], notified, 1)
