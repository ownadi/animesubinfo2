"""Adapter for anitomy-ng, a Rust port of Anitomy with Python bindings."""

from ._parser import ParserAdapter
from ._video import VideoFile, first_int, strip_extension


class AnitomyNgParser(ParserAdapter):
    """Parses with `anitomy-ng <https://pypi.org/project/anitomy-ng/>`_."""

    name = "anitomy-ng"

    def __init__(self) -> None:
        try:
            import anitomy_ng
        except ImportError as error:
            raise ImportError(
                "AnitomyNgParser needs the anitomy-ng package: `pip install anitomy-ng`"
            ) from error
        self._parse = anitomy_ng.parse

    def read(self, filename: str) -> VideoFile:
        # Elements come in file-name order, several per kind when the name
        # repeats one (an episode range, two sources).
        found: dict[str, list[str]] = {}
        for element in self._parse(filename):
            found.setdefault(element.kind.value, []).append(element.value)

        def every(kind: str) -> tuple[str, ...]:
            return tuple(value for value in found.get(kind, ()) if value)

        extension = next(iter(every("file_extension")), None)
        return VideoFile(
            title=next(iter(every("title")), "").strip(),
            episode=first_int(every("episode")),
            season=first_int(every("season")),
            year=first_int(every("year")),
            types=every("type"),
            name=strip_extension(filename, extension),
            release_groups=every("release_group"),
            checksums=every("file_checksum"),
            sources=every("source"),
            resolutions=every("video_resolution"),
            video_terms=every("video_term"),
            audio_terms=every("audio_term"),
        )
