"""The add-on's logic, free of Kodi's modules."""

import json
import re
from collections.abc import Iterable
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import unquote, urlsplit

from animesubinfo2 import (
    AnimeSubInfo,
    Rating,
    SubtitleContent,
    SubtitleMatch,
    VideoFile,
    select_file,
)

#: anitomy-ng is a native extension, which an add-on for all platforms cannot carry.
PARSER = "anitopy"

_URL_SCHEMES = ("http://", "https://", "dav://", "davs://", "ftp://", "ftps://")


def file_name(path: str) -> str:
    """The file name in a path as Kodi's player reports it."""
    if path.startswith("plugin://"):
        return ""
    if path.startswith("stack://"):  # one video split into several files
        path = path.removeprefix("stack://").split(" , ")[0]
    if path.startswith(_URL_SCHEMES):
        # Kodi appends request headers to URLs after a pipe.
        path = unquote(urlsplit(path.split("|")[0]).path)
    return re.split(r"[\\/]", path)[-1]


def candidates(name: str, library: VideoFile, typed: str = "") -> list[VideoFile]:
    """Descriptions of the video to search with, in the order to try them.

    Args:
        name: Name of the playing file.
        library: What Kodi itself knows about the video; may be blank.
        typed: The text of a manual search.
    """
    playing = VideoFile.parse(name, PARSER)
    if playing.episode is None:
        playing = replace(playing, episode=library.episode)

    if typed:
        wanted = VideoFile.parse(typed, PARSER)
        # The release details still come from the file: they rank the results.
        described = replace(
            playing, title=wanted.title or typed, season=wanted.season, year=wanted.year
        )
        if wanted.episode is not None:
            found = [replace(described, episode=wanted.episode)]
        else:
            found = [described, replace(described, episode=None)]
    else:
        known = replace(
            playing,
            title=library.title,
            season=library.season,
            year=library.year,
            episode=library.episode if library.episode is not None else playing.episode,
        )
        found = [playing, known]

    unique: list[VideoFile] = []
    for video in found:
        if video.title and video not in unique:
            unique.append(video)
    return unique


async def search(
    client: AnimeSubInfo, videos: Iterable[VideoFile]
) -> tuple[VideoFile, list[SubtitleMatch]] | None:
    """Matches of the first description that has any, best first."""
    for video in videos:
        matches = await client.find_matches(video)
        if matches:
            return video, matches
    return None


def stars(rating: Rating) -> int:
    """Votes as the 0-5 rating Kodi shows; 0 means there are none."""
    if not rating.total:
        return 0
    return round((5 * rating.good + 3 * rating.average + rating.bad) / rating.total)


def describe(match: SubtitleMatch, video: VideoFile) -> str:
    """One line telling a result apart from the others."""
    subtitle = match.subtitle
    parts = [subtitle.author, subtitle.date.isoformat()]
    if subtitle.files:
        file = select_file(video, subtitle.files, parser=PARSER)
        parts.append(file.release or file.filename)
    return " · ".join(part for part in parts if part)


def dump_video(video: VideoFile) -> str:
    return json.dumps(asdict(video), ensure_ascii=False, separators=(",", ":"))


def load_video(text: str) -> VideoFile:
    fields: dict[str, Any] = json.loads(text)
    for key, value in fields.items():
        if isinstance(value, list):
            fields[key] = tuple(value)  # pyright: ignore[reportUnknownArgumentType]
    return VideoFile(**fields)


def to_utf8(content: bytes) -> bytes:
    """Re-encode text in the Polish Windows code page as UTF-8.

    Kodi reads anything that is not UTF-8 in the code page of its interface
    language, which garbles Polish letters unless that language is Polish.
    """
    if b"\0" in content:  # binary, or UTF-16
        return content
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return content.decode("cp1250").encode("utf-8")
        except UnicodeDecodeError:
            pass
    return content


def save(subtitle: SubtitleContent, directory: Path) -> Path:
    """Write a subtitle where Kodi can pick it up, replacing the previous one.

    Kodi copies the file under the video's name, so only the extension matters.
    """
    extension = PurePosixPath(subtitle.filename).suffix.lower() or ".txt"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"subtitle{extension}"
    path.write_bytes(to_utf8(subtitle.content))
    return path
