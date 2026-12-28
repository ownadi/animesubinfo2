"""Client configuration."""

from dataclasses import dataclass, field
from datetime import timedelta
from importlib import metadata


def _package_version() -> str:
    try:
        return metadata.version("animesubinfo2")
    except metadata.PackageNotFoundError:  # vendored copy without metadata
        return "unknown"


__version__ = _package_version()


@dataclass(frozen=True, slots=True)
class RateLimit:
    """At most `requests` requests in any window of `per` seconds."""

    requests: int
    per: float = 1.0

    def __post_init__(self) -> None:
        if self.requests < 1:
            raise ValueError("RateLimit.requests must be at least 1")
        if self.per <= 0:
            raise ValueError("RateLimit.per must be positive")


@dataclass(frozen=True, slots=True)
class CacheTTL:
    """How long each kind of page stays cached.

    Searches and listings are kept only until the site changes: the client
    reads the site's feed of new and updated subtitles at most once per `feed`
    interval, and a changed feed makes every search and listing cached before
    it unreachable. Their own lifetimes are therefore just an upper bound, for
    changes the feed does not announce.

    Subtitle pages are the bulk of the traffic and rarely change, so they live
    longest and are not tied to the feed. A cached subtitle is refreshed early
    whenever a listing shows a newer date for it than the cached copy has.

    Attributes:
        search: Upper bound for search results.
        listing: Upper bound for an anime's subtitle listings.
        subtitle: Lifetime of subtitle pages.
        feed: How often the feed is checked, which is also the longest a new
            subtitle can stay unnoticed. None turns the check off.
        unverified: Upper bound for searches and listings while the feed
            cannot vouch for them: the check is off or the feed is unreadable.
    """

    search: timedelta = timedelta(days=1)
    listing: timedelta = timedelta(days=1)
    subtitle: timedelta = timedelta(days=30)
    feed: timedelta | None = timedelta(minutes=30)
    unverified: timedelta = timedelta(minutes=15)


@dataclass(frozen=True, slots=True)
class ClientConfig:
    """Settings of one `AnimeSubInfo` client.

    Attributes:
        base_url: Site root; override to point at a mirror or a test server.
        user_agent: Sent with every request.
        timeout: Per-request timeout in seconds.
        concurrency: Maximum number of requests in flight at once.
        rate_limit: Cap on all requests, or None to disable.
        download_rate_limit: Additional cap on file downloads, which the site
            throttles separately (it answers with ``X-RateLimit-Limit: 60``).
        max_retries: Retries after a transport error, a 429 or a 5xx.
        retry_backoff: Base delay in seconds, doubled on every retry.
        max_retry_after: Longest server-requested wait the client will honour
            before giving up with `RateLimitedError`.
        cache_ttl: Lifetimes of cached pages.
        title_threshold: Minimum title similarity (0-1) for an anime to count
            as the one a video file belongs to.
        max_candidates: How many search results are examined when resolving a
            video file to an anime.
        max_listing_pages: Upper bound on listing pages read per anime while
            matching (20 subtitles per page).
    """

    base_url: str = "https://animesub.info"
    user_agent: str = f"animesubinfo2/{__version__} (python-httpx)"
    timeout: float = 30.0
    concurrency: int = 4
    rate_limit: RateLimit | None = RateLimit(5, 1.0)
    download_rate_limit: RateLimit | None = RateLimit(30, 60.0)
    max_retries: int = 2
    retry_backoff: float = 0.5
    max_retry_after: float = 30.0
    cache_ttl: CacheTTL = field(default_factory=CacheTTL)
    title_threshold: float = 0.6
    max_candidates: int = 3
    max_listing_pages: int = 10

    def __post_init__(self) -> None:
        if self.concurrency < 1:
            raise ValueError("concurrency must be at least 1")
        if self.max_retries < 0:
            raise ValueError("max_retries cannot be negative")
        if self.max_candidates < 1:
            raise ValueError("max_candidates must be at least 1")
        if self.max_listing_pages < 1:
            raise ValueError("max_listing_pages must be at least 1")
        if not 0 < self.title_threshold <= 1:
            raise ValueError("title_threshold must be in (0, 1]")
