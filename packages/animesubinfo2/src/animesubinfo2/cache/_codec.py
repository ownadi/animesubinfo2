"""JSON (de)serialisation of cached pages.

Cache values are plain JSON rather than pickles, so a tampered cache file can
at worst produce a decoding error.

Decoding follows the type hints of the model dataclasses, so a new field needs
no change here; a new *kind* of field (anything `_build` does not list) does.
Bump `SCHEMA_VERSION` whenever cached entries of the old shape should no
longer be used, e.g. a renamed field or a new one that old entries lack; they
are then simply never read again.
"""

import dataclasses
import json
import types
from collections.abc import Callable
from datetime import date, datetime
from enum import Enum
from functools import cache
from typing import Any, TypeVar, Union, get_args, get_origin, get_type_hints

T = TypeVar("T")

SCHEMA_VERSION = 1


def _default(value: object) -> str:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"cannot serialise {type(value).__name__}")


def encode(model: Any) -> bytes:
    """Serialise any of the model dataclasses."""
    return json.dumps(
        dataclasses.asdict(model), default=_default, ensure_ascii=False, separators=(",", ":")
    ).encode()


def decoder(model: type[T]) -> Callable[[bytes], T]:
    """The inverse of `encode` for one model dataclass."""

    def decode(raw: bytes) -> T:
        return _build(model, json.loads(raw))

    return decode


@cache
def _fields(model: type) -> dict[str, Any]:
    """Field name -> declared type, for one dataclass."""
    hints = get_type_hints(model)
    return {field.name: hints[field.name] for field in dataclasses.fields(model)}


def _build(kind: Any, value: Any) -> Any:
    """Turn a JSON value back into the declared type `kind`."""
    if get_origin(kind) in (Union, types.UnionType):  # X | None
        if value is None:
            return None
        (kind,) = (arg for arg in get_args(kind) if arg is not type(None))
    if get_origin(kind) is tuple:  # tuple[X, ...]
        (item_kind, _) = get_args(kind)
        return tuple(_build(item_kind, item) for item in value)
    if isinstance(kind, type) and dataclasses.is_dataclass(kind):
        fields = _fields(kind)
        # Fields missing from the entry fall back to the model's defaults.
        return kind(**{name: _build(fields[name], value[name]) for name in fields if name in value})
    if kind is datetime or kind is date:
        return kind.fromisoformat(value)
    if isinstance(kind, type) and issubclass(kind, Enum):
        return kind(value)
    if kind in (str, int, bool):
        if not isinstance(value, kind):
            raise TypeError(f"expected {kind.__name__}, found {type(value).__name__}")
        return value
    raise TypeError(f"cannot decode a field declared as {kind!r}")
