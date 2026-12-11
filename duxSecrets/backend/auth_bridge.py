"""Private pipe protocol for the local authenticator. Never logs seeds or QR contents."""

import contextlib
import fcntl
import glob
import json
import os
import re
import select
import signal
import stat
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

import secretstorage
from secretstorage.collection import get_collection_by_alias, search_items

from . import auth
from .bridge import MAX_REQUEST, RequestError, copy_until, parse_json

ATTRIBUTES = {"application": "dux-secrets", "purpose": "authenticator"}
CONTENT_TYPE = "application/vnd.dux.authenticator+json"
MAX_IMAGE = 20 * 1024 * 1024


def emit(value):
    print(json.dumps(value, ensure_ascii=True), flush=True)


@contextlib.contextmanager
def vault_lock():
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not runtime or not Path(runtime).is_absolute():
        raise RequestError("A private XDG_RUNTIME_DIR is required.")
    directory = os.stat(runtime)
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != os.getuid()
        or directory.st_mode & 0o077
    ):
        raise RequestError("The runtime directory is not private.")
    fd = os.open(
        Path(runtime) / "dux-authenticator.lock",
        os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC,
        0o600,
    )
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise RequestError("Unsafe authenticator lock file.")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def find_vault(connection):
    items = list(search_items(connection, ATTRIBUTES))
    if len(items) > 1:
        raise RequestError(
            "Multiple authenticator vaults found. Resolve the duplicate keyring entries first."
        )
    return items[0] if items else None


def read_vault(connection):
    item = find_vault(connection)
    if item is None:
        if get_collection_by_alias(connection, "default").is_locked():
            raise secretstorage.exceptions.LockedException()
        return None, []
    if item.is_locked():
        raise secretstorage.exceptions.LockedException()
    raw = item.get_secret()
    if len(raw) > MAX_REQUEST:
        raise RequestError("Authenticator vault is too large.")
    data = parse_json(raw)
    if not isinstance(data, dict) or set(data) != {"version", "accounts"} or data["version"] != 1:
        raise RequestError("Unsupported authenticator vault format. Nothing was changed.")
    entries = data["accounts"]
    if not isinstance(entries, list) or len(entries) > auth.MAX_ACCOUNTS:
        raise RequestError("Invalid authenticator account list.")
    validated = [auth.account(entry) for entry in entries]
    if validated != entries or len({entry["id"] for entry in validated}) != len(validated):
        raise RequestError("Authenticator vault is inconsistent. Nothing was changed.")
    return item, validated


def write_vault(connection, item, entries):
    data = json.dumps({"version": 1, "accounts": entries}, ensure_ascii=True).encode()
    if len(data) > MAX_REQUEST:
        raise RequestError("Authenticator vault is too large. Nothing was saved.")
    if item is None:
        collection = get_collection_by_alias(connection, "default")
        if collection.is_locked():
            raise secretstorage.exceptions.LockedException()
        collection.create_item(
            "Dux Authenticator", ATTRIBUTES, data, replace=False, content_type=CONTENT_TYPE
        )
    else:
        item.set_secret(data, content_type=CONTENT_TYPE)


def local_path(value):
    if not isinstance(value, str) or "\0" in value:
        raise RequestError("Invalid local file path.")
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme:
        if (
            parsed.scheme != "file"
            or parsed.netloc not in ("", "localhost")
            or parsed.query
            or parsed.fragment
        ):
            raise RequestError("Only local files are supported.")
        value = urllib.parse.unquote(parsed.path, errors="strict")
    if "\0" in value:
        raise RequestError("Invalid local file path.")
    path = Path(value)
    if not path.is_absolute():
        raise RequestError("Choose an absolute local file path.")
    return path


def read_file(value, limit):
    fd = os.open(local_path(value), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise RequestError("Choose a regular file within the size limit.")
        raw = file.read(limit + 1)
        if len(raw) > limit:
            raise RequestError("File is too large.")
        return raw


def qr_image(value):
    raw = read_file(value, MAX_IMAGE)
    if not (
        raw.startswith(b"\x89PNG\r\n\x1a\n")
        or raw.startswith(b"\xff\xd8\xff")
        or raw.startswith(b"RIFF")
        and raw[8:12] == b"WEBP"
    ):
        # Otherwise a text file with one otpauth:// URI per line, validated by the import batch.
        try:
            uris = [line.strip() for line in raw.decode("utf-8-sig").splitlines() if line.strip()]
        except UnicodeDecodeError:
            uris = []
        if not uris or len(raw) > MAX_REQUEST:
            raise RequestError(
                "Use a PNG, JPEG or WebP QR image, or a text file of otpauth:// URIs."
            )
        return uris
    env = os.environ | {
        "MAGICK_MEMORY_LIMIT": "128MiB",
        "MAGICK_MAP_LIMIT": "128MiB",
        "MAGICK_DISK_LIMIT": "0",
        "MAGICK_THREAD_LIMIT": "2",
    }
    command = [
        "zbarimg",
        "--quiet",
        "--raw",
        "--set",
        "*.enable=0",
        "--set",
        "qrcode.enable=1",
        "-",
    ]
    result = subprocess.run(  # noqa: S603 - fixed decoder, image bytes only on stdin
        command,
        input=raw,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        timeout=20,
    )
    if result.returncode or not result.stdout or len(result.stdout) > MAX_REQUEST:
        raise RequestError("No readable QR code found in this image.")
    return result.stdout.decode("utf-8").splitlines()


def import_images(paths):
    if not isinstance(paths, list) or not 1 <= len(paths) <= 100:
        raise RequestError("Select all Google export QR images, up to 100 files.")
    batch = auth.ImportBatch()
    for path in paths:
        for uri in qr_image(path):
            batch.add(uri)
    return batch.entries()


def camera_devices():
    devices = []
    for device in sorted(glob.glob("/dev/video[0-9]*")):
        name = Path("/sys/class/video4linux") / Path(device).name / "name"
        try:
            label = name.read_text().strip()[:128]
        except OSError:
            label = Path(device).name
        devices.append({"path": device, "label": label + " (" + device + ")"})
    return devices


def scan_camera(device, timeout=120):
    if not isinstance(device, str) or not re.fullmatch(r"/dev/video[0-9]+", device):
        raise RequestError("Choose a local video device.")
    command = [
        "zbarcam",
        "--quiet",
        "--nodisplay",
        "--raw",
        "--set",
        "*.enable=0",
        "--set",
        "qrcode.enable=1",
        device,
    ]
    child = subprocess.Popen(  # noqa: S603 - validated device, no shell or QR data in argv
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    batch = auth.ImportBatch()
    buffer = b""
    deadline = time.monotonic() + timeout
    try:
        while time.monotonic() < deadline:
            if not select.select([child.stdout], [], [], 0.25)[0]:
                continue
            data = os.read(child.stdout.fileno(), 8192)
            if not data:
                raise RequestError("Camera unavailable. Try another device or import QR images.")
            buffer += data
            if len(buffer) > MAX_REQUEST:
                raise RequestError("Camera QR output is too large.")
            while b"\n" in buffer:
                raw, buffer = buffer.split(b"\n", 1)
                uri = raw.decode("utf-8").strip()
                if not uri.startswith(("otpauth://", "otpauth-migration://")):
                    continue
                batch.add(uri)
                emit({"ok": True, "event": "scan", **batch.progress()})
                if batch.complete():
                    return batch.entries()
        raise RequestError("Camera timed out. No accounts were imported.")
    finally:
        try:
            os.killpg(child.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        try:
            child.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(child.pid, signal.SIGKILL)
            child.wait()


def export_file(value, raw):
    destination = local_path(value)
    name = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=destination.parent, prefix=".dux-auth-", delete=False
        ) as file:
            name = file.name
            file.write(raw)
            file.flush()
            os.fsync(file.fileno())
        # shortcut: atomic publication needs hard links, use renameat2 for direct FAT exports
        os.link(name, destination, follow_symlinks=False)
        directory = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    except FileExistsError as exc:
        raise RequestError("This file already exists. Choose a new backup file name.") from exc
    finally:
        if name is not None:
            os.unlink(name)


EDITABLE = ("issuer", "name", "type", "algorithm", "digits", "period")


def edit_changes(request):
    """Editable fields from an edit request. account() validates every value afterwards."""
    changes = {key: request[key] for key in EDITABLE if key in request}
    if "counter" in request:
        # Counters travel as strings: JavaScript numbers lose precision past 2^53.
        counter = request["counter"]
        if not isinstance(counter, str) or not counter.isdigit() or len(counter) > 20:
            raise RequestError("Invalid HOTP counter.")
        changes["counter"] = int(counter)
    # The seed is write-only: an empty value keeps the current one.
    if request.get("secret"):
        changes["secret"] = request["secret"]
    return changes


def dispatch(request, connection):
    action = request.get("action")
    if action == "list":
        _, entries = read_vault(connection)
        return {"accounts": auth.snapshot(entries), "devices": camera_devices()}
    if action == "unlock":
        item = find_vault(connection)
        target = item if item else get_collection_by_alias(connection, "default")
        target.unlock(timeout=60)
        if target.is_locked():
            raise RequestError("The keyring was not unlocked.")
        return {"message": "Keyring unlocked."}
    if action == "copy":
        _, entries = read_vault(connection)
        entry = next((e for e in entries if e["id"] == request.get("id")), None)
        if entry is None:
            raise RequestError("Account not found. Refresh the list.")
        now = time.time()
        lifetime = (
            min(30, entry["period"] - int(now) % entry["period"]) if entry["type"] == "totp" else 30
        )
        copy_until(auth.otp(entry, now), lifetime)
        return {"message": "Code copied until it expires. History hint enabled."}
    if action == "export":
        _, entries = read_vault(connection)
        if not entries:
            raise RequestError("There are no accounts to export.")
        raw = auth.export_aegis(entries, request.get("password"))
        export_file(request.get("path"), raw)
        return {"message": "Encrypted Aegis backup saved."}

    if action == "reorder":
        ids = request.get("ids")
        with vault_lock():
            item, entries = read_vault(connection)
            by_id = {entry["id"]: entry for entry in entries}
            if (
                not isinstance(ids, list)
                or not all(isinstance(value, str) for value in ids)
                or sorted(ids) != sorted(by_id)
            ):
                raise RequestError("The accounts changed. Refresh before reordering.")
            if ids != [entry["id"] for entry in entries]:
                write_vault(connection, item, [by_id[value] for value in ids])
            return {"message": "Order saved."}

    imported = None
    if action == "import_uri":
        batch = auth.ImportBatch()
        batch.add(request.get("uri"))
        imported = batch.entries()
    elif action == "import_images":
        imported = import_images(request.get("paths"))
    elif action == "scan_camera":
        imported = scan_camera(request.get("device"))
    elif action == "import_backup":
        imported = auth.import_aegis(
            read_file(request.get("path"), auth.MAX_BACKUP), request.get("password", "")
        )
    elif action not in ("next", "delete", "edit"):
        raise RequestError("Unsupported authenticator action.")

    with vault_lock():
        item, entries = read_vault(connection)
        if imported is not None:
            merged, added = auth.merge_accounts(entries, imported)
            if added:
                write_vault(connection, item, merged)
            return {"message": f"Imported {added} accounts. Existing accounts were kept."}
        entry = next((e for e in entries if e["id"] == request.get("id")), None)
        if entry is None:
            raise RequestError("Account not found. Refresh the list.")
        if request.get("expected_counter") != str(entry["counter"]):
            raise RequestError("This account changed. Refresh before continuing.")
        if action == "delete":
            entries = [e for e in entries if e["id"] != entry["id"]]
        elif action == "edit":
            edited = auth.account(entry | edit_changes(request))
            entries = [edited if e is entry else e for e in entries]
        else:
            if entry["type"] != "hotp" or entry["counter"] == 2**64 - 1:
                raise RequestError("This account's counter cannot be advanced.")
            entry["counter"] += 1
        write_vault(connection, item, entries)
        messages = {"delete": "Account removed.", "edit": "Account saved."}
        return {"message": messages.get(action, "HOTP counter advanced.")}


def answer(request, connection):
    try:
        return {"ok": True, "result": dispatch(request, connection)}
    except secretstorage.exceptions.LockedException:
        return {
            "ok": False,
            "locked": True,
            "error": "Unlock your system keyring to see the codes.",
        }
    except secretstorage.exceptions.ItemNotFoundException:
        return {
            "ok": False,
            "error": "No default keyring found. Configure one in your Secret Service provider.",
        }
    except RequestError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception:
        return {
            "ok": False,
            "error": "Operation failed. Check the keyring, file or camera and retry.",
        }


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    connection = None
    try:
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise RequestError("Request is too large.")
        request = parse_json(raw)
        if not isinstance(request, dict):
            raise RequestError("Invalid request.")
        connection = secretstorage.dbus_init()
        if request.get("action") == "watch":
            while True:
                emit(answer({"action": "list"}, connection))
                time.sleep(0.5)
        else:
            emit(answer(request, connection))
    except RequestError as exc:
        emit({"ok": False, "error": str(exc)})
    except Exception:
        emit({"ok": False, "error": "Authenticator could not connect to Secret Service."})
    finally:
        if connection is not None:
            connection.close()


if __name__ == "__main__":
    main()
