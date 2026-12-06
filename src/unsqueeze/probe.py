"""Reading dimensions and metadata from media files."""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from .tools import find_tool, require_tool, run


@dataclass
class VideoInfo:
    codec: str
    width: int
    height: int
    sar: Fraction  # sample (pixel) aspect ratio currently stored in the file

    @property
    def ratio(self) -> float:
        return self.width / self.height if self.height else 0.0


def _parse_ratio(text: str | None) -> Fraction:
    if not text or text in ("0:1", "N/A"):
        return Fraction(1)
    try:
        num, den = text.split(":")
        value = Fraction(int(num), int(den))
        return value if value > 0 else Fraction(1)
    except (ValueError, ZeroDivisionError):
        return Fraction(1)


def probe_video(path: Path) -> VideoInfo:
    ffprobe = require_tool("ffprobe")
    result = run(
        [
            ffprobe, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_name,width,height,sample_aspect_ratio",
            "-of", "json", str(path),
        ]
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr.strip()}")
    streams = json.loads(result.stdout or "{}").get("streams") or []
    if not streams:
        raise RuntimeError("no video stream found")
    s = streams[0]
    return VideoInfo(
        codec=s.get("codec_name", ""),
        width=int(s.get("width", 0)),
        height=int(s.get("height", 0)),
        sar=_parse_ratio(s.get("sample_aspect_ratio")),
    )


def read_exif_batch(paths: list[Path], tags: list[str], chunk: int = 200) -> dict[str, dict]:
    """Read tags from many files with a few exiftool calls.

    Returns {normalised source path: {tag: value}}. Returns {} when exiftool
    isn't installed, so callers must treat metadata as optional.
    """
    exiftool = find_tool("exiftool")
    if not exiftool or not paths:
        return {}
    out: dict[str, dict] = {}
    for i in range(0, len(paths), chunk):
        part = paths[i : i + chunk]
        # An argfile avoids command-line length limits on Windows and handles
        # non-ASCII file names consistently on every platform.
        fd, argfile = tempfile.mkstemp(suffix=".args", text=True)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write("\n".join(str(p) for p in part) + "\n")
            cmd = [exiftool, "-charset", "filename=utf8", "-j", "-s", "-m", "-q", "-q", "-fast2"]
            cmd += [f"-{t}" for t in tags]
            cmd += ["-@", argfile]
            result = run(cmd)
        finally:
            try:
                os.unlink(argfile)
            except OSError:
                pass
        try:
            records = json.loads(result.stdout or "[]")
        except json.JSONDecodeError:
            continue
        for rec in records:
            src = rec.pop("SourceFile", None)
            if src:
                out[norm(src)] = rec
    return out


def norm(p: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(p)))
