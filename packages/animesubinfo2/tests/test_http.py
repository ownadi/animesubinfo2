"""Transport behaviour: retries, error mapping, limits."""

import asyncio

import httpx
import pytest

from animesubinfo2 import (
    ClientConfig,
    NotFoundError,
    RateLimit,
    RateLimitedError,
    RequestError,
    ResponseError,
)
from animesubinfo2._http import HttpTransport

FAST = ClientConfig(rate_limit=None, download_rate_limit=None, retry_backoff=0.5)


def transport(handler, config: ClientConfig = FAST):
    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return HttpTransport(config, client, sleep=sleep), sleeps


def sequence(*responses: httpx.Response | Exception):
    """A handler answering with the given responses in order."""
    pending = list(responses)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        response = pending.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    return handler, seen


async def test_sends_configured_headers_and_absolute_url():
    handler, seen = sequence(httpx.Response(200, text="ok"))
    http, _ = transport(handler, ClientConfig(rate_limit=None, user_agent="tests/1.0"))

    async with http.stream("szukaj", params={"q": "naruto"}) as response:
        assert await response.aread() == b"ok"

    assert str(seen[0].url) == "https://animesub.info/szukaj?q=naruto"
    assert seen[0].headers["user-agent"] == "tests/1.0"


async def test_not_found():
    handler, seen = sequence(httpx.Response(404))
    http, sleeps = transport(handler)

    with pytest.raises(NotFoundError) as error:
        async with http.stream("anime/missing"):
            pass

    assert error.value.status_code == 404
    assert error.value.url == "https://animesub.info/anime/missing"
    assert len(seen) == 1 and sleeps == []


async def test_client_errors_are_not_retried():
    handler, seen = sequence(httpx.Response(403))
    http, _ = transport(handler)

    with pytest.raises(ResponseError) as error:
        async with http.stream("anime/x"):
            pass

    assert error.value.status_code == 403
    assert len(seen) == 1


async def test_server_errors_are_retried_with_backoff():
    handler, seen = sequence(httpx.Response(503), httpx.Response(502), httpx.Response(200))
    http, sleeps = transport(handler)

    async with http.stream("anime/x") as response:
        assert response.status_code == 200

    assert len(seen) == 3
    assert sleeps == [0.5, 1.0]


async def test_server_error_after_retries_are_exhausted():
    handler, seen = sequence(*[httpx.Response(500)] * 3)
    http, _ = transport(handler)

    with pytest.raises(ResponseError) as error:
        async with http.stream("anime/x"):
            pass

    assert error.value.status_code == 500
    assert len(seen) == 3  # the first attempt plus max_retries


async def test_transport_errors_are_retried_then_wrapped():
    handler, seen = sequence(httpx.ConnectError("refused"), httpx.Response(200))
    http, _ = transport(handler)
    async with http.stream("anime/x") as response:
        assert response.status_code == 200
    assert len(seen) == 2

    handler, _ = sequence(*[httpx.ReadTimeout("slow")] * 3)
    http, _ = transport(handler)
    with pytest.raises(RequestError) as error:
        async with http.stream("anime/x"):
            pass
    assert isinstance(error.value.__cause__, httpx.ReadTimeout)


async def test_rate_limited_waits_as_long_as_the_server_asks():
    handler, seen = sequence(
        httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(200)
    )
    http, sleeps = transport(handler)

    async with http.stream("anime/x/napisy/y/pobierz", download=True) as response:
        assert response.status_code == 200

    assert sleeps == [7.0]
    assert len(seen) == 2


async def test_rate_limited_gives_up_when_the_wait_is_too_long():
    handler, seen = sequence(httpx.Response(429, headers={"retry-after": "3600"}))
    http, sleeps = transport(handler)

    with pytest.raises(RateLimitedError) as error:
        async with http.stream("anime/x"):
            pass

    assert error.value.retry_after == 3600
    assert sleeps == [] and len(seen) == 1


async def test_rate_limited_after_retries_are_exhausted():
    handler, _ = sequence(*[httpx.Response(429)] * 3)
    http, sleeps = transport(handler)

    with pytest.raises(RateLimitedError) as error:
        async with http.stream("anime/x"):
            pass

    assert error.value.retry_after is None
    assert sleeps == [0.5, 1.0]


async def test_redirects_can_be_left_unfollowed():
    handler, _ = sequence(httpx.Response(301, headers={"location": "/anime/a/napisy/b"}))
    http, _ = transport(handler)

    async with http.stream("szukaj.php", follow_redirects=False) as response:
        assert response.status_code == 301


async def test_semaphore_caps_requests_in_flight():
    in_flight = 0
    peak = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight, peak
        in_flight += 1
        peak = max(peak, in_flight)
        await asyncio.sleep(0.01)
        in_flight -= 1
        return httpx.Response(200)

    http, _ = transport(handler, ClientConfig(rate_limit=None, concurrency=3))

    async def fetch() -> None:
        async with http.stream("anime/x"):
            pass

    await asyncio.gather(*(fetch() for _ in range(12)))

    assert peak == 3


async def test_slot_is_held_until_the_response_is_closed():
    http, _ = transport(lambda request: httpx.Response(200), ClientConfig(rate_limit=None, concurrency=1))
    order: list[str] = []

    async def first() -> None:
        async with http.stream("a"):
            order.append("first open")
            await asyncio.sleep(0.01)
            order.append("first closing")

    async def second() -> None:
        await asyncio.sleep(0)
        async with http.stream("b"):
            order.append("second open")

    await asyncio.gather(first(), second())

    assert order == ["first open", "first closing", "second open"]


async def test_rate_limits_apply_per_kind_of_request():
    stamps: list[tuple[str, float]] = []
    loop = asyncio.get_running_loop()

    def handler(request: httpx.Request) -> httpx.Response:
        stamps.append((request.url.path, loop.time()))
        return httpx.Response(200)

    config = ClientConfig(
        rate_limit=RateLimit(100, 1.0), download_rate_limit=RateLimit(2, 0.05), concurrency=10
    )
    http = HttpTransport(config, httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    async def fetch(path: str, download: bool) -> None:
        async with http.stream(path, download=download):
            pass

    started = loop.time()
    await asyncio.gather(
        *(fetch("/page", False) for _ in range(6)), *(fetch("/file", True) for _ in range(4))
    )

    pages = [at - started for path, at in stamps if path == "/page"]
    files = sorted(at - started for path, at in stamps if path == "/file")
    assert max(pages) < 0.04  # pages are not held back by the download limit
    assert files[2] >= 0.045  # the third download waits for the window


async def test_owned_http_client_is_closed():
    http = HttpTransport(FAST)
    await http.aclose()

    with pytest.raises(RuntimeError):
        async with http.stream("anime/x"):
            pass


async def test_injected_http_client_is_left_open():
    client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(200)))
    http = HttpTransport(FAST, client)

    await http.aclose()

    assert not client.is_closed
    await client.aclose()


async def test_offline_tests_cannot_reach_the_network():
    """The guard in conftest: a client without a mock transport is refused."""
    http = HttpTransport(FAST)

    with pytest.raises(AssertionError, match="real request to https://animesub.info/szukaj"):
        async with http.stream("szukaj", params={"q": "naruto"}):
            pass
    await http.aclose()
