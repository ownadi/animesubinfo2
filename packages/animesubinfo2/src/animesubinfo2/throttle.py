"""Client-side rate limiting."""

import asyncio
import time
from collections import deque
from collections.abc import Awaitable, Callable

from .config import RateLimit


class RateLimiter:
    """Sliding-window limiter: at most N acquisitions in any `per` seconds.

    Waiters are served in arrival order. The clock and sleep function are
    injectable so tests can run without real time passing.
    """

    def __init__(
        self,
        limit: RateLimit,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._limit = limit
        self._clock = clock
        self._sleep = sleep
        self._stamps: deque[float] = deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Wait until one more request fits in the window, then claim it."""
        # Holding the lock while sleeping is what keeps waiters in FIFO order.
        async with self._lock:
            while True:
                now = self._clock()
                horizon = now - self._limit.per
                while self._stamps and self._stamps[0] <= horizon:
                    self._stamps.popleft()
                if len(self._stamps) < self._limit.requests:
                    self._stamps.append(now)
                    return
                await self._sleep(self._stamps[0] + self._limit.per - now)
