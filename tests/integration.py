"""GNOME Keyring smoke test with its own session bus, runtime and empty home."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import secretstorage
from auth_integration import check_authenticator
from secretstorage.collection import get_collection_by_alias

from backend.bridge import item_metadata


def main():
    if "--inside" not in sys.argv:
        with tempfile.TemporaryDirectory(prefix="dux-secrets-keyring-") as temporary:
            runtime = temporary + "/runtime"
            os.mkdir(runtime, mode=0o700)
            env = os.environ | {
                "HOME": temporary,
                "XDG_CONFIG_HOME": temporary + "/config",
                "XDG_DATA_HOME": temporary + "/data",
                "XDG_CACHE_HOME": temporary + "/cache",
                "XDG_RUNTIME_DIR": runtime,
                "GNOME_KEYRING_CONTROL": runtime + "/keyring",
                "DUX_SECRETS_TEST_SESSION": "1",
                "DUX_SECRETS_PARENT_BUS": os.environ.get("DBUS_SESSION_BUS_ADDRESS", ""),
            }
            env.pop("DISPLAY", None)
            env.pop("WAYLAND_DISPLAY", None)
            subprocess.run(
                ["dbus-run-session", "--", sys.executable, __file__, "--inside"],
                env=env,
                check=True,
            )
        return

    assert os.environ.get("DUX_SECRETS_TEST_SESSION") == "1"
    assert os.environ["DBUS_SESSION_BUS_ADDRESS"] != os.environ["DUX_SECRETS_PARENT_BUS"]
    connection = secretstorage.dbus_init()
    try:
        # D-Bus activates the provider with the isolated environment, not the desktop's.
        collection = get_collection_by_alias(connection, "session")
        assert list(collection.get_all_items()) == [], "Test keyring must start empty"

        def request(action, **values):
            helper = os.environ.get("DUX_SECRETS_HELPER")
            command = (
                [helper]
                if helper
                else [
                    sys.executable,
                    str(
                        Path(__file__).resolve().parents[1] / "plugins/duxSecrets/backend/bridge.py"
                    ),
                ]
            )
            result = subprocess.run(
                command,
                input=json.dumps(
                    {"action": action, "collection": collection.collection_path, **values}
                ),
                capture_output=True,
                text=True,
                check=True,
                timeout=10,
            )
            response = json.loads(result.stdout)
            assert response["ok"], response.get("error")
            return response["result"]

        item = request(
            "create_item",
            label="Synthetic Dux test",
            attributes='{"test":"dux"}',
            secret="AP8=",
            encoding="base64",
        )
        assert request("items")[0]["path"] == item["path"]
        assert request("reveal", item=item["path"])["value"] == "AP8="
        updated = request(
            "set_attributes",
            item=item["path"],
            attributes='{"test":"updated"}',
            expected=item["attributes"],
        )
        assert updated["attributes"] == {"test": "updated"}
        request(
            "replace_secret",
            item=item["path"],
            expected=updated,
            secret="synthetic replacement",
            encoding="text",
        )
        assert request("reveal", item=item["path"])["value"] == "synthetic replacement"
        live_item = next(collection.get_all_items())
        request("delete_item", item=item["path"], expected=item_metadata(live_item))
        assert request("items") == []
        print("PASS: isolated GNOME Keyring create/list/reveal/edit/replace/delete")
        check_authenticator(connection, collection)
    finally:
        connection.close()


if __name__ == "__main__":
    main()
