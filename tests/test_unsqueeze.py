import json
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest
from PIL import Image

from unsqueeze.cli import main
from unsqueeze.core import COPY, DESQUEEZE, SKIP, execute, plan
from unsqueeze.photo import target_size
from unsqueeze.settings import Settings, load_config, parse_aspect, parse_factor, save_toml

HAS_FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg not installed")


# ---------------------------------------------------------------- parsing
@pytest.mark.parametrize(
    "text, expected",
    [("1.33", Fraction(4, 3)), ("1.33x", Fraction(4, 3)), ("4/3", Fraction(4, 3)), ("4:3", Fraction(4, 3)),
     ("1.5", Fraction(3, 2)), ("1.8", Fraction(9, 5)), ("2", Fraction(2)), ("1.55", Fraction(31, 20)),
     ("1.25", Fraction(5, 4))],
)
def test_parse_factor(text, expected):
    assert parse_factor(text) == expected


def test_parse_factor_invalid():
    with pytest.raises(ValueError):
        parse_factor("abc")


def test_parse_aspect():
    assert parse_aspect("3:2") == pytest.approx(1.5)
    assert parse_aspect("16/9") == pytest.approx(16 / 9)


def test_target_size():
    assert target_size(6000, 4000, Fraction(4, 3), "stretch") == (8000, 4000)
    assert target_size(6000, 4000, Fraction(4, 3), "shrink") == (6000, 3000)
    w, h = target_size(1001, 500, Fraction(3, 2), "stretch")
    assert w % 2 == 0 and h == 500


def test_validate_rejects_bad_values():
    with pytest.raises(ValueError):
        Settings(factor="0.5").validate()
    with pytest.raises(ValueError):
        Settings(detect="sometimes").validate()


def test_load_config_rejects_unknown_keys(tmp_path):
    cfg = tmp_path / "c.toml"
    cfg.write_text('factor = 1.5\nbogus = 1\n')
    with pytest.raises(ValueError, match="bogus"):
        load_config(cfg)


def test_save_toml_round_trip(tmp_path):
    data = {"inputs": ['D:\\DCIM', "C:/Ünïcode \"quoted\""], "factor": "1.33", "upload": True, "jobs": 3}
    path = tmp_path / "gui.toml"
    save_toml(data, path)
    assert load_config(path) == data


def test_example_config_is_valid():
    cfg = Path(__file__).parent.parent / "examples" / "lumix-s9-sirui.toml"
    Settings(**load_config(cfg)).validate()


# ---------------------------------------------------------------- photos
def make_jpeg(path: Path, size=(600, 400)):
    img = Image.new("RGB", size, (200, 30, 30))
    exif = Image.Exif()
    exif[0x010F] = "Panasonic"
    exif[0x0110] = "DC-S9"
    exif[0x0112] = 1
    img.save(path, quality=90, exif=exif.tobytes())


def test_photo_desqueeze_keeps_exif(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    make_jpeg(src / "P1000001.JPG")
    s = Settings(inputs=[str(src)], output=str(tmp_path / "out"), jobs=1)
    report = execute(s, plan(s, log=lambda m: None), log=lambda m: None)
    assert len(report.desqueezed) == 1
    out = report.desqueezed[0]
    assert out.name == "P1000001_desqueezed.JPG"
    with Image.open(out) as im:
        assert im.size == (800, 400)
        assert im.getexif().get(0x0110) == "DC-S9"


def test_detect_aspect_only_matches_3x2(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    make_jpeg(src / "a.jpg", (600, 400))  # 3:2  -> anamorphic
    make_jpeg(src / "b.jpg", (640, 480))  # 4:3  -> normal
    make_jpeg(src / "c.jpg", (400, 600))  # 3:2 portrait -> anamorphic
    s = Settings(inputs=[str(src)], output=str(tmp_path / "out"), detect="aspect", unmatched="copy")
    actions = {j.src.name: j.action for j in plan(s, log=lambda m: None)}
    assert actions == {"a.jpg": DESQUEEZE, "b.jpg": COPY, "c.jpg": DESQUEEZE}


def test_raw_handling(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    (src / "P1.RW2").write_bytes(b"raw")
    s = Settings(inputs=[str(src)], output=str(tmp_path / "out"))
    assert plan(s, log=lambda m: None)[0].action == SKIP
    s.raw = "copy"
    jobs = plan(s, log=lambda m: None)
    assert jobs[0].action == COPY
    execute(s, jobs, log=lambda m: None)
    assert (tmp_path / "out" / "P1.RW2").read_bytes() == b"raw"


def test_duplicate_names_across_folders(tmp_path):
    for d in ("100_PANA", "101_PANA"):
        (tmp_path / "DCIM" / d).mkdir(parents=True)
        make_jpeg(tmp_path / "DCIM" / d / "P1000001.JPG")
    s = Settings(inputs=[str(tmp_path / "DCIM")], output=str(tmp_path / "out"))
    names = sorted(j.dst.name for j in plan(s, log=lambda m: None))
    assert names == ["P1000001_desqueezed.JPG", "P1000001_desqueezed_2.JPG"]


def test_dry_run_writes_nothing(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    make_jpeg(src / "x.jpg")
    out = tmp_path / "out"
    assert main([str(src), "-o", str(out), "--dry-run"]) == 0
    assert not out.exists()


def test_output_inside_input_is_not_rescanned(tmp_path):
    make_jpeg(tmp_path / "x.jpg")
    out = tmp_path / "desqueezed"
    assert main([str(tmp_path), "-o", str(out)]) == 0
    assert main([str(tmp_path), "-o", str(out)]) == 0  # second run: output not treated as input
    assert sorted(p.name for p in out.iterdir()) == ["x_desqueezed.jpg"]


# ---------------------------------------------------------------- video
def make_clip(path: Path, codec: str, size="300x200"):
    enc = {"h264": "libx264", "hevc": "libx265"}[codec]
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
         "-f", "lavfi", "-i", f"testsrc=size={size}:rate=25:duration=1",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
         "-c:v", enc, "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
         "-metadata", "creation_time=2026-01-02T03:04:05Z", str(path)],
        check=True,
    )


def ffprobe_stream(path: Path) -> dict:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height,sample_aspect_ratio,display_aspect_ratio:format_tags=creation_time",
         "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    s = data["streams"][0]
    s["creation_time"] = data.get("format", {}).get("tags", {}).get("creation_time", "")
    return s


@needs_ffmpeg
@pytest.mark.parametrize("codec, ext", [("h264", ".MP4"), ("hevc", ".MOV")])
def test_video_remux_is_lossless_and_tagged(tmp_path, codec, ext):
    src = tmp_path / "in"
    src.mkdir()
    make_clip(src / f"clip{ext}", codec)
    s = Settings(inputs=[str(src)], output=str(tmp_path / "out"), jobs=1)
    report = execute(s, plan(s, log=lambda m: None), log=lambda m: None)
    assert not report.failed, report.failed
    info = ffprobe_stream(report.desqueezed[0])
    assert (info["width"], info["height"]) == (300, 200)  # pixels untouched
    assert info["sample_aspect_ratio"] == "4:3"
    assert info["display_aspect_ratio"] == "2:1"  # 3:2 open gate * 1.33 = 2:1
    assert info["creation_time"].startswith("2026-01-02")


@needs_ffmpeg
def test_already_desqueezed_video_is_not_processed_twice(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    make_clip(src / "clip.mp4", "h264")
    out = tmp_path / "out"
    assert main([str(src), "-o", str(out)]) == 0
    s = Settings(inputs=[str(out)], output=str(tmp_path / "out2"))
    jobs = plan(s, log=lambda m: None)
    assert jobs[0].action == SKIP and "already" in jobs[0].reason


@needs_ffmpeg
def test_video_reencode(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    make_clip(src / "clip.mp4", "h264", size="384x216")  # 16:9
    s = Settings(inputs=[str(src)], output=str(tmp_path / "out"), video_method="reencode",
                 video_codec="h264", jobs=1)
    report = execute(s, plan(s, log=lambda m: None), log=lambda m: None)
    assert not report.failed, report.failed
    info = ffprobe_stream(report.desqueezed[0])
    assert (info["width"], info["height"]) == (512, 216)
    assert info["sample_aspect_ratio"] in ("1:1", "N/A")


# ---------------------------------------------------------------- safety
def test_never_overwrites_the_original(tmp_path):
    from unsqueeze.core import Job

    src = tmp_path / "x.jpg"
    make_jpeg(src)
    before = src.read_bytes()
    # The scan already skips the output folder; also force the worst case directly.
    s = Settings(inputs=[str(src)], output=str(tmp_path), suffix="", overwrite=True)
    assert plan(s, log=lambda m: None) == []
    job = Job(src, "photo", DESQUEEZE, "test", dst=src)
    report = execute(s, [job], log=lambda m: None)
    assert report.failed and "overwrite the original" in report.failed[0][1]
    assert src.read_bytes() == before


def test_dash_file_names_are_passed_as_absolute_paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("in").mkdir()
    make_jpeg(Path("in") / "-overwrite_original.jpg")
    s = Settings(inputs=["in"], output="out")
    jobs = plan(s, log=lambda m: None)
    assert jobs[0].src.is_absolute() and jobs[0].dst.is_absolute()
    execute(s, jobs, log=lambda m: None)
    assert (tmp_path / "out" / "-overwrite_original_desqueezed.jpg").exists()


def test_immich_cmd_shim_runs_node_directly(tmp_path, monkeypatch):
    from unsqueeze import immich

    npm = tmp_path / "npm"
    pkg = npm / "node_modules" / "@immich" / "cli"
    (pkg / "dist").mkdir(parents=True)
    (pkg / "dist" / "index.js").write_text("")
    (pkg / "package.json").write_text('{"bin": {"immich": "./dist/index.js"}}')
    (npm / "immich.cmd").write_text("")
    monkeypatch.setattr(immich, "require_tool", lambda name: str(npm / "immich.cmd"))
    monkeypatch.setattr(immich.shutil, "which", lambda name: "/usr/bin/node")
    base, via_cmd = immich._immich_command()
    assert base == ["/usr/bin/node", str((pkg / "dist" / "index.js").resolve())] and not via_cmd


def test_immich_refuses_unsafe_names_through_cmd(tmp_path, monkeypatch):
    from unsqueeze import immich

    calls = []
    monkeypatch.setattr(immich, "_immich_command", lambda: (["immich.cmd"], True))
    monkeypatch.setattr(immich, "run", lambda cmd, env=None: calls.append(cmd) or type("R", (), {"returncode": 0})())
    ok = immich.upload([tmp_path / "a&calc.jpg", tmp_path / "b.jpg"], "http://nas:2283", "k", log=lambda m: None)
    assert not ok
    assert len(calls) == 1 and all("&" not in arg for arg in calls[0])
    with pytest.raises(ValueError):
        immich.upload([tmp_path / "b.jpg"], "nas:2283", "k", log=lambda m: None)
