"""Render real Dux components offscreen using synthetic metadata and secret values."""

import argparse
import os
import shutil
import signal
import subprocess
import tempfile
from pathlib import Path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dms", type=Path, required=True, help="Installed Dux QML root")
    parser.add_argument("--output", type=Path, default=Path("preview.png"))
    parser.add_argument("--wayland", action="store_true", help="Use an isolated compositor")
    parser.add_argument("--auth", action="store_true", help="Exercise the authenticator")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="dux-secrets-qml-") as temporary:
        harness = Path(temporary)
        for folder in args.dms.iterdir():
            if folder.is_dir():
                (harness / folder.name).symlink_to(folder)
        (harness / "plugin").symlink_to(root / "plugins/duxSecrets")
        shutil.copy(
            root / "tests" / ("auth_smoke.qml" if args.auth else "smoke.qml"), harness / "shell.qml"
        )
        shutil.copy(root / "tests/fake_helper.py", harness)
        shutil.copy(root / "tests/fake_auth_helper.py", harness)
        shutil.copy(root / "tests/fake_certs_helper.py", harness)
        runtime = harness / "runtime"
        runtime.mkdir(mode=0o700)
        env = os.environ | {
            "HOME": temporary,
            "XDG_CONFIG_HOME": temporary + "/config",
            "XDG_CACHE_HOME": temporary + "/cache",
            "XDG_DATA_HOME": temporary + "/data",
            "XDG_STATE_HOME": temporary + "/state",
            "XDG_RUNTIME_DIR": str(runtime),
            "QT_QPA_PLATFORM": "wayland" if args.wayland else "offscreen",
            "QT_QUICK_BACKEND": "software",
            "DMS_DISABLE_RESTART": "1",
            "DMS_SOCKET": str(runtime / "no-desktop-daemon.sock"),
        }
        for key in (
            "NIRI_SOCKET",
            "HYPRLAND_INSTANCE_SIGNATURE",
            "DISPLAY",
            "GNOME_KEYRING_CONTROL",
        ):
            env.pop(key, None)
        if not args.wayland:
            env.pop("WAYLAND_DISPLAY", None)
        bus_config = harness / "bus.conf"
        bus_config.write_text(
            "<busconfig><type>session</type><listen>unix:tmpdir=" + str(runtime) + "</listen>"
            '<policy context="default"><allow send_destination="*"/><allow receive_sender="*"/>'
            '<allow own="*"/></policy></busconfig>'
        )
        process = subprocess.Popen(
            [
                "dbus-run-session",
                "--config-file=" + str(bus_config),
                "--",
                "qs",
                "--no-color",
                "-p",
                str(harness),
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        try:
            output, _ = process.communicate(timeout=20)
        except subprocess.TimeoutExpired as exc:
            print(exc.output.decode() if isinstance(exc.output, bytes) else exc.output)
            raise
        finally:
            try:
                os.killpg(process.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            process.wait(timeout=5)
        print(output)
        assert process.returncode == 0, "QML process failed"
        assert "PASS: QML" in output, "Smoke test did not finish"
        assert not any(
            error in output
            for error in (
                "TypeError:",
                "ReferenceError:",
                "Unable to assign",
                "Binding loop detected",
            )
        )
        shutil.copy(harness / "preview.png", args.output)


if __name__ == "__main__":
    main()
