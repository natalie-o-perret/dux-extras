"""A private headless compositor, never the desktop or its clipboard."""

import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def main():
    assert len(sys.argv) == 2, "Pass the installed Dux QML root"
    with tempfile.TemporaryDirectory(prefix="dux-secrets-wayland-") as temporary:
        runtime = Path(temporary) / "runtime"
        runtime.mkdir(mode=0o700)
        config = Path(temporary) / "sway.conf"
        config.write_text("output * mode 1200x900\nseat seat0 fallback true\n")
        env = os.environ | {
            "HOME": temporary,
            "XDG_CONFIG_HOME": temporary + "/config",
            "XDG_DATA_HOME": temporary + "/data",
            "XDG_CACHE_HOME": temporary + "/cache",
            "XDG_RUNTIME_DIR": str(runtime),
            "WLR_BACKENDS": "headless",
            "WLR_HEADLESS_OUTPUTS": "1",
            "WLR_RENDERER": "pixman",
            "WLR_LIBINPUT_NO_DEVICES": "1",
        }
        for key in ("WAYLAND_DISPLAY", "DISPLAY", "NIRI_SOCKET", "SWAYSOCK"):
            env.pop(key, None)
        with (Path(temporary) / "compositor.log").open("w+") as log:
            compositor = subprocess.Popen(
                ["dbus-run-session", "--", "sway", "--unsupported-gpu", "-c", str(config)],
                env=env,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
            try:
                for _attempt in range(100):
                    sockets = [p for p in runtime.glob("wayland-*") if p.is_socket()]
                    if sockets:
                        break
                    if compositor.poll() is not None:
                        log.seek(0)
                        raise AssertionError(log.read())
                    time.sleep(0.1)
                else:
                    raise AssertionError("Headless compositor did not start")
                env["WAYLAND_DISPLAY"] = str(sockets[0])
                subprocess.run(
                    [sys.executable, "tests/qml_smoke.py", "--dms", sys.argv[1], "--wayland"],
                    env=env,
                    check=True,
                )
                subprocess.run(
                    [
                        sys.executable,
                        "tests/qml_smoke.py",
                        "--dms",
                        sys.argv[1],
                        "--wayland",
                        "--auth",
                    ],
                    env=env,
                    check=True,
                )
                copier = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        "import sys; from backend.bridge import copy_until; "
                        "copy_until(sys.stdin.read(), 30)",
                    ],
                    env=env | {"PYTHONPATH": "plugins/duxSecrets"},
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                try:
                    copier.stdin.write(b"synthetic-private-clipboard")
                    copier.stdin.close()
                    for _attempt in range(50):
                        types = subprocess.run(
                            ["wl-paste", "--list-types"], env=env, capture_output=True, text=True
                        )
                        if "x-kde-passwordManagerHint" in types.stdout:
                            break
                        if copier.poll():
                            raise AssertionError(copier.stderr.read().decode())
                        time.sleep(0.1)
                    else:
                        raise AssertionError("Clipboard never offered its sensitive hint")
                    # Browsers can read one paste twice, so every paste must get the value.
                    for _paste in range(2):
                        pasted = subprocess.run(
                            ["wl-paste", "--no-newline"], env=env, capture_output=True, check=True
                        )
                        assert pasted.stdout == b"synthetic-private-clipboard"
                    assert copier.wait(timeout=5) == 0
                    print("PASS: private Wayland clipboard sensitive MIME hint and repeated pastes")
                finally:
                    if copier.poll() is None:
                        copier.terminate()
                        copier.wait(timeout=5)
            finally:
                os.killpg(compositor.pid, signal.SIGTERM)
                compositor.wait(timeout=5)


if __name__ == "__main__":
    main()
