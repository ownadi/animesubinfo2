"""HTTP access: concurrency cap, rate limits, retries and error mapping."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager

import httpx

from .config import ClientConfig
from .errors import NotFoundError, RateLimitedError, RequestError, ResponseError
from .throttle import RateLimiter

_RETRYABLE = frozenset({500, 502, 503, 504})


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds from a numeric ``Retry-After`` header, if the server sent one."""
    try:
        return max(0.0, float(response.headers["retry-after"]))
    except (KeyError, ValueError):
        return None


class HttpTransport:
    """Sends GET requests on behalf of one client.

    Every request holds a slot of the client's semaphore for as long as its
    response is open, and passes the rate limiter(s) right before being sent.
    """

    def __init__(
        self,
        config: ClientConfig,
        client: httpx.AsyncClient | None = None,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._config = config
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(timeout=config.timeout)
        self._headers = {"User-Agent": config.user_agent, "Accept-Language": "pl"}
        self._base_url = config.base_url.rstrip("/")
        self._sleep = sleep
        self._semaphore = asyncio.Semaphore(config.concurrency)
        self._limiter = RateLimiter(config.rate_limit) if config.rate_limit else None
        self._download_limiter = (
            RateLimiter(config.download_rate_limit) if config.download_rate_limit else None
        )

    def url(self, path: str) -> str:
        return f"{self._base_url}/{path.lstrip('/')}"

    @asynccontextmanager
    async def stream(
        self,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        download: bool = False,
        follow_redirects: bool = True,
    ) -> AsyncIterator[httpx.Response]:
        """Open a streamed response; raises for any status of 400 and above."""
        async with self._semaphore:
            response = await self._send(path, params, download, follow_redirects)
            try:
                yield response
            finally:
                await response.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def _send(
        self,
        path: str,
        params: Mapping[str, str | int] | None,
        download: bool,
        follow_redirects: bool,
    ) -> httpx.Response:
        url = self.url(path)
        attempt = 0
        while True:
            if download and self._download_limiter is not None:
                await self._download_limiter.acquire()
            if self._limiter is not None:
                await self._limiter.acquire()

            request = self._client.build_request(
                "GET", url, params=params, headers=self._headers
            )
            can_retry = attempt < self._config.max_retries
            backoff = self._config.retry_backoff * 2**attempt
            try:
                response = await self._client.send(
                    request, stream=True, follow_redirects=follow_redirects
                )
            except httpx.TransportError as error:
                if not can_retry:
                    raise RequestError(url, str(error) or type(error).__name__) from error
                await self._sleep(backoff)
                attempt += 1
                continue

            status = response.status_code
            if status < 400:
                return response

            wait = _retry_after(response)
            await response.aclose()
            if status == 404:
                raise NotFoundError(url, status)
            if status == 429:
                delay = wait if wait is not None else backoff
                if not can_retry or delay > self._config.max_retry_after:
                    raise RateLimitedError(url, wait)
            elif status in _RETRYABLE and can_retry:
                delay = backoff
            else:
                raise ResponseError(url, status)
            await self._sleep(delay)
            attempt += 1
