"""The pipeline: find files, decide what to do with each, process, optionally upload."""

from __future__ import annotations

import os
import re
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import immich, photo, video
from .discover import find_memory_cards, gather_media, kind_of
from .probe import norm, probe_video, read_exif_batch
from .settings import Settings
from .tools import find_tool

Log = Callable[[str], None]

# Actions
DESQUEEZE = "desqueeze"
COPY = "copy"
SKIP = "skip"


@dataclass
class Job:
    src: Path
    kind: str
    action: str
    reason: str
    dst: Path | None = None


@dataclass
class Report:
    desqueezed: list[Path] = field(default_factory=list)
    copied: list[Path] = field(default_factory=list)
    skipped: int = 0
    failed: list[tuple[Path, str]] = field(default_factory=list)
    uploaded: bool | None = None

    @property
    def outputs(self) -> list[Path]:
        return self.desqueezed + self.copied

    def summary(self) -> str:
        parts = [
            f"{len(self.desqueezed)} desqueezed",
            f"{len(self.copied)} copied",
            f"{self.skipped} skipped",
            f"{len(self.failed)} failed",
        ]
        if self.uploaded is not None:
            parts.append("uploaded" if self.uploaded else "upload FAILED")
        return ", ".join(parts)


class CancelledError(Exception):
    pass


def resolve_inputs(settings: Settings, log: Log) -> list[Path]:
    if settings.inputs:
        paths = [Path(p).expanduser() for p in settings.inputs]
        missing = [str(p) for p in paths if not p.exists()]
        if missing:
            raise FileNotFoundError(f"input not found: {', '.join(missing)}")
        return paths
    cards = find_memory_cards()
    if not cards:
        raise FileNotFoundError(
            "No input given and no memory card with a DCIM folder was found. "
            "Insert a card or pass a folder."
        )
    if len(cards) > 1:
        log(f"Found {len(cards)} cards; using {cards[0]} (pass a path to choose another).")
    log(f"Using memory card: {cards[0]}")
    return [cards[0]]


def plan(settings: Settings, log: Log = print) -> list[Job]:
    """Decide, for every file, whether to desqueeze, copy or skip it."""
    settings.validate()
    roots = resolve_inputs(settings, log)
    out_dir = settings.output_dir
    files = gather_media(roots, exclude=out_dir)
    log(f"Found {len(files)} media file(s).")
    if not files:
        return []

    needs_exif = bool(settings.model) or settings.detect in ("flag", "flag-or-aspect")
    has_exiftool = find_tool("exiftool") is not None
    if needs_exif and not has_exiftool:
        if settings.model:
            raise RuntimeError("The camera-model filter needs exiftool, which isn't installed.")
        log("Warning: exiftool isn't installed, so the anamorphic flag can't be read; "
            "only the aspect-ratio rule will be used.")
    tags = ["Model", settings.flag_tag] if needs_exif else []
    meta = read_exif_batch(files, tags) if tags else {}

    model_re = re.compile(settings.model, re.IGNORECASE) if settings.model else None
    factor = settings.factor_value
    aspects = settings.aspect_values
    jobs: list[Job] = []

    for f in files:
        kind = kind_of(f)
        m = meta.get(norm(f), {})
        if model_re and not model_re.search(str(m.get("Model", ""))):
            jobs.append(Job(f, kind, SKIP, f"model {m.get('Model', 'unknown')!r} doesn't match"))
            continue
        if kind == "raw":
            if settings.raw == "copy":
                jobs.append(Job(f, kind, COPY, "RAW (copied untouched)"))
            else:
                jobs.append(Job(f, kind, SKIP, "RAW"))
            continue
        try:
            if kind == "video":
                info = probe_video(f)
                ratio = info.ratio
                if video.is_already_desqueezed(info, factor):
                    jobs.append(_unmatched(settings, f, kind, "already desqueezed"))
                    continue
            else:
                w, h = photo.image_size(f)
                ratio = w / h if h else 0
        except Exception as e:  # unreadable / corrupt file
            jobs.append(Job(f, kind, SKIP, f"unreadable: {e}"))
            continue

        flag = str(m.get(settings.flag_tag, "")).strip()
        flagged = flag not in ("", "Off", "off", "0", "No", "None", "n/a")
        # Also accept the landscape/portrait flip so rotated photos still match.
        aspect_hit = any(
            abs(ratio - a) < 0.03 or (ratio and abs(1 / ratio - a) < 0.03) for a in aspects
        )
        hit = {
            "all": True,
            "flag": flagged,
            "aspect": aspect_hit,
            "flag-or-aspect": flagged or aspect_hit,
        }[settings.detect]
        if hit:
            why = "all files" if settings.detect == "all" else (
                f"flag {settings.flag_tag}={flag}" if flagged else f"aspect {ratio:.3f}")
            jobs.append(Job(f, kind, DESQUEEZE, why))
        else:
            jobs.append(_unmatched(settings, f, kind, f"aspect {ratio:.3f}, no flag"))

    _assign_destinations(jobs, out_dir, settings.suffix)
    return jobs


def _unmatched(settings: Settings, f: Path, kind: str, reason: str) -> Job:
    action = COPY if settings.unmatched == "copy" else SKIP
    return Job(f, kind, action, reason)


def _assign_destinations(jobs: list[Job], out_dir: Path, suffix: str) -> None:
    used: set[str] = set()
    for job in jobs:
        if job.action == SKIP:
            continue
        stem, ext = job.src.stem, job.src.suffix
        base = f"{stem}{suffix}" if job.action == DESQUEEZE else stem
        name = f"{base}{ext}"
        n = 2
        # Cards can hold the same file name in two DCIM sub-folders.
        while name.lower() in used:
            name = f"{base}_{n}{ext}"
            n += 1
        used.add(name.lower())
        job.dst = out_dir / name


def execute(
    settings: Settings,
    jobs: list[Job],
    log: Log = print,
    cancel: threading.Event | None = None,
    progress: Callable[[int, int], None] | None = None,
) -> Report:
    report = Report()
    lock = threading.Lock()
    todo = [j for j in jobs if j.action != SKIP]
    report.skipped = len(jobs) - len(todo)
    factor = settings.factor_value

    def safe_log(msg: str) -> None:
        with lock:
            log(msg)

    if settings.dry_run:
        for j in jobs:
            target = f" -> {j.dst}" if j.dst else ""
            log(f"[{j.action:<9}] {j.src} ({j.reason}){target}")
        return report

    if todo:
        settings.output_dir.mkdir(parents=True, exist_ok=True)
    done = 0

    def work(job: Job) -> None:
        nonlocal done
        if cancel is not None and cancel.is_set():
            raise CancelledError()
        assert job.dst is not None
        if _same_file(job.src, job.dst):
            # Checked outside the try: its cleanup deletes the output, which here is the original.
            with lock:
                report.failed.append((job.src, "output would overwrite the original"))
                done += 1
                if progress:
                    progress(done, len(todo))
            safe_log(f"FAILED      {job.src.name}: output would overwrite the original; choose another output folder")
            return
        try:
            if job.dst.exists() and not settings.overwrite:
                safe_log(f"Exists, skipping: {job.dst.name}")
                with lock:
                    report.skipped += 1
                return
            if job.action == COPY:
                shutil.copy2(job.src, job.dst)
                with lock:
                    report.copied.append(job.dst)
                safe_log(f"Copied      {job.src.name}")
            elif job.kind == "photo":
                nw, nh = photo.desqueeze_photo(job.src, job.dst, factor, settings.mode, settings.jpeg_quality)
                shutil.copystat(job.src, job.dst)
                with lock:
                    report.desqueezed.append(job.dst)
                safe_log(f"Desqueezed  {job.src.name} -> {nw}x{nh}")
            elif job.kind == "video":
                _do_video(job, settings, factor)
                with lock:
                    report.desqueezed.append(job.dst)
                safe_log(f"Desqueezed  {job.src.name} ({settings.video_method})")
        except CancelledError:
            raise
        except Exception as e:
            # Never leave a half-written file behind for the uploader to pick up.
            try:
                if job.dst.exists():
                    job.dst.unlink()
            except OSError:
                pass
            with lock:
                report.failed.append((job.src, str(e)))
            safe_log(f"FAILED      {job.src.name}: {e}")
        finally:
            with lock:
                done += 1
                if progress:
                    progress(done, len(todo))

    with ThreadPoolExecutor(max_workers=settings.jobs) as pool:
        futures = [pool.submit(work, j) for j in todo]
        for fut in futures:
            try:
                fut.result()
            except CancelledError:
                for other in futures:
                    other.cancel()
                log("Cancelled.")
                break

    if settings.upload and report.outputs and not (cancel and cancel.is_set()):
        url = settings.immich_url
        key = settings.immich_api_key or os.environ.get("IMMICH_API_KEY", "")
        report.uploaded = immich.upload(report.outputs, url, key, settings.album, log)
        if report.uploaded and settings.delete_after_upload:
            for p in report.outputs:
                try:
                    p.unlink()
                except OSError:
                    pass
            log("Upload complete; local output files removed.")
    return report


def _same_file(a: Path, b: Path) -> bool:
    try:
        if b.exists() and os.path.samefile(a, b):
            return True
    except OSError:
        pass
    return os.path.normcase(str(a.resolve())) == os.path.normcase(str(b.resolve()))


def _do_video(job: Job, settings: Settings, factor) -> None:
    assert job.dst is not None
    if settings.video_method == "reencode":
        cmd = video.reencode_command(
            job.src, job.dst, factor, settings.mode, settings.video_codec, settings.crf, settings.overwrite
        )
    else:
        info = probe_video(job.src)
        cmd = video.remux_command(job.src, job.dst, info, factor, settings.overwrite)
    video.run_ffmpeg(cmd)
    video.copy_video_metadata(job.src, job.dst)
    shutil.copystat(job.src, job.dst)


def run_all(settings: Settings, log: Log = print, **kwargs) -> Report:
    jobs = plan(settings, log)
    return execute(settings, jobs, log, **kwargs)
