"""Open the Tailscale manager without installing a plugin or changing config."""

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

repo = Path(__file__).resolve().parent
qs = shutil.which("qs") or shutil.which("quickshell")
if not qs:
    raise SystemExit("Quickshell is required. Run the preview through nix develop")
dms = os.environ.get("DMS_QML_ROOT")
if not dms:
    pgrep = shutil.which("pgrep")
    if not pgrep:
        raise SystemExit("pgrep is required for discovery, or set DMS_QML_ROOT explicitly")
    processes = subprocess.run(  # noqa: S603 - resolved local executable, no shell
        [pgrep, "-u", str(os.getuid()), "quickshell"],
        capture_output=True,
        text=True,
        check=False,
    )
    for pid in processes.stdout.split():
        try:
            args = Path(f"/proc/{pid}/cmdline").read_bytes().decode().split("\0")
        except (OSError, UnicodeError):
            continue
        for index, value in enumerate(args[:-1]):
            if value in ("-p", "--path"):
                candidate = Path(args[index + 1])
                if (candidate / "Services/PluginService.qml").is_file():
                    dms = str(candidate)
                    break
        if dms:
            break
if not dms or not (Path(dms) / "Services/PluginService.qml").is_file():
    raise SystemExit("Start Dux Shell first, or set DMS_QML_ROOT to its QML directory")

with tempfile.TemporaryDirectory(prefix="dux-tailscale-preview-") as temporary:
    root = Path(temporary)
    for folder in Path(dms).iterdir():
        if folder.is_dir():
            (root / folder.name).symlink_to(folder)
    for name in ("components", "services"):
        (root / name).symlink_to(repo / name)
    shutil.copy(repo / "preview.qml", root / "shell.qml")
    raise SystemExit(
        subprocess.run(  # noqa: S603 - resolved local executable, no shell
            [qs, "--no-color", "-p", str(root)], check=False
        ).returncode
    )
