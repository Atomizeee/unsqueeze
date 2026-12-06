"""Finding memory cards and media files."""

from __future__ import annotations

import os
import string
import sys
from pathlib import Path

from .settings import PHOTO_EXTS, RAW_EXTS, VIDEO_EXTS


def candidate_volumes() -> list[Path]:
    """Mounted removable-looking volumes on this OS."""
    vols: list[Path] = []
    if sys.platform == "win32":
        for letter in string.ascii_uppercase:
            root = Path(f"{letter}:\\")
            try:
                if root.exists():
                    vols.append(root)
            except OSError:
                continue
    elif sys.platform == "darwin":
        vols += _children(Path("/Volumes"))
    else:
        user = os.environ.get("USER", "")
        for base in (Path("/media") / user, Path("/run/media") / user, Path("/media"), Path("/mnt")):
            vols += _children(base)
    return vols


def _children(base: Path) -> list[Path]:
    try:
        return sorted(p for p in base.iterdir() if p.is_dir())
    except OSError:
        return []


def find_memory_cards() -> list[Path]:
    """Every mounted volume that has a DCIM folder, returned as the DCIM path."""
    cards = []
    for vol in candidate_volumes():
        dcim = vol / "DCIM"
        try:
            if dcim.is_dir():
                cards.append(dcim)
        except OSError:
            continue
    return cards


def gather_media(roots: list[Path], exclude: Path | None = None) -> list[Path]:
    """All supported files under the roots, sorted, without duplicates."""
    exts = VIDEO_EXTS | PHOTO_EXTS | RAW_EXTS
    seen: set[str] = set()
    files: list[Path] = []
    excl = os.path.normcase(str(exclude.resolve())) if exclude else None
    for root in roots:
        # Absolute paths mean no argument we pass to ffmpeg/exiftool can ever
        # start with "-" and be mistaken for an option.
        root = Path(root).absolute()
        if root.is_file():
            items = [root]
        else:
            items = (p for p in root.rglob("*") if p.is_file())
        for p in items:
            if p.name.startswith("._"):  # macOS resource-fork junk on FAT/exFAT cards
                continue
            if "\n" in str(p) or "\r" in str(p):
                continue  # line breaks would split exiftool's argument file
            if p.suffix.lower() not in exts:
                continue
            key = os.path.normcase(str(p.resolve()))
            if excl and (key == excl or key.startswith(excl + os.sep)):
                continue
            if key not in seen:
                seen.add(key)
                files.append(p)
    return sorted(files, key=lambda p: (str(p.parent).lower(), p.name.lower()))


def kind_of(path: Path) -> str:
    ext = path.suffix.lower()
    if ext in VIDEO_EXTS:
        return "video"
    if ext in PHOTO_EXTS:
        return "photo"
    if ext in RAW_EXTS:
        return "raw"
    return "other"
