"""A fake AnimeSub.info for tests.

`FakeSite` answers requests from registered routes through an httpx mock
transport and records what was asked. The ``*_html`` builders produce minimal
pages with the same structure as the real ones; the parsers themselves are
tested against captured real pages in ``fixtures/``.
"""

from collections.abc import Awaitable, Callable, Sequence
from html import escape
from pathlib import Path
from typing import Any

import httpx

from animesubinfo2 import AnimeSubInfo, CacheTTL, ClientConfig

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://animesub.info"

Responder = httpx.Response | Callable[[httpx.Request], httpx.Response | Awaitable[httpx.Response]]

#: No waiting in tests: limits off, instant retries. The feed check is off
#: too, so request counts are about the pages a test asks for; tests of the
#: check itself use `CHECKED`.
FAST = ClientConfig(
    rate_limit=None, download_rate_limit=None, retry_backoff=0, cache_ttl=CacheTTL(feed=None)
)
CHECKED = ClientConfig(rate_limit=None, download_rate_limit=None, retry_backoff=0)
FEED = "/rss/napisy"


def fixture(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def page(html: str, status: int = 200) -> httpx.Response:
    return httpx.Response(
        status, content=html.encode(), headers={"content-type": "text/html; charset=utf-8"}
    )


def _normalize(target: str) -> str:
    """Canonical form of a path with query, independent of query encoding."""
    url = httpx.URL(target)
    query = "&".join(f"{key}={value}" for key, value in sorted(url.params.multi_items()))
    return url.path + (f"?{query}" if query else "")


class FakeSite:
    """Routes are keyed by path plus query, e.g. ``/szukaj?q=Yuru Camp``."""

    def __init__(self) -> None:
        self._routes: dict[str, Responder] = {}
        #: Every request received, as a normalised path with query.
        self.requests: list[str] = []

    def add(self, target: str, response: Responder | str) -> None:
        self._routes[_normalize(target)] = page(response) if isinstance(response, str) else response

    def add_fixture(self, target: str, name: str) -> None:
        self.add(target, fixture(name))

    def count(self, prefix: str = "/") -> int:
        return sum(1 for request in self.requests if request.startswith(prefix))

    def client(self, config: ClientConfig = FAST, **kwargs: Any) -> AnimeSubInfo:
        http_client = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))
        return AnimeSubInfo(config, http_client=http_client, **kwargs)

    async def _handle(self, request: httpx.Request) -> httpx.Response:
        target = _normalize(str(request.url.copy_with(scheme=None, host=None)))
        self.requests.append(target)
        responder = self._routes.get(target)
        if responder is None:
            return page("<html><body><main><h1>404</h1></main></body></html>", 404)
        if isinstance(responder, httpx.Response):
            return responder
        response = responder(request)
        return response if isinstance(response, httpx.Response) else await response


# --------------------------------------------------------------------------- #
# Page builders
# --------------------------------------------------------------------------- #


def _pagination(path: str, current: int, last: int) -> str:
    if last <= 1:
        return ""
    separator = "&amp;" if "?" in path else "?"
    items = "".join(
        f'<span aria-current="page"><span>{number}</span></span>'
        if number == current
        else f'<a href="{BASE}{path}{separator}page={number}">{number}</a>'
        for number in range(1, last + 1)
    )
    return f'<nav role="navigation" aria-label="Pagination Navigation">{items}</nav>'


def _layout(main: str) -> str:
    return (
        "<!DOCTYPE html><html><head><title>AnimeSub</title></head><body>"
        f'<header><a href="{BASE}/szukaj">Szukaj</a></header>'
        f"<main>{main}</main><footer>stopka</footer></body></html>"
    )


def feed_xml(*newest_first: str) -> httpx.Response:
    """The subtitles feed, one item per subtitle id, newest first."""
    items = "".join(
        f"<item><title>{escape(guid)}</title><link>{BASE}/anime/{guid}</link>"
        f'<guid isPermaLink="false">{BASE}/anime/{guid}#1</guid>'
        "<pubDate>Fri, 25 Dec 2026 22:06:12 +0100</pubDate>"
        "<description>opis &lt;br&gt; dalej</description></item>"
        for guid in newest_first
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel>'
        f"<title>AnimeSub.info - napisy</title><link>{BASE}</link><ttl>30</ttl>"
        f"<lastBuildDate>Fri, 25 Dec 2026 22:06:12 +0100</lastBuildDate>{items}</channel></rss>"
    )
    return httpx.Response(
        200, content=document.encode(), headers={"content-type": "application/rss+xml; charset=UTF-8"}
    )


def search_html(
    results: Sequence[tuple[str, str] | tuple[str, str, str]],
    *,
    query: str = "q",
    current: int = 1,
    last: int = 1,
    anime_type: str = "Serial TV",
) -> str:
    """Results are ``(slug, title)`` or ``(slug, title, matched_alt_title)``."""
    cards: list[str] = []
    rows: list[str] = []
    for index, result in enumerate(results):
        slug, title = result[0], result[1]
        found = f"<p>znaleziono jako: {escape(result[2])}</p>" if len(result) > 2 else ""
        cards.append(
            f'<a href="{BASE}/anime/{slug}" data-result="data-result" wire:key="entry-{index}-main">'
            f"<div><span>{anime_type}</span></div>"
            f"<div><h2>{escape(title)}</h2>{found}"
            "<p><span>3 napisy</span><span>12 odc.</span></p></div></a>"
        )
        rows.append(
            f'<tr wire:key="entry-{index}-main"><td><a href="{BASE}/anime/{slug}" data-result>'
            f"<div><span>{escape(title)}</span></div></a></td></tr>"
        )
    body = "<p>Brak wyników</p>" if not results else (
        f"<div>{''.join(cards)}</div><table><tbody>{''.join(rows)}</tbody></table>"
    )
    return _layout(
        f"<h1>Szukaj anime i napisów</h1>{body}{_pagination(f'/szukaj?q={query}', current, last)}"
    )


def anime_html(
    slug: str,
    title: str,
    entries: Sequence[tuple[str, str, str, str] | tuple[str, str, str, str, str]] = (),
    *,
    anime_type: str = "Serial TV",
    alt_titles: Sequence[str] = (),
    current: int = 1,
    last: int = 1,
) -> str:
    """Entries are ``(slug, label, author, dd.mm.yyyy)`` plus an optional release."""
    rows = "".join(
        f'<div><a href="{BASE}/anime/{slug}/napisy/{entry[0]}">'
        f"<div><span>{entry[1]}</span></div>"
        + (f"<p>{escape(entry[4])}</p>" if len(entry) > 4 else "")
        + f"<div><span>{escape(entry[2])}</span><span>{entry[3]}</span><span>7 pobrań</span></div></a>"
        f'<a href="{BASE}/anime/{slug}/napisy/{entry[0]}/pobierz" title="Pobierz"></a></div>'
        for entry in entries
    )
    alts = (
        "<div><h2>Alternatywne tytuły</h2><div>"
        + "".join(f"<div><span>{escape(alt)}</span><span>Romaji</span></div>" for alt in alt_titles)
        + "</div></div>"
        if alt_titles
        else ""
    )
    return _layout(
        f"<h1>{escape(title)}</h1><div><h2>Napisy ({len(entries)})</h2>{rows}"
        f"{_pagination(f'/anime/{slug}', current, last)}</div>"
        f"<div><h2>Informacje</h2><dl><div><dt>Typ</dt><dd>{anime_type}</dd></div>"
        "<div><dt>Przetłumaczone odcinki</dt><dd><span>12</span> / 12</dd></div></dl></div>"
        f"{alts}"
    )


def subtitle_html(
    anime_slug: str,
    slug: str,
    title: str,
    *,
    label: str = "Napisy do odcinka 1",
    anime_type: str = "Serial TV",
    alt_titles: Sequence[str] = (),
    author: str = "Autor",
    added: str = "2024-05-01T12:00:00+02:00",
    updated: str | None = None,
    files: Sequence[tuple[int, str] | tuple[int, str, str]] = ((1, "napisy.ass"),),
    description: str = "",
) -> str:
    """Files are ``(id, filename)`` plus an optional declared release."""
    base = f"{BASE}/anime/{anime_slug}/napisy/{slug}"
    tagline = " · ".join([*alt_titles, anime_type])
    items = "".join(
        f'<li wire:key="file-{file[0]}"><div><p>'
        f"<span>{escape(file[2] if len(file) > 2 else file[1])}</span>"
        "<span>Advanced SSA (.ass) · 10 KB</span></p>"
        + (f"<p>{escape(file[1])}</p>" if len(file) > 2 else "")
        + f'</div><div><a href="{base}/plik/{file[0]}/recenzje">Dodaj recenzję'
        f"<span>{escape(file[1])}</span></a>"
        f'<a href="{base}/pobierz/{file[0]}">Pobierz<span>{escape(file[1])}</span></a></div></li>'
        for file in files
    )
    changed = (
        f'<div><dt>Zaktualizowano</dt><dd><time datetime="{updated}">x</time></dd></div>'
        if updated
        else ""
    )
    opis = f"<div><h2>Opis od autora</h2><p>{escape(description)}</p></div>" if description else ""
    return _layout(
        f'<h1><a href="{BASE}/anime/{anime_slug}">{escape(title)}</a><span>{label}</span></h1>'
        f"<p>{escape(tagline)}</p>"
        f"<dl><div><dt>Autor</dt><dd>{escape(author)}</dd></div>"
        f'<div><dt>Dodano</dt><dd><time datetime="{added}">x</time></dd></div>{changed}'
        "<div><dt>Pobrania</dt><dd>7</dd></div><div><dt>Oceny</dt><dd>Brak ocen</dd></div></dl>"
        f"<h2>Pliki ({len(files)})</h2><ul>{items}</ul>{opis}"
        "<div><h2>Oceń napisy</h2><p>Brak ocen. Bądź pierwszy!</p></div>"
        '<div id="comments"><h2>Komentarze (0)</h2><p>Brak komentarzy.</p></div>'
    )
