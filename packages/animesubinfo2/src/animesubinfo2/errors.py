"""Exceptions raised by animesubinfo2.

Everything the library raises on purpose derives from `AnimeSubInfoError`, so
callers never have to catch the HTTP library's own exception types.
"""


class AnimeSubInfoError(Exception):
    """Base class for all animesubinfo2 errors."""


class RequestError(AnimeSubInfoError):
    """The request never produced a response (timeout, connection failure)."""

    def __init__(self, url: str, reason: str) -> None:
        self.url = url
        super().__init__(f"Request to {url} failed: {reason}")


class ResponseError(AnimeSubInfoError):
    """AnimeSub.info answered with an unexpected HTTP status."""

    def __init__(self, url: str, status_code: int) -> None:
        self.url = url
        self.status_code = status_code
        super().__init__(f"{url} responded with HTTP {status_code}")


class NotFoundError(ResponseError):
    """The requested anime, subtitle or file does not exist."""


class RateLimitedError(ResponseError):
    """The server kept answering 429 after the configured retries."""

    def __init__(self, url: str, retry_after: float | None) -> None:
        self.retry_after = retry_after
        super().__init__(url, 429)


class ParseError(AnimeSubInfoError):
    """A page did not have the structure the parser expects."""

    def __init__(self, page: str, reason: str) -> None:
        self.page = page
        super().__init__(f"Could not parse {page}: {reason}")


class DownloadError(AnimeSubInfoError):
    """A download did not return a usable subtitle file."""


class EmptyArchiveError(DownloadError):
    """A downloaded archive holds no files."""
