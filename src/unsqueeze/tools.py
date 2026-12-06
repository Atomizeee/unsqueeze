"""Locating and running the external tools (ffmpeg, ffprobe, exiftool, immich)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass

# Environment variables that let users point at a specific binary,
# e.g. UNSQUEEZE_FFMPEG="C:\tools\ffmpeg\bin\ffmpeg.exe"
_ENV_OVERRIDES = {
    "ffmpeg": "UNSQUEEZE_FFMPEG",
    "ffprobe": "UNSQUEEZE_FFPROBE",
    "exiftool": "UNSQUEEZE_EXIFTOOL",
    "immich": "UNSQUEEZE_IMMICH",
}


class ToolMissingError(RuntimeError):
    pass


def find_tool(name: str) -> str | None:
    """Return the full path to a tool, or None if it is not installed."""
    override = os.environ.get(_ENV_OVERRIDES.get(name, ""), "")
    if override and os.path.isfile(override):
        return override
    found = shutil.which(name)
    if found:
        return found
    if sys.platform == "win32":
        # The Windows exiftool download ships as "exiftool(-k).exe"
        for alt in (f"{name}.exe", f"{name}(-k).exe"):
            found = shutil.which(alt)
            if found:
                return found
    if sys.platform == "darwin":
        # GUI apps launched from Finder don't inherit the Homebrew PATH
        for prefix in ("/opt/homebrew/bin", "/usr/local/bin"):
            candidate = os.path.join(prefix, name)
            if os.path.isfile(candidate):
                return candidate
    return None


def require_tool(name: str) -> str:
    path = find_tool(name)
    if not path:
        raise ToolMissingError(
            f"'{name}' was not found. Install it and make sure it is on your PATH "
            f"(or set {_ENV_OVERRIDES.get(name, '')}). Run 'unsqueeze --doctor' for help."
        )
    return path


@dataclass
class RunResult:
    returncode: int
    stdout: str
    stderr: str


def run(cmd: list[str], env: dict[str, str] | None = None) -> RunResult:
    """Run a command without a shell; never pops up a console window on Windows."""
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        stdin=subprocess.DEVNULL,
        **kwargs,
    )
    return RunResult(proc.returncode, proc.stdout or "", proc.stderr or "")


INSTALL_HINTS = {
    "win32": {
        "ffmpeg": "winget install Gyan.FFmpeg",
        "exiftool": "winget install OliverBetz.ExifTool",
        "immich": "npm install -g @immich/cli   (needs Node.js: winget install OpenJS.NodeJS.LTS)",
    },
    "darwin": {
        "ffmpeg": "brew install ffmpeg",
        "exiftool": "brew install exiftool",
        "immich": "npm install -g @immich/cli   (needs Node.js: brew install node)",
    },
    "linux": {
        "ffmpeg": "sudo apt install ffmpeg   (or dnf/pacman equivalent)",
        "exiftool": "sudo apt install libimage-exiftool-perl   (Fedora: perl-Image-ExifTool)",
        "immich": "npm install -g @immich/cli",
    },
}


def doctor() -> str:
    plat = "win32" if sys.platform == "win32" else "darwin" if sys.platform == "darwin" else "linux"
    hints = INSTALL_HINTS[plat]
    lines = []
    rows = [
        ("ffmpeg", True, "video desqueeze"),
        ("ffprobe", True, "reading video dimensions"),
        ("exiftool", False, "copying full metadata, camera-model filter, anamorphic flag"),
        ("immich", False, "uploading to Immich"),
    ]
    for name, required, purpose in rows:
        path = find_tool(name)
        status = "OK      " if path else ("MISSING " if required else "optional")
        lines.append(f"[{status}] {name:<9} {path or ''}")
        if not path:
            hint = hints.get("ffmpeg" if name == "ffprobe" else name, "")
            lines.append(f"           needed for {purpose}; install: {hint}")
    try:
        import PIL  # noqa: F401

        lines.append(f"[OK      ] Pillow    {PIL.__version__}")
    except ImportError:  # pragma: no cover
        lines.append("[MISSING ] Pillow    pip install Pillow")
    return "\n".join(lines)
