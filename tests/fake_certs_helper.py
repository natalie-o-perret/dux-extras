"""Synthetic certificate protocol fixture. Never reads real stores or writes files."""

import json
import sys

request = json.loads(sys.stdin.readline())
listing = {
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
        },
    ],
}
result = listing if request["action"] == "list" else {"message": "Synthetic export finished."}
print(json.dumps({"ok": True, "result": result}))
