<p align="center"><img src="packaging/icon.png" width="128" alt="Unsqueeze icon"></p>

# Unsqueeze

Desqueeze photos and videos shot with anamorphic lenses, on **Windows, macOS and Linux**.
Use the desktop app (dark and light mode) or the command line, and optionally upload the results straight to **Immich**.

Built for a Lumix S9 with a Sirui Astra 50mm 1.33x lens, but works with any camera and any squeeze factor (1.25x to 2x).

```
unsqueeze                                 # find the SD card, desqueeze 1.33x into ~/Unsqueezed
unsqueeze D:\DCIM -o E:\Graded -f 1.5     # a folder, a 1.5x lens
unsqueeze ~/clips --dry-run               # preview, change nothing
unsqueeze --gui                           # open the desktop app
```

## What it does

| File type | What happens |
|---|---|
| **Video** (MOV, MP4, M4V, MKV) | **Lossless by default.** The video data is copied bit-for-bit. Only the pixel aspect ratio gets a new tag, both in the H.264/HEVC stream and in the container. Players, editors and Immich then show it at the right width. Takes seconds and loses no quality. 10-bit, HLG and V-Log are kept as shot. |
| Video with `--video-method reencode` | Resamples to square pixels (Lanczos) and re-encodes as HEVC or H.264. Use this for software that ignores the aspect tag. |
| **Photos** (JPG, PNG, TIFF) | Resampled to square pixels with Lanczos. EXIF, ICC profile and GPS are kept. With exiftool installed, MakerNotes and XMP are kept too. |
| **RAW** (RW2, DNG, ARW, CR3, NEF…) | RAW files can't be desqueezed. They are skipped, or copied untouched with `--raw copy`. Desqueeze them in Lightroom or darktable. |

Capture dates are preserved, so files land in the right place on your Immich timeline.

## Install

### Option A: download the app
Get the zip for your system from the [Releases](../../releases) page. Each zip has:
- `Unsqueeze-App`: the desktop app. Double-click it; no Python needed.
- `unsqueeze`: the command-line tool

On macOS the app isn't signed. The first time, right-click it and choose **Open**.

### Option B: install with Python (3.11+)
On Windows with several Pythons installed, create the venv with `py -3.12 -m venv .venv` so it doesn't pick an older one.
```
pip install git+https://github.com/atomizeee/unsqueeze
unsqueeze --doctor
unsqueeze-gui          # or: unsqueeze --gui
```

### Required tools
**ffmpeg** is required. **exiftool** is strongly recommended: it copies full metadata and is needed for the camera-model filter.

| | ffmpeg | exiftool |
|---|---|---|
| Windows | `winget install Gyan.FFmpeg` | `winget install OliverBetz.ExifTool` |
| macOS | `brew install ffmpeg` | `brew install exiftool` |
| Linux | `sudo apt install ffmpeg` | `sudo apt install libimage-exiftool-perl` |

Run `unsqueeze --doctor` to check what's installed. If a tool isn't on your PATH, point to it with `UNSQUEEZE_FFMPEG`, `UNSQUEEZE_FFPROBE` or `UNSQUEEZE_EXIFTOOL`.

## Choosing which files to desqueeze

If you mix anamorphic and normal lenses on one card, tell the tool how to recognise anamorphic shots with `--detect`:

| `--detect` | Desqueezes |
|---|---|
| `all` (default) | every photo and video it finds |
| `aspect` | files whose frame matches `--aspect` (default `3:2`, e.g. open gate). Portrait shots count too. |
| `flag` | files whose `--flag-tag` EXIF tag (default `Anamorphic`) is set and not `Off`. Needs exiftool. |
| `flag-or-aspect` | either of the above |

Other filters:
- `--model DC-S9`: only files from this camera (a regex on the EXIF Model). Needs exiftool.
- `--unmatched copy`: copy files that don't need desqueezing instead of skipping them. Useful when uploading a whole card.

Videos that are already desqueezed (pixel aspect = factor) are never processed twice.

## Squeeze factors

Pass the lens's factor with `-f`: `1.25`, `1.33`, `1.5`, `1.55`, `1.6`, `1.8`, `2`. Fractions like `4/3` also work, and `1.33` is read as exactly 4/3.

By default the width is stretched: a 6K 3:2 open-gate frame at 1.33x comes out at 2:1. Use `--mode shrink` to reduce the height instead (photos and re-encoded video). This gives smaller files with the same framing.

## Config file

Every option can live in a TOML file. `unsqueeze --help` shows the default location, which both the CLI and the GUI read automatically:

- Windows: `%APPDATA%\unsqueeze\config.toml`
- macOS: `~/Library/Application Support/unsqueeze/config.toml`
- Linux: `~/.config/unsqueeze/config.toml`

Options given on the command line override the file. [`examples/lumix-s9-sirui.toml`](examples/lumix-s9-sirui.toml) is a ready-made Lumix S9 + Sirui Astra preset.

## Uploading to Immich

1. Install the Immich CLI (needs Node.js 20+): `npm install -g @immich/cli`
2. In Immich, open *Account Settings → API Keys* and create a key.
3. Put the key in an environment variable, not in a file you commit:
   - Windows (PowerShell): `setx IMMICH_API_KEY "your-key"` (then open a new terminal)
   - macOS/Linux: add `export IMMICH_API_KEY="your-key"` to `~/.zshrc` or `~/.bashrc`
4. Run:
```
unsqueeze --upload --immich-url http://192.168.1.10:2283 --album "Anamorphic" --delete-after-upload
```

Output files are deleted only after every upload batch succeeds. In the desktop app you can type the key into the Immich card instead. The app remembers your other settings between sessions, but never the API key.

## All options

```
unsqueeze [INPUT ...] [-o DIR] [-f FACTOR] [--mode stretch|shrink]
          [--detect all|flag|aspect|flag-or-aspect] [--aspect 3:2] [--flag-tag TAG] [--model REGEX]
          [--video-method remux|reencode] [--video-codec hevc|h264] [--crf 18] [--jpeg-quality 95]
          [--raw copy|skip] [--unmatched copy|skip] [--suffix _desqueezed] [--overwrite]
          [-n/--dry-run] [-j JOBS] [--upload] [--immich-url URL] [--album NAME]
          [--delete-after-upload] [-c CONFIG] [--doctor] [--gui]
```

## Development

```
git clone https://github.com/atomizeee/unsqueeze
cd unsqueeze
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
pytest
```

CI runs the tests on Windows, macOS and Linux. To publish a release, push a tag such as `v0.1.0`. GitHub Actions then builds the standalone apps for all three platforms and attaches them to the release.

## License

MIT
