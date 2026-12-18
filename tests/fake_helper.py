"""Synthetic protocol fixture. Never connects to D-Bus or a real clipboard."""

import json
import sys
import time

request = json.loads(sys.stdin.readline())
if request["action"] in ("reveal", "copy"):
    # A copy holds the clipboard longer, so tests can see whether closing killed it.
    time.sleep(1 if request["action"] == "copy" else 0.2)
collection = {"path": "/test/keyring", "label": "Login", "locked": False}
item = {
    "path": "/test/keyring/1",
    "label": "Example application token",
    "attributes": {"application": "Example", "account": "demo@example.test"},
    "locked": False,
    "modified": 123,
}
results = {
    "collections": [collection],
    "items": [item],
    "all_items": [item | {"collection": collection["path"]}],
    "reveal": {"value": "synthetic-preview-only", "encoding": "text", "truncated": False},
    "copy": {"encoding": "text"},
}
print(json.dumps({"ok": True, "result": results.get(request["action"], item)}))
