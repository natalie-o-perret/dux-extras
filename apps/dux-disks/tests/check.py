import json
import os
import subprocess
import sys
import tempfile
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))
import backend
from test_backend import fixture

package, quickshell = Path(sys.argv[1]), sys.argv[2]
with tempfile.TemporaryDirectory(prefix="dux-disks-check-") as temporary:
    root = Path(temporary)
    runtime = root / "runtime"
    runtime.mkdir(mode=0o700)
    snapshot = root / "snapshot.json"
    initial = backend.inventory(fixture())
    initial["disks"][0]["model"] = "Synthetic portable drive with a long model name"
    initial["disks"][0]["rows"][0]["label"] = "Synthetic partition with a long label"
    initial["disks"][0]["rows"][0].update(
        contentFilesystem="ext4", usage=None, usageStatus="unmounted"
    )
    initial["disks"].append(
        {
            **initial["disks"][0],
            "id": "/test/second",
            "device": "/dev/sdy",
            "table": "none",
            "blank": True,
            "rows": [],
        }
    )
    gib = 1024**3
    large = {
        **initial["disks"][0],
        "id": "/test/large",
        "device": "/dev/sdx",
        "model": "Synthetic encrypted disk",
        "size": 1024 * gib,
        "reason": "Encrypted disks are inspection-only.",
        "rows": [
            {
                **initial["disks"][0]["rows"][0],
                "id": "/test/boot", "device": "/dev/sdx1", "label": "Boot",
                "filesystem": "vfat", "contentFilesystem": "vfat", "size": gib,
                "mounts": ["/test/boot"], "canUnmount": False, "usageStatus": "available",
                "usage": {"total": gib, "used": gib // 4, "free": gib * 3 // 4},
            },
            {
                **initial["disks"][0]["rows"][1],
                "id": "/test/tiny-free", "device": "/dev/sdx",
                "offset": gib + backend.MIB, "size": backend.MIB,
            },
            {
                **initial["disks"][0]["rows"][0],
                "id": "/test/crypt", "device": "/dev/sdx2", "label": "Encrypted data",
                "filesystem": "crypto_LUKS", "contentFilesystem": "ext4",
                "offset": gib + 2 * backend.MIB, "size": 1023 * gib - 3 * backend.MIB,
                "mounts": [], "mountable": False, "canUnmount": False,
                "usageStatus": "available",
                "usage": {"total": 1020 * gib, "used": 612 * gib, "free": 408 * gib},
            },
        ],
    }
    initial["disks"].append(large)
    snapshot.write_text(json.dumps(initial))
    log = root / "requests.jsonl"
    fake = root / "helper.py"
    fake.write_text("""
import json, os, sys
from pathlib import Path
request = json.loads(sys.stdin.readline())
snapshot = Path(os.environ["TEST_SNAPSHOT"])
state = json.loads(snapshot.read_text())
with open(os.environ["TEST_LOG"], "a") as log:
    log.write(json.dumps(request) + "\\n")
if request["action"] == "scan":
    if request.get("testUnplug"):
        state["disks"] = [d for d in state["disks"] if d["id"] != "/test/second"]
        state["token"] = "unplugged"
        snapshot.write_text(json.dumps(state))
    if request.get("testUsage"):
        usage = state["disks"][1]["rows"][2]["usage"]
        usage["used"] += 1024**3
        usage["free"] -= 1024**3
        snapshot.write_text(json.dumps(state))
    print(json.dumps(state))
elif request["action"] == "delete":
    print(json.dumps({"ok": False, "error": "Test authentication cancelled"}))
    sys.exit(1)
else:
    if request["action"] in ("mount", "unmount"):
        mounted = request["action"] == "mount"
        state["disks"][0]["rows"][0]["mounts"] = (
            ["/run/media/test/A-long-synthetic-volume-name"] if mounted else []
        )
        state["disks"][0]["rows"][0]["canUnmount"] = mounted
        state["disks"][0]["rows"][0]["usageStatus"] = "available" if mounted else "unmounted"
        state["disks"][0]["rows"][0]["usage"] = (
            {"total": 20 * 1024**2, "used": 8 * 1024**2, "free": 12 * 1024**2}
            if mounted else None
        )
        state["disks"][0]["reason"] = "Unmount before editing" if mounted else ""
        state["token"] = "mounted" if mounted else "unmounted"
        snapshot.write_text(json.dumps(state))
    print(json.dumps({"ok": True, "message": "Fake operation completed"}))
""")
    env = {
        **os.environ,
        "HOME": str(root),
        "XDG_RUNTIME_DIR": str(runtime),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_CONFIG_HOME": str(root / "config"),
        "QT_QPA_PLATFORM": "offscreen",
        "QT_QUICK_BACKEND": "software",
        "QT_LOGGING_RULES": "qml.debug=true;qml.info=true",
        "QS_DISABLE_CRASH_HANDLER": "1",
        "TEST_PYTHON": sys.executable,
        "TEST_HELPER": str(fake),
        "TEST_SNAPSHOT": str(snapshot),
        "TEST_LOG": str(log),
    }
    for scale, (width, height) in product(
        ("1", "1.5"), ((360, 320), (520, 420), (760, 580), (960, 320), (1040, 740))
    ):
        snapshot.write_text(json.dumps(initial))
        log.write_text("")
        result = subprocess.run(
            [quickshell, "--no-color", "-p", str(package / "share/dux-disks/tests.qml")],
            env={
                **env,
                "QT_SCALE_FACTOR": scale,
                "TEST_WIDTH": str(width),
                "TEST_HEIGHT": str(height),
            },
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        output = result.stdout + result.stderr
        assert (
            result.returncode == 0
            and "DUX_DISKS_TEST_PASS" in output
            and "DUX_DISKS_TEST_FAIL" not in output
        ), output
        assert not any(
            error in output
            for error in (
                "TypeError:",
                "ReferenceError:",
                "Binding loop",
                "Unable to assign",
                "Cannot assign",
            )
        ), output
        requests = [json.loads(line) for line in log.read_text().splitlines()]
        operations = [r for r in requests if r["action"] != "scan"]
        assert [r["action"] for r in operations] == [
            "create",
            "format",
            "mount",
            "unmount",
            "delete",
        ], operations
        assert operations[0]["sizeMiB"] == 8 and operations[0]["confirm"] == "/dev/sdz"
        assert operations[1]["filesystem"] == "ext4" and operations[1]["label"] == "Data"
        print(f"QML workflow and responsive layout checks passed at {width}x{height}, {scale}x")

    # A missing service must produce a structured error, not empty output or stale success.
    result = subprocess.run(
        [str(package / "bin/dux-disks-helper")],
        input='{"action":"scan"}\n',
        env={**env, "DBUS_SYSTEM_BUS_ADDRESS": "unix:path=" + str(root / "absent-bus")},
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 1 and not json.loads(result.stdout)["ok"], result
    print("Missing-service error check passed")
