"""Command-line interface: `unsqueeze [options] [INPUT ...]`."""

from __future__ import annotations

import argparse
import sys
from dataclasses import fields
from pathlib import Path

from . import __version__
from .core import run_all
from .settings import DETECT_MODES, Settings, default_config_path, load_config
from .tools import ToolMissingError, doctor


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="unsqueeze",
        description="Unsqueeze: desqueeze photos and videos shot with anamorphic lenses.",
        epilog="Examples:\n"
        "  unsqueeze                          # auto-detect SD card, 1.33x, output to ~/Unsqueezed\n"
        "  unsqueeze D:\\DCIM -o E:\\Out -f 1.5\n"
        "  unsqueeze ~/footage --detect aspect --aspect 3:2 --dry-run\n"
        "  unsqueeze --config examples/lumix-s9-sirui.toml --upload",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    S = argparse.SUPPRESS  # only explicitly given flags override the config file
    p.add_argument("inputs", nargs="*", default=S, help="files or folders (default: auto-detect memory card)")
    p.add_argument("-o", "--output", default=S, help="output folder (default: ~/Unsqueezed)")
    p.add_argument("-f", "--factor", default=S, help="squeeze factor: 1.33, 1.5, 1.6, 1.8, 2.0 or 4/3 (default 1.33)")
    p.add_argument("--mode", choices=["stretch", "shrink"], default=S,
                   help="stretch width (default) or shrink height; photos and re-encoded video")
    p.add_argument("--detect", choices=DETECT_MODES, default=S,
                   help="which files to desqueeze: all (default), flag, aspect, flag-or-aspect")
    p.add_argument("--aspect", dest="aspects", action="append", default=S,
                   help="sensor aspect that marks anamorphic shots, repeatable (default 3:2)")
    p.add_argument("--flag-tag", default=S, help="EXIF tag that marks anamorphic shots (default Anamorphic)")
    p.add_argument("--model", default=S, help="only files whose camera Model matches this regex, e.g. DC-S9")
    p.add_argument("--video-method", choices=["remux", "reencode"], default=S,
                   help="remux = lossless aspect flag (default); reencode = resample pixels")
    p.add_argument("--video-codec", choices=["hevc", "h264"], default=S, help="codec for --video-method reencode")
    p.add_argument("--crf", type=int, default=S, help="quality for re-encoding, lower is better (default 18)")
    p.add_argument("--jpeg-quality", type=int, default=S, help="JPEG quality 1-100 (default 95)")
    p.add_argument("--raw", choices=["copy", "skip"], default=S, help="RAW files: copy untouched or skip (default)")
    p.add_argument("--unmatched", choices=["copy", "skip"], default=S,
                   help="files that don't need desqueezing: copy or skip (default)")
    p.add_argument("--suffix", default=S, help="added to desqueezed file names (default _desqueezed)")
    p.add_argument("--overwrite", action="store_true", default=S, help="replace existing output files")
    p.add_argument("-n", "--dry-run", action="store_true", default=S, help="show what would happen, write nothing")
    p.add_argument("-j", "--jobs", type=int, default=S, help="files processed in parallel (default 2)")
    p.add_argument("--upload", action="store_true", default=S, help="upload results to Immich")
    p.add_argument("--immich-url", default=S, help="Immich server URL (key comes from IMMICH_API_KEY)")
    p.add_argument("--album", default=S, help="Immich album to add uploads to")
    p.add_argument("--delete-after-upload", action="store_true", default=S,
                   help="delete local output files after a successful upload")
    p.add_argument("-c", "--config", type=Path, help=f"TOML config file (default {default_config_path()})")
    p.add_argument("--doctor", action="store_true", help="check that ffmpeg, exiftool etc. are installed")
    p.add_argument("--gui", action="store_true", help="open the desktop window")
    p.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")
    return p


def settings_from_args(args: argparse.Namespace) -> Settings:
    values = load_config(args.config)
    known = {f.name for f in fields(Settings)}
    for key, val in vars(args).items():
        if key in known:
            values[key] = val
    return Settings(**values)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.doctor:
        print(doctor())
        return 0
    if args.gui:
        from .gui import main as gui_main

        gui_main()
        return 0
    try:
        settings = settings_from_args(args)
        report = run_all(settings, log=lambda m: print(m, flush=True))
    except (ValueError, FileNotFoundError, RuntimeError, ToolMissingError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return 130
    if not settings.dry_run:
        print(f"\nDone: {report.summary()}  ->  {settings.output_dir}")
    if report.failed or report.uploaded is False:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
