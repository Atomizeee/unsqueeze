"""Desqueezing video with ffmpeg.

Two methods:

* remux (default): lossless. Pixels are untouched; the file is tagged with a
  non-square pixel aspect ratio (SAR = squeeze factor), both inside the H.264 /
  HEVC bitstream and in the MOV/MP4 container, so players show it desqueezed.
  Fast (just copies data) and zero quality loss.
* reencode: actually resamples to square pixels. Slower and lossy, but works
  with software that ignores the aspect flag.
"""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from .probe import VideoInfo
from .tools import find_tool, require_tool, run

BSF_FOR_CODEC = {"h264": "h264_metadata", "hevc": "hevc_metadata"}


def display_aspect(info: VideoInfo, sar: Fraction) -> Fraction:
    return Fraction(info.width, info.height) * sar


def is_already_desqueezed(info: VideoInfo, factor: Fraction) -> bool:
    return abs(float(info.sar) - float(factor)) < 0.01


def remux_command(src: Path, dst: Path, info: VideoInfo, factor: Fraction, overwrite: bool) -> list[str]:
    ffmpeg = require_tool("ffmpeg")
    dar = display_aspect(info, factor)
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y" if overwrite else "-n"]
    cmd += ["-i", str(src), "-map", "0:v:0", "-map", "0:a?", "-c", "copy"]
    bsf = BSF_FOR_CODEC.get(info.codec)
    if bsf:
        cmd += ["-bsf:v", f"{bsf}=sample_aspect_ratio={factor.numerator}/{factor.denominator}"]
    # Container-level aspect (MOV/MP4 'pasp' atom). For other codecs such as
    # ProRes this alone is what carries the desqueeze.
    cmd += ["-aspect", f"{dar.numerator}:{dar.denominator}"]
    cmd += ["-map_metadata", "0"]
    if dst.suffix.lower() in (".mov", ".mp4", ".m4v"):
        cmd += ["-movflags", "use_metadata_tags"]
    cmd.append(str(dst))
    return cmd


def reencode_command(
    src: Path, dst: Path, factor: Fraction, mode: str, codec: str, crf: int, overwrite: bool
) -> list[str]:
    ffmpeg = require_tool("ffmpeg")
    n, d = factor.numerator, factor.denominator
    # Exact fraction + round to the nearest even number (encoders need even sizes).
    if mode == "shrink":
        scale = f"scale=iw:round(ih*{d}/{n}/2)*2:flags=lanczos"
    else:
        scale = f"scale=round(iw*{n}/{d}/2)*2:ih:flags=lanczos"
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y" if overwrite else "-n"]
    cmd += ["-i", str(src), "-map", "0:v:0", "-map", "0:a?"]
    cmd += ["-vf", f"{scale},setsar=1"]
    if codec == "h264":
        cmd += ["-c:v", "libx264", "-crf", str(crf), "-preset", "slow"]
    else:
        cmd += ["-c:v", "libx265", "-crf", str(crf), "-preset", "medium", "-tag:v", "hvc1"]
    cmd += ["-c:a", "copy", "-map_metadata", "0"]
    if dst.suffix.lower() in (".mov", ".mp4", ".m4v"):
        cmd += ["-movflags", "use_metadata_tags+faststart"]
    cmd.append(str(dst))
    return cmd


def run_ffmpeg(cmd: list[str]) -> None:
    result = run(cmd)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {result.stderr.strip() or 'unknown error'}")


def copy_video_metadata(src: Path, dst: Path) -> bool:
    """Carry over QuickTime Keys/UserData/XMP/GPS and Panasonic tags that
    ffmpeg's -map_metadata doesn't copy. Immich reads the capture date and GPS
    from these, so this matters for a correct timeline."""
    exiftool = find_tool("exiftool")
    if not exiftool:
        return False
    result = run(
        [
            exiftool, "-m", "-q", "-overwrite_original", "-charset", "filename=utf8",
            "-api", "QuickTimeUTC=1", "-api", "LargeFileSupport=1",
            "-TagsFromFile", str(src),
            "-all:all>all:all",
            "-Keys:all>Keys:all",
            "-UserData:all>UserData:all",
            "-ItemList:all>ItemList:all",
            "-XMP:all>XMP:all",
            "--ImageWidth", "--ImageHeight", "--SourceImageWidth", "--SourceImageHeight",
            str(dst),
        ]
    )
    return result.returncode == 0
