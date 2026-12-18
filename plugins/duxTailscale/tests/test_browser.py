"""Exercise the real browser and service with 2,100 fake peers, never real SSH.

Run: python3 tests/test_browser.py /path/to/installed/dms
"""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

repo = Path(__file__).resolve().parents[1]
dms = Path(sys.argv[1]).resolve()
qs = shutil.which("qs") or shutil.which("quickshell")
assert qs, "Quickshell is required"

with tempfile.TemporaryDirectory(prefix="dux-tailscale-browser-") as temporary:
    root = Path(temporary)
    for folder in dms.iterdir():
        if folder.is_dir():
            (root / folder.name).symlink_to(folder)
    shutil.copytree(repo / "components", root / "components")
    shutil.copytree(repo / "services", root / "services")
    shutil.copy(repo / "Tailscale.qml", root)
    shutil.copy(repo / "TailscaleSettings.qml", root)
    shutil.copy(repo / "qmldir", root)
    shutil.copy(repo / "preview.qml", root)
    shutil.copy(repo / "tests/browser.qml", root / "shell.qml")
    for filename, replacements in {
        "components/DeviceBrowser.qml": {
            "id: search\n": 'id: search\n        objectName: "search"\n',
            "id: deviceList\n": 'id: deviceList\n            objectName: "deviceList"\n',
        },
        "components/DeviceRow.qml": {
            "id: sshButton\n": 'id: sshButton\n        objectName: "sshButton"\n'
        },
    }.items():
        path = root / filename
        text = path.read_text()
        for before, after in replacements.items():
            assert before in text
            text = text.replace(before, after)
        path.write_text(text)
    peers = {
        str(i): {
            "ID": str(i),
            "HostName": f"host-{i:04}",
            "DNSName": f"host-{i:04}.example.ts.net.",
            "TailscaleIPs": [f"100.64.{i // 256}.{i % 256}"],
            "Online": True,
            "OS": "linux",
            "UnusedStatusFields": "x" * 1800,
        }
        for i in range(2100)
    }
    peers["0"]["Online"] = False
    fixture = {
        "BackendState": "Running",
        "Self": {"ID": "self", "HostName": "test-local", "Online": True},
        "Peer": peers,
    }
    (root / "status.json").write_text(json.dumps(fixture))
    helpers = root / "helpers"
    helpers.mkdir()
    fake = helpers / "tailscale"
    fake.write_text(
        f"#!{sys.executable}\n"
        + """
import json, os, sys
from pathlib import Path
args = sys.argv[1:]
if args[:1] == ["status"]:
    data = json.loads(Path(os.environ["FIXTURE"]).read_text())
    if "--peers=false" in args:
        data.pop("Peer", None)
    print(json.dumps(data))
elif args[:1] == ["switch"]:
    print("[]")
elif args[:2] == ["debug", "prefs"]:
    print(json.dumps({"OperatorUser": os.environ.get("USER", "")}))
elif args[:1] == ["exit-node"]:
    print("")
else:
    print("{}")
"""
    )
    fake.chmod(0o755)
    terminal = helpers / "xdg-terminal-exec"
    terminal.write_text(
        f"#!{sys.executable}\n"
        + """
import json, os, sys
with open(os.environ["SSH_RECORD"], "a") as record:
    record.write(json.dumps(sys.argv[1:]) + "\\n")
"""
    )
    terminal.chmod(0o755)
    # Even an accidental terminal bypass cannot reach a real SSH executable.
    ssh = helpers / "ssh"
    ssh.write_text("#!/bin/sh\nexit 99\n")
    ssh.chmod(0o755)
    runtime = root / "runtime"
    runtime.mkdir(mode=0o700)
    env = os.environ | {
        "HOME": temporary,
        "XDG_CONFIG_HOME": temporary + "/config",
        "XDG_DATA_HOME": temporary + "/data",
        "XDG_CACHE_HOME": temporary + "/cache",
        "XDG_STATE_HOME": temporary + "/state",
        "XDG_RUNTIME_DIR": str(runtime),
        "QT_QPA_PLATFORM": "wayland",
        "QT_QUICK_BACKEND": "software",
        "PATH": str(helpers) + os.pathsep + os.environ["PATH"],
        "FIXTURE": str(root / "status.json"),
        "SSH_RECORD": str(root / "ssh.jsonl"),
        "DMS_DISABLE_RESTART": "1",
        "DMS_SOCKET": str(runtime / "absent.sock"),
    }
    for key in (
        "DISPLAY",
        "WAYLAND_DISPLAY",
        "NIRI_SOCKET",
        "HYPRLAND_INSTANCE_SIGNATURE",
        "DBUS_SESSION_BUS_ADDRESS",
    ):
        env.pop(key, None)
    launcher = helpers / "qs"
    launcher.write_text(
        f"#!{sys.executable}\n"
        + """
import sys
from pathlib import Path
root = Path(sys.argv[-1])
assert (root / "components/DeviceBrowser.qml").is_file()
assert (root / "services/TailscaleService.qml").is_file()
assert (root / "Common/Theme.qml").is_file()
assert "TailscaleManagerModal" in (root / "shell.qml").read_text()
print("PASS: preview launcher layout, without opening the real desktop")
"""
    )
    launcher.chmod(0o755)
    subprocess.run(
        [sys.executable, str(repo / "preview.py")],
        env=env | {"DMS_QML_ROOT": str(dms)},
        check=True,
        timeout=10,
    )
    launcher.unlink()
    (root / "sway.conf").write_text("output * mode 1200x900\nseat seat0 fallback true\n")
    with (root / "compositor.log").open("w+") as log:
        compositor = subprocess.Popen(
            [
                "dbus-run-session",
                "--",
                "sway",
                "--unsupported-gpu",
                "-c",
                str(root / "sway.conf"),
            ],
            env=env
            | {
                "WLR_BACKENDS": "headless",
                "WLR_HEADLESS_OUTPUTS": "1",
                "WLR_RENDERER": "pixman",
                "WLR_LIBINPUT_NO_DEVICES": "1",
            },
            stdout=log,
            stderr=log,
            start_new_session=True,
        )
        try:
            for _attempt in range(100):
                sockets = [path for path in runtime.glob("wayland-*") if path.is_socket()]
                if sockets:
                    break
                assert compositor.poll() is None, "Headless compositor exited"
                time.sleep(0.05)
            else:
                raise AssertionError("Headless compositor did not start")
            env["WAYLAND_DISPLAY"] = str(sockets[0])
            for scale in ("1", "1.5"):
                record = root / "ssh.jsonl"
                record.unlink(missing_ok=True)
                result = subprocess.run(
                    [qs, "--no-color", "-p", str(root)],
                    env=env | {"QT_SCALE_FACTOR": scale},
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                output = result.stdout + result.stderr
                print(output)
                assert result.returncode == 0 and "PASS: browser" in output, result.returncode
                assert not any(
                    error in output
                    for error in (
                        "TypeError:",
                        "ReferenceError:",
                        "Unable to assign",
                        "Binding loop",
                    )
                )
                calls = [json.loads(line) for line in record.read_text().splitlines()]
                assert calls == [["--", "ssh", "--", "host-2099"]] * 2, calls
                print(
                    f"PASS: scale {scale}, terminal button and Ctrl+Enter "
                    "passed exact argv to a fake terminal"
                )
            preview = (repo / "preview.qml").read_text().rsplit("}", 1)[0]
            (root / "shell.qml").write_text(
                preview
                + """
    Timer {
        interval: 50; running: true; repeat: true
        onTriggered: {
            if (!TailscaleService.peersReady) return;
            if (!manager.shouldBeVisible) { Qt.exit(1); return; }
            console.info("PASS: live preview opens and closes with fake peers");
            manager.close();
        }
    }
}
"""
            )
            result = subprocess.run(
                [qs, "--no-color", "-p", str(root)],
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            output = result.stdout + result.stderr
            print(output)
            assert result.returncode == 0 and "PASS: live preview" in output
            assert "TypeError:" not in output and "ReferenceError:" not in output
        finally:
            os.killpg(compositor.pid, signal.SIGTERM)
            compositor.wait(timeout=5)
