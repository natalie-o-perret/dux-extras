"""Synthetic watcher that deliberately sends late responses while being cancelled."""

import json
import os
import signal
import sys
import time
from pathlib import Path

state = Path(os.environ["XDG_RUNTIME_DIR"]) / "synthetic-hotp-counter"
request = json.loads(sys.stdin.readline())


def emit(value):
    print(json.dumps({"ok": True, "result": value}), flush=True)


def snapshot():
    return {
        "accounts": [
            {
                "id": "synthetic-totp",
                "name": "demo@example.test",
                "issuer": "Example Mail",
                "type": "totp",
                "algorithm": "SHA1",
                "digits": 6,
                "period": 30,
                "counter": "0",
                "code": "123456",
                "expires": (int(time.time()) // 30 + 1) * 30000,
            },
            {
                "id": "synthetic-hotp",
                "name": "fixture",
                "issuer": "Example HOTP",
                "type": "hotp",
                "algorithm": "SHA1",
                "digits": 8,
                "period": 30,
                "counter": state.read_text() if state.exists() else "9007199254740993",
                "code": "12345678",
                "expires": 0,
            },
        ],
        "devices": [],
    }


if request["action"] == "watch":

    def cancelled(*_):
        value = snapshot()
        value["accounts"][0]["code"] = "999999"
        emit(value)
        time.sleep(0.15)
        sys.exit(0)

    signal.signal(signal.SIGTERM, cancelled)
    while True:
        emit(snapshot())
        time.sleep(0.2)
else:
    # A copy holds the clipboard longer, so tests can see whether closing killed it.
    time.sleep(1 if request["action"] == "copy" else 0.2)
    if request["action"] == "next":
        state.write_text(str(int(request["expected_counter"]) + 1))
    emit({"message": "Synthetic operation finished."})
