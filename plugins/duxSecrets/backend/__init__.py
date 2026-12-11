"""Local Secret Service, authenticator and certificate helpers."""

import importlib.util
import json
import sys


def _missing(module):
    try:
        return importlib.util.find_spec(module) is None
    except ModuleNotFoundError:
        return True


# Outside Nix, dependencies come from the system. Reply in the helper protocol, not a traceback.
_MISSING = [m for m in ("secretstorage", "cryptography", "google.protobuf") if _missing(m)]
if _MISSING:
    names = ", ".join(m.replace("google.protobuf", "protobuf") for m in _MISSING)
    print(json.dumps({"ok": False, "error": f"Install the Python modules: {names}."}), flush=True)
    sys.exit(1)
