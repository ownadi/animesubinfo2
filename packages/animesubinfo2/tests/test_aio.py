"""asyncio helpers."""

import asyncio

import pytest

from animesubinfo2._aio import gather_all


async def test_gather_all_cancels_siblings_on_failure():
    cancelled = asyncio.Event()

    async def slow() -> None:
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async def failing() -> None:
        await asyncio.sleep(0)
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        await gather_all([slow(), failing()])

    assert cancelled.is_set()
