"""The AnimeSub.info client."""

import re
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from datetime import date
from email.message import Message
from pathlib import PurePosixPath
from types import TracebackType
from typing import Literal, Protocol, TypeVar
from urllib.parse import quote, unquote, urlsplit

import httpx

from ._aio import gather_all
from ._http import HttpTransport
from .archive import MAX_MEMBER_SIZE, extract_best, is_zip
from .cache import CacheStorage, MemoryCache
from .cache._codec import decoder
from .cache._loader import CachedLoader
from .config import ClientConfig
from .errors import DownloadError, NotFoundError, RequestError
from .filename import FilenameParser, VideoFile, as_video, get_parser
from .matching import (
    TitleMatch,
    episode_fits,
    match_title,
    score_subtitle,
    select_file,
    title_variants,
)
from .models import (
    Anime,
    AnimePage,
    AnimeSummary,
    SearchPage,
    Subtitle,
    SubtitleContent,
    SubtitleFile,
    SubtitleMatch,
    SubtitleSummary,
)
from .parsers import AnimePageParser, FeedParser, SearchParser, SubtitlePageParser

#: Anything that identifies a subtitle: its id (``"<anime-slug>/<slug>"``), its
#: URL, or one of the models that carry it.
SubtitleRef = str | SubtitleSummary | Subtitle | SubtitleMatch

class _Incremental(Protocol):
    """A parser that is fed a document piece by piece."""

    done: bool

    def feed(self, data: str, /) -> None: ...
    def close(self) -> None: ...


ParserT = TypeVar("ParserT", bound=_Incremental)

_SUBTITLE_URL = re.compile(r"(?:^|/)anime/([^/?#]+)/napisy/([^/?#]+)")
_SUBTITLE_ID = re.compile(r"^([^/?#\s]+)/([^/?#\s]+)$")
_EXTENDED_FILENAME = re.compile(r"filename\*\s*=\s*([\w-]*)'[^']*'([^;\s]+)", re.IGNORECASE)


def parse_subtitle_ref(ref: SubtitleRef) -> tuple[str, str]:
    """Split a subtitle reference into ``(anime_slug, subtitle_slug)``."""
    if isinstance(ref, SubtitleMatch):
        ref = ref.subtitle
    if isinstance(ref, (Subtitle, SubtitleSummary)):
        return ref.anime_slug, ref.slug
    text = ref.strip()
    match = _SUBTITLE_URL.search(urlsplit(text).path) or _SUBTITLE_ID.match(text)
    if match is None:
        raise ValueError(f"Not a subtitle id or URL: {ref!r}")
    return unquote(match.group(1)), unquote(match.group(2))


def _segment(slug: str) -> str:
    return quote(slug, safe="")


def _filename_from(response: httpx.Response) -> str:
    """File name announced by ``Content-Disposition``, stripped of any path."""
    disposition = response.headers.get("content-disposition", "")
    name: str | None = None
    # RFC 5987: filename*=UTF-8''percent-encoded takes precedence.
    extended = _EXTENDED_FILENAME.search(disposition)
    if extended:
        try:
            name = unquote(extended.group(2), encoding=extended.group(1) or "utf-8", errors="strict")
        except (LookupError, UnicodeDecodeError):
            name = None
    if not name:
        header = Message()
        header["content-disposition"] = disposition
        name = header.get_filename() or PurePosixPath(unquote(response.url.path)).name
    return PurePosixPath(name.replace("\\", "/")).name or "subtitle"


class Download:
    """An open subtitle download; valid inside ``async with client.download()``."""

    def __init__(self, response: httpx.Response) -> None:
        self._response = response
        self.filename = _filename_from(response)
        self.content_type = response.headers.get("content-type", "").split(";")[0].strip()
        length = response.headers.get("content-length", "")
        #: Size in bytes, when the server announced it.
        self.size = int(length) if length.isdigit() else None

    @property
    def is_archive(self) -> bool:
        """True when the site packed several files into a ZIP."""
        return self.content_type == "application/zip" or self.filename.lower().endswith(".zip")

    async def aiter_bytes(self, chunk_size: int | None = None) -> AsyncIterator[bytes]:
        """Stream the content as it arrives."""
        try:
            async for chunk in self._response.aiter_bytes(chunk_size):
                yield chunk
        except httpx.TransportError as error:
            raise RequestError(str(self._response.url), str(error)) from error

    async def read(self, *, max_size: int = MAX_MEMBER_SIZE) -> bytes:
        """Read the whole content into memory, refusing oversized bodies."""
        chunks: list[bytes] = []
        received = 0
        async for chunk in self.aiter_bytes():
            received += len(chunk)
            if received > max_size:
                raise DownloadError(f"{self.filename!r} exceeds {max_size} bytes")
            chunks.append(chunk)
        return b"".join(chunks)


class AnimeSubInfo:
    """Asynchronous client for AnimeSub.info.

    Each client owns its configuration, its concurrency semaphore, its rate
    limiters and (unless one is passed in) its HTTP connection pool, so
    independent clients never interfere with each other::

        async with AnimeSubInfo() as client:
            best = await client.find_best("[Group] Some Anime - 05 [1080p].mkv")
            if best:
                file = await client.download_best_file(best, "[Group] Some Anime - 05 [1080p].mkv")

    Args:
        config: Client settings; defaults to `ClientConfig()`.
        cache: Storage for parsed pages. Defaults to a private in-memory
            cache; pass a `CacheStorage` (e.g. `SqliteCache`) to persist it or
            None to disable caching. The client never closes a storage it was
            given.
        filename_parser: What reads video file names: "auto" (the best
            installed of anitomy-ng, anitopy, aniparse), one of those names,
            or your own `FilenameParser`.
        http_client: An existing ``httpx.AsyncClient`` to send requests with.
            It is left open when the client closes.
    """

    def __init__(
        self,
        config: ClientConfig | None = None,
        *,
        cache: CacheStorage | Literal["memory"] | None = "memory",
        filename_parser: FilenameParser | str = "auto",
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        self.config = config or ClientConfig()
        self.filename_parser = get_parser(filename_parser)
        self._http = HttpTransport(self.config, http_client)
        lifetimes = self.config.cache_ttl
        self._loader = CachedLoader(
            MemoryCache() if isinstance(cache, str) else cache,
            read_feed=self._read_feed,
            check_interval=None if lifetimes.feed is None else lifetimes.feed.total_seconds(),
            unverified_ttl=lifetimes.unverified.total_seconds(),
        )

    async def __aenter__(self) -> "AnimeSubInfo":
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Cancel outstanding work and release the connection pool."""
        await self._loader.aclose()
        await self._http.aclose()

    # ------------------------------------------------------------------ #
    # Browsing
    # ------------------------------------------------------------------ #

    async def search_page(self, query: str, *, page: int = 1) -> SearchPage:
        """Fetch one page of anime matching `query`.

        The site searches every title of an anime (original, English,
        alternative), forgives typos and orders results by relevance.
        """
        query = " ".join(query.split())

        async def fetch() -> SearchPage:
            params: dict[str, str | int] = {"q": query}
            if page > 1:
                params["page"] = page
            parser = await self._parse("szukaj", params, SearchParser())
            return SearchPage(
                results=tuple(parser.results),
                page=page,
                last_page=max(parser.last_page, page),
            )

        return await self._loader.load_current(
            f"search:{query.casefold()}:{page}",
            ttl=self.config.cache_ttl.search.total_seconds(),
            fetch=fetch,
            decode=decoder(SearchPage),
        )

    async def search(
        self, query: str, *, max_pages: int | None = None
    ) -> AsyncIterator[AnimeSummary]:
        """Iterate over all anime matching `query`, page by page."""
        page = 1
        while True:
            result = await self.search_page(query, page=page)
            for anime in result.results:
                yield anime
            if page >= result.last_page or (max_pages is not None and page >= max_pages):
                return
            page += 1

    async def get_anime_page(
        self, slug: str, *, episode: int | None = None, page: int = 1
    ) -> AnimePage:
        """Fetch one page of an anime's subtitle listing.

        With `episode`, the listing is narrowed to that episode's subtitles.

        Raises:
            NotFoundError: No anime has this slug.
        """

        async def fetch() -> AnimePage:
            params: dict[str, str | int] = {}
            if episode is not None:
                params["odcinek"] = episode
            if page > 1:
                params["page"] = page
            parser = AnimePageParser(slug, page=page)
            await self._parse(f"anime/{_segment(slug)}", params, parser)
            return parser.result()

        return await self._loader.load_current(
            f"listing:{slug}:{'*' if episode is None else episode}:{page}",
            ttl=self.config.cache_ttl.listing.total_seconds(),
            fetch=fetch,
            decode=decoder(AnimePage),
        )

    async def get_anime(self, slug: str) -> Anime:
        """Fetch an anime's titles, type and episode counts."""
        return (await self.get_anime_page(slug)).anime

    async def iter_subtitles(
        self, slug: str, *, episode: int | None = None, max_pages: int | None = None
    ) -> AsyncIterator[SubtitleSummary]:
        """Iterate over an anime's subtitles as listed, page by page."""
        page = 1
        while True:
            listing = await self.get_anime_page(slug, episode=episode, page=page)
            for subtitle in listing.subtitles:
                yield subtitle
            if page >= listing.last_page or (max_pages is not None and page >= max_pages):
                return
            page += 1

    async def get_subtitle(self, subtitle: SubtitleRef) -> Subtitle:
        """Fetch a subtitle's full details: description, files, ratings.

        Raises:
            NotFoundError: The subtitle does not exist (any more).
        """
        anime_slug, slug = parse_subtitle_ref(subtitle)
        listed = subtitle.date if isinstance(subtitle, SubtitleSummary) else None
        return await self._subtitle(anime_slug, slug, listed)

    async def resolve_legacy_id(self, legacy_id: int) -> str | None:
        """Translate a numeric subtitle id of the old site into a new id.

        The site still redirects old ``szukaj.php?ID=`` links; multi-episode
        packs of the old site now point at their first episode.
        """
        try:
            async with self._http.stream(
                "szukaj.php", params={"ID": legacy_id}, follow_redirects=False
            ) as response:
                location = response.headers.get("location", "")
        except NotFoundError:
            return None
        match = _SUBTITLE_URL.search(urlsplit(location).path)
        return f"{unquote(match.group(1))}/{unquote(match.group(2))}" if match else None

    # ------------------------------------------------------------------ #
    # Matching
    # ------------------------------------------------------------------ #

    async def find_matches(self, video: str | VideoFile) -> list[SubtitleMatch]:
        """Find subtitles compatible with a video file, best match first.

        The file name is resolved to an anime through the site's search, the
        anime's subtitles for the file's episode are listed, and each is
        scored against what the name says about the release. Equal scores
        are ordered from newest to oldest.
        """
        target = as_video(video, self.filename_parser)
        if not target.title:
            return []

        resolved = await self._resolve_listings(target)
        found = await gather_all(self._entries(listing, target) for _, listing in resolved)
        # The anime is settled here, so its subtitles inherit its title score.
        entries = {
            entry.id: (entry, title)
            for (title, _), listing_entries in zip(resolved, found)
            for entry in listing_entries
        }
        subtitles = await gather_all(self._details(entry) for entry, _ in entries.values())

        matches = [
            SubtitleMatch(subtitle, score)
            for subtitle, (_, title) in zip(subtitles, entries.values())
            if subtitle is not None
            and (score := score_subtitle(target, subtitle, title_score=int(title.ratio * 100)))
            is not None
        ]
        matches.sort(key=lambda match: (match.score, match.subtitle.date), reverse=True)
        return matches

    async def find_best(self, video: str | VideoFile) -> SubtitleMatch | None:
        """Return the highest-ranked compatible subtitle, if there is one."""
        matches = await self.find_matches(video)
        return matches[0] if matches else None

    # ------------------------------------------------------------------ #
    # Downloading
    # ------------------------------------------------------------------ #

    @asynccontextmanager
    async def download(
        self, subtitle: SubtitleRef, *, file: SubtitleFile | int | None = None
    ) -> AsyncIterator[Download]:
        """Open a download of a subtitle.

        Without `file` the site sends the subtitle's only file as it is, or a
        ZIP archive when the subtitle has several (see `Download.is_archive`).
        With `file` (a `SubtitleFile` or its id) exactly that file is sent::

            async with client.download("naruto-tv/odc-5-kuna-kun") as download:
                with open(download.filename, "wb") as target:
                    async for chunk in download.aiter_bytes():
                        target.write(chunk)

        Raises:
            NotFoundError: The subtitle or file does not exist.
            DownloadError: The site answered with a page instead of a file.
        """
        anime_slug, slug = parse_subtitle_ref(subtitle)
        path = f"anime/{_segment(anime_slug)}/napisy/{_segment(slug)}/pobierz"
        if file is not None:
            path += f"/{file.id if isinstance(file, SubtitleFile) else int(file)}"
        async with self._http.stream(path, download=True) as response:
            result = Download(response)
            if result.content_type == "text/html":
                raise DownloadError(
                    f"{self._http.url(path)} returned a page instead of a file"
                )
            yield result

    async def download_best_file(
        self, subtitle: SubtitleRef, video: str | VideoFile
    ) -> SubtitleContent:
        """Download the one file of a subtitle that fits the video best.

        The file is chosen from the subtitle's file list (matching episode,
        release group, checksum, resolution, preferring ASS), so only that
        file is transferred.

        Raises:
            NotFoundError: The subtitle does not exist.
            DownloadError: Nothing usable could be downloaded.
        """
        target = as_video(video, self.filename_parser)
        if isinstance(subtitle, SubtitleMatch):
            subtitle = subtitle.subtitle
        details = subtitle if isinstance(subtitle, Subtitle) else await self.get_subtitle(subtitle)

        if details.files:
            chosen = select_file(target, details.files, parser=self.filename_parser)
            async with self.download(details, file=chosen) as download:
                content = SubtitleContent(chosen.filename or download.filename, await download.read())
        else:
            async with self.download(details) as download:
                content = SubtitleContent(download.filename, await download.read())

        # A subtitle uploaded as an archive still needs its best member picked.
        if content.filename.lower().endswith(".zip") and is_zip(content.content):
            return extract_best(content.content, target, parser=self.filename_parser)
        return content

    # ------------------------------------------------------------------ #
    # Internals
    # ------------------------------------------------------------------ #

    async def _parse(
        self, path: str, params: Mapping[str, str | int], parser: ParserT
    ) -> ParserT:
        """Feed a page to `parser` while it downloads.

        Once the parser has everything it needs the remaining chunks are
        discarded unparsed; the body is still drained so the connection can
        be reused for the next request.
        """
        async with self._http.stream(path, params=params) as response:
            try:
                async for chunk in response.aiter_text():
                    if not parser.done:
                        parser.feed(chunk)
            except httpx.TransportError as error:
                raise RequestError(str(response.url), str(error)) from error
        if not parser.done:
            parser.close()
        return parser

    async def _read_feed(self) -> str:
        """Fingerprint of the newest entry in the feed of new and updated subtitles."""
        parser = await self._parse("rss/napisy", {}, FeedParser())
        return parser.fingerprint()

    async def _subtitle(self, anime_slug: str, slug: str, listed: date | None) -> Subtitle:
        async def fetch() -> Subtitle:
            parser = SubtitlePageParser(anime_slug, slug)
            path = f"anime/{_segment(anime_slug)}/napisy/{_segment(slug)}"
            await self._parse(path, {}, parser)
            return parser.result()

        return await self._loader.load(
            f"subtitle:{anime_slug}/{slug}",
            ttl=self.config.cache_ttl.subtitle.total_seconds(),
            fetch=fetch,
            decode=decoder(Subtitle),
            # A listing showing a later date means the copy predates an update.
            is_fresh=None if listed is None else lambda cached: cached.date >= listed,
        )

    async def _details(self, entry: SubtitleSummary) -> Subtitle | None:
        try:
            return await self._subtitle(entry.anime_slug, entry.slug, entry.date)
        except NotFoundError:
            return None  # removed since the listing was read

    async def _listing(self, slug: str, episode: int | None) -> AnimePage | None:
        try:
            return await self.get_anime_page(slug, episode=episode)
        except NotFoundError:
            return None

    async def _resolve_listings(self, target: VideoFile) -> list[tuple[TitleMatch, AnimePage]]:
        """Find the anime a video belongs to.

        Returns each one's title match and the first page of its listing.

        Search results only show an anime's main title (plus the alternative
        title the query hit, sometimes), so unless one of those already equals
        the file's title, the top candidates' own pages are consulted for
        their full list of alternative titles. Several anime are returned
        only when each is an exact title match (the site has duplicates).
        """
        search = await self.search_page(target.title)
        variants = title_variants(target)
        # Stable sort: equally good titles keep the site's relevance order.
        ranked = sorted(
            ((match_title(variants, anime.titles), anime) for anime in search.results),
            key=lambda scored: (not scored[0].exact, -scored[0].ratio),
        )
        exact = [anime for match, anime in ranked if match.exact]
        shortlist = (exact or [anime for _, anime in ranked])[: self.config.max_candidates]

        listings = await gather_all(
            self._listing(anime.slug, target.episode) for anime in shortlist
        )
        candidates = [
            (match_title(variants, (*listing.anime.titles, *anime.titles)), listing)
            for anime, listing in zip(shortlist, listings)
            if listing is not None
        ]
        exact_candidates = [candidate for candidate in candidates if candidate[0].exact]
        if exact_candidates:
            return exact_candidates
        best = max(candidates, key=lambda candidate: candidate[0].ratio, default=None)
        if best is None or best[0].ratio < self.config.title_threshold:
            return []
        return [best]

    async def _entries(self, first: AnimePage, target: VideoFile) -> list[SubtitleSummary]:
        """Listed subtitles of an anime that can belong to the video."""
        last = min(first.last_page, self.config.max_listing_pages)
        rest = await gather_all(
            self.get_anime_page(first.anime.slug, episode=target.episode, page=number)
            for number in range(2, last + 1)
        )
        return [
            entry
            for listing in (first, *rest)
            for entry in listing.subtitles
            if episode_fits(target, entry.episode, entry.to_episode, first.anime.type)
        ]
