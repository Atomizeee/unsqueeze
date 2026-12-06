"""Settings, their defaults, and loading them from a TOML config file."""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from fractions import Fraction
from pathlib import Path

VIDEO_EXTS = {".mov", ".mp4", ".m4v", ".mkv"}
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}
RAW_EXTS = {".rw2", ".dng", ".arw", ".cr2", ".cr3", ".nef", ".raf", ".orf", ".srw", ".pef"}

DETECT_MODES = ("all", "flag", "aspect", "flag-or-aspect")


@dataclass
class Settings:
    inputs: list[str] = field(default_factory=list)  # empty = auto-detect SD card
    output: str = ""  # empty = ~/Unsqueezed
    factor: str = "1.33"  # 1.33 / 4/3 / 1.5 / 1.6 / 1.8 / 2.0 ...
    mode: str = "stretch"  # stretch width, or "shrink" height (photos + re-encoded video)
    detect: str = "all"
    aspects: list[str] = field(default_factory=lambda: ["3:2"])
    flag_tag: str = "Anamorphic"
    model: str = ""  # regex on EXIF Model, e.g. "DC-S9"; needs exiftool
    video_method: str = "remux"  # "remux" (lossless) or "reencode"
    video_codec: str = "hevc"  # for reencode: hevc or h264
    crf: int = 18
    jpeg_quality: int = 95
    raw: str = "skip"  # "copy" or "skip"
    unmatched: str = "skip"  # "copy" or "skip": files that don't need desqueezing
    suffix: str = "_desqueezed"
    overwrite: bool = False
    dry_run: bool = False
    jobs: int = 2
    upload: bool = False
    immich_url: str = ""
    immich_api_key: str = ""  # prefer the IMMICH_API_KEY environment variable
    album: str = ""
    delete_after_upload: bool = False

    # ---- derived values -------------------------------------------------
    @property
    def factor_value(self) -> Fraction:
        return parse_factor(self.factor)

    @property
    def aspect_values(self) -> list[float]:
        return [parse_aspect(a) for a in self.aspects]

    @property
    def output_dir(self) -> Path:
        path = Path(self.output).expanduser() if self.output else Path.home() / "Unsqueezed"
        return path.absolute()

    def validate(self) -> None:
        f = self.factor_value
        if not (1 < f <= 3):
            raise ValueError(f"factor must be between 1 and 3 (got {self.factor})")
        _choice("mode", self.mode, ("stretch", "shrink"))
        _choice("detect", self.detect, DETECT_MODES)
        _choice("video_method", self.video_method, ("remux", "reencode"))
        _choice("video_codec", self.video_codec, ("hevc", "h264"))
        _choice("raw", self.raw, ("copy", "skip"))
        _choice("unmatched", self.unmatched, ("copy", "skip"))
        self.aspect_values  # raises on bad input
        if not 1 <= self.jpeg_quality <= 100:
            raise ValueError("jpeg_quality must be 1-100")
        if self.jobs < 1:
            raise ValueError("jobs must be at least 1")


def _choice(name: str, value: str, allowed: tuple[str, ...]) -> None:
    if value not in allowed:
        raise ValueError(f"{name} must be one of {', '.join(allowed)} (got {value!r})")


def parse_factor(text: str | float) -> Fraction:
    """'1.33', '1.33x', '4/3', '4:3' -> Fraction. 1.33 snaps to exactly 4/3."""
    s = str(text).strip().lower().rstrip("x").replace(":", "/")
    try:
        raw = Fraction(s)
    except (ValueError, ZeroDivisionError):
        raise ValueError(f"invalid squeeze factor: {text!r}") from None
    # Snap to a small fraction when it is clearly what was meant
    # (1.33 -> 4/3, 1.8 -> 9/5); otherwise keep it exact (1.55 -> 31/20).
    simple = raw.limit_denominator(12)
    if abs(float(simple) - float(raw)) < 0.004:
        return simple
    return raw.limit_denominator(1000)


def parse_aspect(text: str) -> float:
    s = str(text).strip().replace("/", ":")
    try:
        if ":" in s:
            a, b = s.split(":")
            return float(a) / float(b)
        return float(s)
    except (ValueError, ZeroDivisionError):
        raise ValueError(f"invalid aspect ratio: {text!r} (use e.g. 3:2)") from None


def default_config_path() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "unsqueeze" / "config.toml"


def gui_state_path() -> Path:
    """Where the desktop app remembers its last-used options (never the API key)."""
    return default_config_path().with_name("gui.toml")


def save_toml(data: dict, path: Path) -> None:
    """Minimal TOML writer for flat str/bool/int/list[str] values."""
    import json

    lines = []
    for key, val in data.items():
        if isinstance(val, bool):
            lines.append(f"{key} = {'true' if val else 'false'}")
        elif isinstance(val, int):
            lines.append(f"{key} = {val}")
        elif isinstance(val, list):
            lines.append(f"{key} = [{', '.join(json.dumps(str(v)) for v in val)}]")
        else:
            lines.append(f"{key} = {json.dumps(str(val))}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_config(path: Path | None) -> dict:
    """Read a TOML file and return only known Settings keys."""
    if path is None:
        path = default_config_path()
        if not path.exists():
            return {}
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    known = {f.name for f in fields(Settings)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"unknown key(s) in {path}: {', '.join(sorted(unknown))}")
    if "inputs" in data and isinstance(data["inputs"], str):
        data["inputs"] = [data["inputs"]]
    if "aspects" in data and isinstance(data["aspects"], str):
        data["aspects"] = [data["aspects"]]
    if "factor" in data:
        data["factor"] = str(data["factor"])
    return data
