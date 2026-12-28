"""Persistent cache storage backed by SQLite.

Requires the ``cache`` extra: ``pip install animesubinfo2[cache]``.
"""

import asyncio
import time
from collections.abc import Callable
from os import PathLike
from pathlib import Path
from types import TracebackType
from typing import Self

try:
    import aiosqlite
except ImportError as error:  # pragma: no cover - exercised only without the extra
    raise ImportError(
        "SqliteCache needs aiosqlite; install it with `pip install animesubinfo2[cache]`"
    ) from error

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    key        TEXT PRIMARY KEY,
    value      BLOB NOT NULL,
    expires_at REAL NOT NULL
) WITHOUT ROWID
"""


class SqliteCache:
    """Cache storage in a single SQLite file.

    SQLite has no expiry of its own: every row carries the time it expires at,
    reads skip rows past it, and such rows are deleted when the database is
    opened (on first use) and then every `purge_interval` seconds as entries
    are written, so the file stays bounded however long the process runs.
    Close it with `close()` or use it as an async context manager::

        async with SqliteCache("~/.cache/animesubinfo2.db") as cache:
            async with AnimeSubInfo(cache=cache) as client:
                ...
    """

    def __init__(
        self,
        path: str | PathLike[str],
        *,
        purge_interval: float = 3600.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._path = Path(path).expanduser()
        self._purge_interval = purge_interval
        self._purged_at = 0.0
        # Wall-clock time, because entries outlive the process.
        self._clock = clock
        self._connection: aiosqlite.Connection | None = None
        self._open_lock = asyncio.Lock()

    async def get(self, key: str) -> bytes | None:
        connection = await self._connect()
        async with connection.execute(
            "SELECT value FROM entries WHERE key = ? AND expires_at > ?",
            (key, self._clock()),
        ) as cursor:
            row = await cursor.fetchone()
        return bytes(row[0]) if row else None

    async def set(self, key: str, value: bytes, ttl: float) -> None:
        connection = await self._connect()
        now = self._clock()
        await connection.execute(
            "INSERT INTO entries (key, value, expires_at) VALUES (?, ?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value, "
            "expires_at = excluded.expires_at",
            (key, value, now + ttl),
        )
        if now - self._purged_at >= self._purge_interval:
            await self._purge(connection, now)
        await connection.commit()

    async def delete(self, key: str) -> None:
        connection = await self._connect()
        await connection.execute("DELETE FROM entries WHERE key = ?", (key,))
        await connection.commit()

    async def clear(self) -> None:
        connection = await self._connect()
        await connection.execute("DELETE FROM entries")
        await connection.commit()

    async def close(self) -> None:
        async with self._open_lock:
            if self._connection is not None:
                await self._connection.close()
                self._connection = None

    async def __aenter__(self) -> Self:
        await self._connect()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()

    async def _connect(self) -> aiosqlite.Connection:
        if self._connection is not None:
            return self._connection
        async with self._open_lock:
            if self._connection is None:
                self._path.parent.mkdir(parents=True, exist_ok=True)
                connection = await aiosqlite.connect(self._path)
                try:
                    await connection.execute("PRAGMA journal_mode = WAL")
                    await connection.execute("PRAGMA busy_timeout = 5000")
                    await connection.execute(_SCHEMA)
                    await self._purge(connection, self._clock())
                    await connection.commit()
                except BaseException:
                    await connection.close()
                    raise
                self._connection = connection
            return self._connection

    async def _purge(self, connection: aiosqlite.Connection, now: float) -> None:
        """Delete expired rows; the caller commits."""
        await connection.execute("DELETE FROM entries WHERE expires_at <= ?", (now,))
        self._purged_at = now
