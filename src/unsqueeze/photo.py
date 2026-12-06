"""Desqueezing still images with Pillow."""

from __future__ import annotations

from fractions import Fraction
from pathlib import Path

from PIL import Image

from .tools import find_tool, run

EXIF_IFD = 0x8769
EXIF_IMAGE_WIDTH = 0xA002
EXIF_IMAGE_HEIGHT = 0xA003


def image_size(path: Path) -> tuple[int, int]:
    """Stored pixel size (before any EXIF rotation), which is the sensor orientation."""
    with Image.open(path) as im:
        return im.size


def target_size(width: int, height: int, factor: Fraction, mode: str) -> tuple[int, int]:
    def even(x: float) -> int:
        return max(2, int(round(x / 2)) * 2)

    if mode == "shrink":
        return width, even(height / float(factor))
    return even(width * float(factor)), height


def desqueeze_photo(src: Path, dst: Path, factor: Fraction, mode: str, quality: int) -> tuple[int, int]:
    """Resample the image to square pixels. Returns the new (width, height).

    The squeeze is applied to the stored pixel grid, not the displayed one, so
    portrait shots (EXIF orientation 6/8) are still stretched along the sensor's
    long side, which is the axis the anamorphic lens squeezed.
    """
    with Image.open(src) as im:
        w, h = im.size
        nw, nh = target_size(w, h, factor, mode)
        info = im.info
        icc = info.get("icc_profile")
        exif_bytes = _updated_exif(im, nw, nh)
        resized = im.resize((nw, nh), Image.Resampling.LANCZOS)

    save_kwargs: dict = {}
    ext = dst.suffix.lower()
    if ext in (".jpg", ".jpeg"):
        if resized.mode not in ("RGB", "L", "CMYK"):
            resized = resized.convert("RGB")
        save_kwargs.update(quality=quality, subsampling=0, optimize=True)
    elif ext in (".tif", ".tiff"):
        save_kwargs.update(compression="tiff_lzw")
    if icc:
        save_kwargs["icc_profile"] = icc
    if exif_bytes:
        save_kwargs["exif"] = exif_bytes

    dst.parent.mkdir(parents=True, exist_ok=True)
    resized.save(dst, **save_kwargs)
    copy_photo_metadata(src, dst)
    return nw, nh


def _updated_exif(im: Image.Image, nw: int, nh: int) -> bytes | None:
    try:
        exif = im.getexif()
        if not exif:
            return im.info.get("exif")
        ifd = exif.get_ifd(EXIF_IFD)
        if EXIF_IMAGE_WIDTH in ifd or EXIF_IMAGE_HEIGHT in ifd:
            ifd[EXIF_IMAGE_WIDTH] = nw
            ifd[EXIF_IMAGE_HEIGHT] = nh
        return exif.tobytes()
    except Exception:
        return im.info.get("exif")


def copy_photo_metadata(src: Path, dst: Path) -> bool:
    """Use exiftool (if installed) to carry over MakerNotes, XMP, IPTC and GPS
    that Pillow cannot round-trip, while keeping the new pixel dimensions."""
    exiftool = find_tool("exiftool")
    if not exiftool:
        return False
    result = run(
        [
            exiftool, "-m", "-q", "-overwrite_original", "-charset", "filename=utf8",
            "-TagsFromFile", str(src), "-all:all", "-unsafe", "-icc_profile",
            "--ExifImageWidth", "--ExifImageHeight", "--ImageWidth", "--ImageHeight",
            "--ThumbnailImage", "--PreviewImage",
            str(dst),
        ]
    )
    return result.returncode == 0
