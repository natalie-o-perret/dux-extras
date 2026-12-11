"""Synthetic authenticator checks inside integration.py's private D-Bus session."""

import concurrent.futures
import json
import os
import select
import subprocess
import sys
from pathlib import Path

from secretstorage.collection import SERVICE_IFACE
from secretstorage.defines import SS_PATH
from secretstorage.util import DBusAddressWrapper
from test_auth import PASSWORD, SECRET, URI, google_uri

from backend import auth


def check_authenticator(connection, collection):
    assert os.environ.get("DUX_SECRETS_TEST_SESSION") == "1"
    assert os.environ["DBUS_SESSION_BUS_ADDRESS"] != os.environ["DUX_SECRETS_PARENT_BUS"]
    service = DBusAddressWrapper(SS_PATH, SERVICE_IFACE, connection)
    service.call("SetAlias", "so", "default", collection.collection_path)
    helper = os.environ.get("DUX_AUTHENTICATOR_HELPER")
    command = [helper] if helper else [sys.executable, "-m", "backend.auth_bridge"]

    def request(action, expect_ok=True, **values):
        result = subprocess.run(
            command,
            input=json.dumps({"action": action, **values}) + "\n",
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        assert not result.stderr, "The helper wrote to stderr"
        assert SECRET not in result.stdout, "The helper exposed a seed"
        response = json.loads(result.stdout)
        assert response["ok"] == expect_ok, response.get("error")
        return response.get("result", response)

    assert request("list")["accounts"] == []
    request("import_uri", uri=URI)
    first = request("list")["accounts"][0]
    assert first["code"] == auth.otp(auth.uri_account(URI))
    assert "secret" not in first
    assert "Imported 0" in request("import_uri", uri=URI)["message"]
    assert request("list")["accounts"][0]["id"] == first["id"]

    paths = []
    for index in range(2):
        path = Path(os.environ["XDG_RUNTIME_DIR"]) / f"synthetic-qr-{index}.png"
        subprocess.run(
            ["qrencode", "-o", str(path)],
            input=google_uri(index, 2, name=f"batch-{index}").encode(),
            check=True,
        )
        paths.append(str(path))
    request("import_images", expect_ok=False, paths=paths[:1])
    assert len(request("list")["accounts"]) == 1
    request("import_images", paths=list(reversed(paths)))
    assert len(request("list")["accounts"]) == 3

    hotp_uri = "otpauth://hotp/Test:counter?secret=" + SECRET + "&counter=9007199254740993"
    request("import_uri", uri=hotp_uri)
    hotp = next(e for e in request("list")["accounts"] if e["type"] == "hotp")
    assert hotp["counter"] == "9007199254740993"
    request("next", id=hotp["id"], expected_counter=hotp["counter"])
    request("next", expect_ok=False, id=hotp["id"], expected_counter=hotp["counter"])
    request("import_uri", uri=hotp_uri)
    assert (
        next(e for e in request("list")["accounts"] if e["type"] == "hotp")["counter"]
        == "9007199254740994"
    )

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(request, "import_uri", uri=URI.replace("fixture?", f"parallel-{i}?"))
            for i in range(2)
        ]
        for future in futures:
            future.result()
    assert len(request("list")["accounts"]) == 6, "A concurrent import lost an account"

    backup = str(Path(os.environ["XDG_RUNTIME_DIR"]) / "encrypted-backup.json")
    request("export", path=backup, password=PASSWORD)
    request("export", expect_ok=False, path=backup, password=PASSWORD)
    request("import_backup", expect_ok=False, path=backup, password="wrong password")
    request("import_backup", path=backup, password=PASSWORD)
    assert len(request("list")["accounts"]) == 6

    watcher = subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        watcher.stdin.write('{"action":"watch"}\n')
        watcher.stdin.flush()
        assert select.select([watcher.stdout], [], [], 10)[0], "Watcher did not answer"
        raw = watcher.stdout.readline()
        assert SECRET not in raw
        assert len(json.loads(raw)["result"]["accounts"]) == 6
        assert SECRET.encode() not in Path(f"/proc/{watcher.pid}/cmdline").read_bytes()
    finally:
        watcher.terminate()
        watcher.wait(timeout=5)
        watcher.stdin.close()
        watcher.stdout.close()
        watcher.stderr.close()

    for entry in request("list")["accounts"]:
        request("delete", id=entry["id"], expected_counter=entry["counter"])
    assert request("list")["accounts"] == []
    print("PASS: isolated authenticator QR batches, counters, concurrent imports, backup and watch")
