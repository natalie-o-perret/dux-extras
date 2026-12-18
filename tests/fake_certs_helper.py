"""Synthetic certificate protocol fixture. Never reads real stores or writes files."""

import json
import os
import sys
from pathlib import Path

request = json.loads(sys.stdin.readline())
state = Path(os.environ["XDG_RUNTIME_DIR"]) / "synthetic-yubikey-stage"
stage = int(state.read_text()) if state.exists() else 0
if request["action"] == "devices":
    stage = min(stage + 1, 2)
    state.write_text(str(stage))
listing = {
    "devices": ["piv:synthetic"] if stage == 1 else [],
    "sources": [
        {"id": "system", "label": "System trust", "kind": "system"},
        {"id": "files:/synthetic", "label": "~/.pki", "kind": "files"},
    ],
    "certificates": [
        {
            "id": "system#" + "a" * 64,
            "source": "system",
            "sha256": "a" * 64,
            "label": "Synthetic root",
            "subject": "CN=Synthetic root",
            "issuer": "CN=Synthetic root",
            "not_before": "2026-01-01T00:00:00+00:00",
            "not_after": "2036-01-01T00:00:00+00:00",
            "has_key": False,
            "can_export_key": False,
            "key_status": "Not available",
            "slot": "",
        },
        {
            "id": "files:/synthetic#" + "b" * 64,
            "source": "files:/synthetic",
            "sha256": "b" * 64,
            "label": "Synthetic client",
            "subject": "CN=Synthetic client",
            "issuer": "CN=Synthetic root",
            "not_before": "2026-01-01T00:00:00+00:00",
            "not_after": "2027-01-01T00:00:00+00:00",
            "has_key": True,
            "can_export_key": True,
            "key_status": "Available",
            "slot": "",
        },
    ],
}
if stage == 1:
    listing["sources"].append({"id": "piv:synthetic", "label": "YubiKey PIV", "kind": "piv"})
    listing["certificates"].append(
        listing["certificates"][1]
        | {
            "id": "piv:synthetic#9a#" + "b" * 64,
            "source": "piv:synthetic",
            "label": "Synthetic hardware client",
            "slot": "9a",
            "can_export_key": False,
            "key_status": "On YubiKey (not exportable)",
        }
    )
if request["action"] == "devices":
    result = {"devices": listing["devices"]}
elif request["action"] == "list":
    result = listing
else:
    result = {"message": "Synthetic export finished."}
print(json.dumps({"ok": True, "result": result}))
