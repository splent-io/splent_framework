"""Sizes as a person reads them, the same way on every page and in every
answer of an API (W14):

    {{ dataset.size | filesize }}     100 bytes, 512 KB, 1.5 MB, 2 GB

Powers of 1024, one decimal at most and none when it is .0, "bytes" under a
kilobyte: the convention of the upload zone's script, so the size a file
shows while it uploads is the one its page shows later.
"""

from __future__ import annotations

UNITS = (("TB", 1024**4), ("GB", 1024**3), ("MB", 1024**2), ("KB", 1024))


def format_size(size) -> str:
    """``size`` bytes in words: "100 bytes", "1.5 MB". "" for None."""
    if size is None:
        return ""
    size = int(size)
    for unit, factor in UNITS:
        if size >= factor:
            text = f"{size / factor:.1f}".removesuffix(".0")
            return f"{text} {unit}"
    return "1 byte" if size == 1 else f"{size} bytes"
