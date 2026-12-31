"""Several files in one download.

::

    return send_archive("essays.zip", [("One/report.pdf", Path(...)), ("One/notes.md", text)])

The names may come from people: whatever a system does not take in a name is
replaced, and none gets out of the folder it is opened in.
"""

from __future__ import annotations

import os
import re
import tempfile
import unicodedata
import zipfile
from collections.abc import Iterable
from pathlib import Path

from flask import send_file

#: What Windows does not take, nor any system a folder.
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\..*)?$", re.IGNORECASE)
#: Its content does not shrink, so no time is spent in it.
_PACKED = {
    *(".zip", ".gz", ".7z", ".rar", ".docx", ".xlsx", ".pptx", ".odt"),
    *(".pdf", ".png", ".jpg", ".jpeg", ".webp", ".mp3", ".mp4", ".webm"),
}


def safe_name(name: str, longest: int = 100) -> str:
    """``name`` as one part of a path that any system takes."""
    name = _BAD.sub("_", unicodedata.normalize("NFC", str(name)))
    stem, extension = os.path.splitext(name.strip())
    if len(extension) > 12:
        stem, extension = stem + extension, ""
    name = (stem[: longest - len(extension)].strip() + extension).rstrip(". ")
    return f"_{name}" if not name or _RESERVED.match(name) else name


def write_archive(file, entries: Iterable[tuple[str, Path | bytes | str]]) -> None:
    """Write a zip with ``entries``, whose names have ``/`` between folders.
    One that repeats gets a number. A file that is not there any more is
    listed in ``MISSING.txt`` and the rest goes."""
    taken, missing = set(), []
    with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in entries:
            name = _free("/".join(safe_name(p) for p in name.split("/") if p), taken)
            if isinstance(content, (bytes, str)):
                archive.writestr(name, content)
                continue
            packed = Path(name).suffix.lower() in _PACKED
            try:
                archive.write(content, name, zipfile.ZIP_STORED if packed else None)
            except FileNotFoundError:
                missing.append(name)
        if missing:
            archive.writestr(_free("MISSING.txt", taken), "\n".join(missing) + "\n")


def send_archive(name: str, entries: Iterable[tuple[str, Path | bytes | str]]):
    """The answer that downloads ``entries`` in one zip. It is written on disk
    first, so its size is not in memory."""
    file = tempfile.TemporaryFile()  # noqa: SIM115 - the answer closes it
    try:
        write_archive(file, entries)
        file.seek(0)
        answer = send_file(
            file, "application/zip", as_attachment=True, download_name=name
        )
    except BaseException:
        file.close()
        raise
    answer.headers["Cache-Control"] = "private, no-store"
    return answer


def _free(name: str, taken: set[str]) -> str:
    stem, extension = os.path.splitext(name)
    free, number = name, 1
    while free.lower() in taken:
        number += 1
        free = f"{stem} ({number}){extension}"
    taken.add(free.lower())
    return free
