import asyncio

import pytest

from animesubinfo2 import RateLimit
from animesubinfo2.throttle import RateLimiter


class FakeTime:
    """A clock that only moves when the limiter sleeps."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


async def test_allows_burst_up_to_the_limit_without_waiting():
    time = FakeTime()
    limiter = RateLimiter(RateLimit(3, 1.0), clock=time.clock, sleep=time.sleep)

    for _ in range(3):
        await limiter.acquire()

    assert time.sleeps == []


async def test_waits_until_the_window_frees_a_slot():
    time = FakeTime()
    limiter = RateLimiter(RateLimit(2, 10.0), clock=time.clock, sleep=time.sleep)

    await limiter.acquire()
    time.now = 4.0
    await limiter.acquire()
    await limiter.acquire()  # must wait for the first stamp (t=0) to expire

    assert time.sleeps == [6.0]
    assert time.now == 10.0


async def test_never_exceeds_the_limit_in_any_window():
    time = FakeTime()
    limiter = RateLimiter(RateLimit(5, 1.0), clock=time.clock, sleep=time.sleep)
    stamps: list[float] = []

    async def worker() -> None:
        await limiter.acquire()
        stamps.append(time.now)

    await asyncio.gather(*(worker() for _ in range(23)))

    assert len(stamps) == 23
    for start in stamps:
        assert sum(1 for stamp in stamps if start <= stamp < start + 1.0) <= 5


@pytest.mark.parametrize("limit", [(0, 1.0), (1, 0.0), (-1, 1.0)])
def test_rejects_nonsensical_limits(limit: tuple[int, float]):
    with pytest.raises(ValueError):
        RateLimit(*limit)
