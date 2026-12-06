"""Optional upload to an Immich server through the official Immich CLI."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Callable

from .tools import require_tool, run

BATCH = 40  # keep each command line well under the Windows length limit

# cmd.exe treats these specially; a file name containing them must never reach a .cmd/.bat.
_CMD_UNSAFE = set('%^&|<>"!()\n\r')


def _immich_command() -> tuple[list[str], bool]:
    """Return (base command, goes_through_cmd_exe).

    npm installs the CLI on Windows as `immich.cmd`, and Windows runs batch files
    through cmd.exe, where characters such as & or % in a file name could run
    other commands. So when possible, run the CLI's JavaScript with Node directly.
    """
    exe = require_tool("immich")
    if not exe.lower().endswith((".cmd", ".bat")):
        return [exe], False
    node = shutil.which("node")
    pkg = Path(exe).parent / "node_modules" / "@immich" / "cli"
    try:
        bin_field = json.loads((pkg / "package.json").read_text(encoding="utf-8")).get("bin")
        rel = bin_field.get("immich") if isinstance(bin_field, dict) else bin_field
        script = (pkg / rel).resolve() if rel else None
    except (OSError, ValueError, AttributeError):
        script = None
    if node and script and script.is_file():
        return [node, str(script)], False
    return [exe], True


def upload(
    files: list[Path],
    url: str,
    api_key: str,
    album: str = "",
    log: Callable[[str], None] = print,
) -> bool:
    """Upload the given files. Returns True only if every batch succeeded."""
    url = url or os.environ.get("IMMICH_INSTANCE_URL", "")
    api_key = api_key or os.environ.get("IMMICH_API_KEY", "")
    if not url or not api_key:
        raise ValueError(
            "Immich upload needs a server URL and API key. Set immich_url in the config "
            "(or --immich-url) and the IMMICH_API_KEY environment variable."
        )
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError(f"Immich URL must start with http:// or https:// (got {url!r})")

    base, via_cmd = _immich_command()
    ok = True
    if via_cmd:
        if _CMD_UNSAFE & set(album):
            log("Album name contains characters that are unsafe for Windows batch files "
                "(% ^ & | < > \" ! ( )); nothing was uploaded.")
            return False
        unsafe = [p for p in files if _CMD_UNSAFE & set(str(p))]
        if unsafe:
            ok = False
            log(f"Not uploading {len(unsafe)} file(s) whose path contains characters that are unsafe "
                "for Windows batch files (% ^ & | < > \" ! ( )). Rename them and upload again.")
            files = [p for p in files if p not in unsafe]

    env = dict(os.environ)
    # Passed through the environment, never on the command line, so the key
    # doesn't show up in process listings or shell history.
    env["IMMICH_INSTANCE_URL"] = url
    env["IMMICH_API_KEY"] = api_key

    for i in range(0, len(files), BATCH):
        part = files[i : i + BATCH]
        cmd = [*base, "upload"]
        if album:
            cmd += ["--album-name", album]
        cmd += [str(p) for p in part]  # absolute paths, so none can look like an option
        log(f"Uploading {i + 1}-{i + len(part)} of {len(files)} to Immich...")
        result = run(cmd, env=env)
        if result.returncode != 0:
            ok = False
            msg = (result.stderr or result.stdout).strip()[-500:].replace(api_key, "***")
            log(f"  Immich upload failed: {msg}")
    return ok
