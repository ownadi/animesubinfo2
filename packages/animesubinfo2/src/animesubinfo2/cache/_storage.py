"""The storage interface custom cache backends implement."""

from typing import Protocol, runtime_checkable


@runtime_checkable
class CacheStorage(Protocol):
    """Key-value storage with per-entry expiry.

    Keys are short ASCII strings and values are opaque bytes; the client owns
    both formats. Implementations only have to honour the time to live: an
    entry must stop being returned once `ttl` seconds have passed since it was
    stored. The client never closes a storage it was given.
    """

    async def get(self, key: str) -> bytes | None:
        """Return the stored value, or None if absent or expired."""
        ...

    async def set(self, key: str, value: bytes, ttl: float) -> None:
        """Store `value` under `key` for `ttl` seconds, replacing any entry."""
        ...

    async def delete(self, key: str) -> None:
        """Remove the entry if it exists."""
        ...
