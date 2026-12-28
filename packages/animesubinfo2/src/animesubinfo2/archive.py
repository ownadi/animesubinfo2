"""Picking a subtitle file out of a downloaded ZIP archive."""

import io
import zipfile
from pathlib import PurePosixPath

from .errors import DownloadError, EmptyArchiveError
from .filename import FilenameParser, VideoFile, as_video, get_parser
from .matching import best_file_index
from .models import SubtitleContent

#: Refuse to unpack members larger than this (subtitles are tiny; bombs are not).
MAX_MEMBER_SIZE = 64 * 1024 * 1024


def is_zip(data: bytes) -> bool:
    return zipfile.is_zipfile(io.BytesIO(data))


def extract_best(
    archive: bytes,
    video: str | VideoFile,
    *,
    parser: FilenameParser | str | None = None,
) -> SubtitleContent:
    """Return the archive member that fits the video best.

    Files are considered at any depth; directory entries never are. When no
    member carries the video's episode number, the choice falls back to the
    release details and finally to the first file.

    Raises:
        EmptyArchiveError: The archive holds no files.
        DownloadError: The data is not a readable ZIP archive.
    """
    reader = get_parser(parser)
    target = as_video(video, reader)
    try:
        with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
            members = [info for info in bundle.infolist() if not info.is_dir()]
            if not members:
                raise EmptyArchiveError("The archive holds no files")
            chosen = members[
                best_file_index(
                    target, [(info.filename, None) for info in members], parser=reader
                )
            ]
            if chosen.file_size > MAX_MEMBER_SIZE:
                raise DownloadError(
                    f"{chosen.filename!r} is implausibly large ({chosen.file_size} bytes)"
                )
            content = bundle.read(chosen)
    except zipfile.BadZipFile as error:
        raise DownloadError(f"Not a valid ZIP archive: {error}") from error
    return SubtitleContent(filename=PurePosixPath(chosen.filename).name, content=content)
