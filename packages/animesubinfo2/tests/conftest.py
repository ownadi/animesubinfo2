"""Shared fixtures."""

import os

import httpx
import pytest

from animesubinfo2.filename import _parser
from fakesite import FakeSite

PARSERS = ("anitomy-ng", "anitopy", "aniparse")

#: Run the whole suite on one parser: ``ANIMESUBINFO2_TEST_PARSER=anitopy pytest``.
_FORCED = os.environ.get("ANIMESUBINFO2_TEST_PARSER")
if _FORCED:
    if _FORCED not in PARSERS:
        raise pytest.UsageError(f"ANIMESUBINFO2_TEST_PARSER must be one of {PARSERS}")
    _parser.AUTO_ORDER = (_FORCED,)
    _parser._auto.cache_clear()  # pyright: ignore[reportPrivateUsage]


@pytest.fixture
def site() -> FakeSite:
    return FakeSite()


@pytest.fixture(autouse=True)
def no_real_requests(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Only tests marked ``live`` may reach the network.

    Offline tests talk to `FakeSite` through a mock transport; this makes one
    that forgets to (a bare ``AnimeSubInfo()``) fail instead of quietly
    calling the real site.
    """
    if request.node.get_closest_marker("live"):
        return

    async def refuse(self: httpx.AsyncHTTPTransport, outgoing: httpx.Request) -> httpx.Response:
        raise AssertionError(f"an offline test tried a real request to {outgoing.url}")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
