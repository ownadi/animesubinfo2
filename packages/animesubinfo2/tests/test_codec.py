"""Cache codec: every cached model survives a trip through JSON."""

import dataclasses
import json
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, get_args

import pytest

from animesubinfo2 import (
    AnimePage,
    AnimeType,
    Rating,
    SearchPage,
    Subtitle,
    SubtitleFile,
)
from animesubinfo2.cache._codec import _fields, decoder, encode
from animesubinfo2.cache._loader import FeedState
from animesubinfo2.parsers import AnimePageParser, SearchParser, SubtitlePageParser
from fakesite import FIXTURES, fixture

#: Everything the client stores in the cache.
CACHED_MODELS = (SearchPage, AnimePage, Subtitle, FeedState)


def captured(prefix: str) -> list[str]:
    return sorted(path.stem for path in FIXTURES.glob(f"{prefix}_*.html"))


def parsed(name: str) -> Any:
    """The model the client would cache for one captured page."""
    if name.startswith("search_"):
        search = SearchParser()
        search.feed(fixture(name))
        search.close()
        return SearchPage(results=tuple(search.results), page=1, last_page=search.last_page)
    parser = AnimePageParser("a") if name.startswith("anime_") else SubtitlePageParser("a", "s")
    parser.feed(fixture(name))
    parser.close()
    return parser.result()


SUBTITLE = Subtitle(
    anime_slug="naruto-tv",
    slug="naruto-001-someone",
    anime_title="Naruto",
    anime_alt_titles=("ナルト",),
    anime_type=AnimeType.TV,
    episode=1,
    to_episode=None,
    author="someone",
    added_by=None,
    added_at=datetime(2026, 12, 1, 18, 30, tzinfo=timezone.utc),
    updated_at=None,
    rating=Rating(good=3, bad=1),
    files=(SubtitleFile(id=7, filename="naruto 001.ass", format="ASS"),),
    description="Czcionki: https://example.com/fonts.zip",
)


class TestRoundTrip:
    @pytest.mark.parametrize(
        "name", [*captured("search"), *captured("anime"), *captured("subtitle")]
    )
    def test_captured_pages(self, name: str):
        model = parsed(name)

        assert decoder(type(model))(encode(model)) == model

    def test_types_are_restored_not_just_equal_values(self):
        restored = decoder(Subtitle)(encode(SUBTITLE))

        assert restored == SUBTITLE
        assert type(restored.anime_type) is AnimeType
        assert type(restored.added_at) is datetime
        assert restored.added_at.tzinfo is not None
        assert type(restored.anime_alt_titles) is tuple
        assert type(restored.files[0]) is SubtitleFile
        assert type(restored.rating) is Rating

    def test_date_fields_stay_dates(self):
        page = parsed("anime_higurashi_kai")

        restored = decoder(AnimePage)(encode(page))

        assert type(restored.subtitles[0].date) is date

    @pytest.mark.parametrize("state", [FeedState("abc123"), FeedState(None)])
    def test_feed_state(self, state: FeedState):
        assert decoder(FeedState)(encode(state)) == state

    def test_output_is_compact_utf8_json(self):
        raw = encode(SUBTITLE)

        assert "ナルト".encode() in raw
        assert json.loads(raw)["added_at"] == "2026-12-01T18:30:00+00:00"


class TestOlderAndNewerEntries:
    def entry(self, **changes: Any) -> bytes:
        data = json.loads(encode(SUBTITLE))
        for key, value in changes.items():
            if value is ...:
                del data[key]
            else:
                data[key] = value
        return json.dumps(data).encode()

    def test_a_missing_field_takes_the_models_default(self):
        restored = decoder(Subtitle)(self.entry(description=..., files=...))

        assert (restored.description, restored.files) == ("", ())

    def test_an_unknown_field_is_ignored(self):
        assert decoder(Subtitle)(self.entry(added_in_a_later_version=1)) == SUBTITLE

    @pytest.mark.parametrize(
        "changes",
        [
            {"slug": ...},  # required field gone
            {"slug": 5},  # wrong primitive
            {"episode": "1"},
            {"anime_type": "no such type"},
            {"added_at": "yesterday"},
            {"rating": {"good": "many"}},
            {"files": [{"id": 7}]},  # nested required field gone
        ],
    )
    def test_an_entry_that_does_not_fit_the_model_is_rejected(self, changes: dict[str, Any]):
        with pytest.raises((TypeError, ValueError, KeyError)):
            decoder(Subtitle)(self.entry(**changes))

    def test_garbage_is_rejected(self):
        with pytest.raises(ValueError):
            decoder(Subtitle)(b"\x00 not json")


def leaf_kinds(kind: Any) -> set[Any]:
    """Every plain type a model is built from, through dataclasses and generics."""
    if dataclasses.is_dataclass(kind):
        return set().union(*(leaf_kinds(field) for field in _fields(kind).values()))
    arguments = [arg for arg in get_args(kind) if arg not in (type(None), ...)]
    if arguments:
        return set().union(*(leaf_kinds(argument) for argument in arguments))
    return {kind}


class TestCoverage:
    @pytest.mark.parametrize("model", CACHED_MODELS)
    def test_every_field_of_every_cached_model_can_be_decoded(self, model: type):
        """Fails when a model gains a kind of field `_build` has no branch for."""
        assert leaf_kinds(model) <= {str, int, bool, date, datetime, AnimeType}

    def test_an_unsupported_kind_of_field_fails_loudly(self):
        @dataclass
        class Odd:
            values: dict[str, int]

        with pytest.raises(TypeError, match="cannot decode"):
            decoder(Odd)(encode(Odd({"a": 1})))
