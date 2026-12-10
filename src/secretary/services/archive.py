"""Where sent documents are kept: Archive/<Client>/<Project>/<Year>/<Ref>.*"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

from secretary.db.session import data_dir

_BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)
}
MAX_PART = 60  # keeps full paths well under Windows' 260-character limit


def archive_root() -> Path:
    return data_dir() / "archive"


def safe_name(text: str) -> str:
    """Make text usable as one Windows file or folder name (Arabic is fine)."""
    name = _BAD_CHARS.sub("_", text).strip(" .")[:MAX_PART].strip(" .")
    if not name:
        return "_"
    if name.split(".")[0].upper() in _RESERVED:
        name = f"_{name}"
    return name


def relative_paths(
    client_name: str | None,
    project_name: str,
    date: dt.date,
    ref: str,
    source_ext: str = "docx",
) -> tuple[str, str]:
    """(letter source, pdf) paths relative to the archive root, with forward slashes."""
    folder = "/".join(
        [safe_name(client_name or "No client"), safe_name(project_name), str(date.year)]
    )
    stem = safe_name(ref)
    return f"{folder}/{stem}.{source_ext}", f"{folder}/{stem}.pdf"


def absolute(relative: str) -> Path:
    return archive_root() / relative
