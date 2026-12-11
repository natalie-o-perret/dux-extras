"""One request and one response over private stdin/stdout pipes, never argv or files."""

import base64
import binascii
import json
import signal
import subprocess
import sys
import unicodedata

import secretstorage
from secretstorage.collection import create_collection, get_all_collections

MAX_REQUEST = 1024 * 1024
PREVIEW_LIMIT = 4096


class RequestError(Exception):
    pass


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise RequestError("Duplicate JSON keys are not allowed.")
        result[key] = value
    return result


def parse_json(text):
    try:
        return json.loads(text, object_pairs_hook=unique_object)
    except (ValueError, TypeError) as exc:
        raise RequestError("Invalid JSON.") from exc


def label(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 4096 or "\0" in value:
        raise RequestError("Use a non-empty label of at most 4096 characters.")
    return value


def attributes(text):
    value = parse_json(text)
    if not isinstance(value, dict) or any(
        not isinstance(v, str) or "\0" in k or "\0" in v for k, v in value.items()
    ):
        raise RequestError("Attributes must be a JSON object with string values.")
    return value


def secret_bytes(request):
    value = request.get("secret")
    if not isinstance(value, str):
        raise RequestError("A secret value is required.")
    match request.get("encoding", "text"):
        case "text":
            return value.encode("utf-8"), "text/plain; charset=utf-8"
        case "base64":
            try:
                return base64.b64decode(value, validate=True), "application/octet-stream"
            except (ValueError, binascii.Error) as exc:
                raise RequestError("Invalid Base64. No secret was written.") from exc
        case _:
            raise RequestError("Unsupported secret encoding.")


def encode_secret(value, encoding):
    if encoding == "auto":
        try:
            text = value.decode("utf-8")
            if any(unicodedata.category(c) in ("Cc", "Cf") and c not in "\n\t" for c in text):
                raise UnicodeError
            return text, "text"
        except UnicodeError:
            encoding = "base64"
    if encoding == "base64":
        return base64.b64encode(value).decode("ascii"), "base64"
    if encoding == "hex":
        return value.hex(), "hex"
    raise RequestError("Unsupported display encoding.")


def item_metadata(item):
    return {
        "path": item.item_path,
        "label": item.get_label(),
        "attributes": item.get_attributes(),
        "modified": item.get_modified(),
        "locked": item.is_locked(),
    }


def collection_metadata(collection):
    return {
        "path": collection.collection_path,
        "label": collection.get_label(),
        "locked": collection.is_locked(),
    }


def unchanged(actual, expected):
    if actual != expected:
        raise RequestError("This record changed. Refresh before editing it.")


def copy_until(value, lifetime):
    """Serve every paste until lifetime ends.

    Browsers can read a selection more than once per paste, which breaks paste-once owners.
    """
    if type(lifetime) is not int or not 1 <= lifetime <= 30:
        raise RequestError("Invalid clipboard lifetime.")
    command = ["timeout", "--kill-after=1s", f"{lifetime}s", "wl-copy", "--foreground"]
    command += ["--sensitive", "--type", "text/plain;charset=utf-8"]
    # A new session keeps the owner alive when the UI stops this helper. timeout still ends it.
    child = subprocess.Popen(  # noqa: S603 - fixed executable and flags, secret only on stdin
        command,
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    child.stdin.write(value.encode("utf-8"))
    child.stdin.close()
    try:
        returncode = child.wait(timeout=0.5)
    except subprocess.TimeoutExpired:
        return
    if returncode not in (0, 124):
        raise RequestError("Clipboard unavailable. The sensitive-copy operation failed.")


def dispatch(request, connection):
    if not isinstance(request, dict) or not isinstance(request.get("action"), str):
        raise RequestError("Invalid request.")
    action = request["action"]
    if action == "collections":
        return [collection_metadata(c) for c in get_all_collections(connection)]
    if action == "create_collection":
        return collection_metadata(create_collection(connection, label(request.get("label"))))

    if action == "all_items":
        return [
            item_metadata(item) | {"collection": c.collection_path}
            for c in get_all_collections(connection)
            if not c.is_locked()
            for item in c.get_all_items()
        ]

    collections = {c.collection_path: c for c in get_all_collections(connection)}
    collection = collections.get(request.get("collection"))
    if collection is None:
        raise RequestError("Collection not found. Refresh the list.")
    if action in ("lock", "unlock"):
        if action == "lock":
            collection.lock()
        else:
            collection.unlock(timeout=60)
        if collection.is_locked() != (action == "lock"):
            raise RequestError("The provider did not change the collection's lock state.")
        return collection_metadata(collection)
    if action == "rename_collection":
        new_label = label(request.get("label"))
        unchanged(collection.get_label(), request.get("expected"))
        collection.set_label(new_label)
        return collection_metadata(collection)
    if collection.is_locked():
        raise RequestError("Unlock this collection first.")
    if action == "items":
        return [item_metadata(item) for item in collection.get_all_items()]
    if action == "create_item":
        new_label = label(request.get("label"))
        new_attributes = attributes(request.get("attributes"))
        value, content_type = secret_bytes(request)
        return item_metadata(
            collection.create_item(
                new_label, new_attributes, value, replace=False, content_type=content_type
            )
        )
    items = {item.item_path: item for item in collection.get_all_items()}
    if action == "delete_collection":
        unchanged(collection.get_label(), request.get("confirmation"))
        unchanged(sorted(items), request.get("expected_items"))
        collection.delete()
        return None
    item = items.get(request.get("item"))
    if item is None:
        raise RequestError("Item not found in this collection. Refresh the list.")
    if action == "rename_item":
        new_label = label(request.get("label"))
        unchanged(item.get_label(), request.get("expected"))
        item.set_label(new_label)
        return item_metadata(item)
    if action == "set_attributes":
        new_attributes = attributes(request.get("attributes"))
        unchanged(item.get_attributes(), request.get("expected"))
        item.set_attributes(new_attributes)
        return item_metadata(item)
    if action in ("replace_secret", "delete_item"):
        unchanged(item_metadata(item), request.get("expected"))
        if action == "delete_item":
            item.delete()
            return None
        value, _ = secret_bytes(request)
        item.set_secret(value, content_type=item.get_secret_content_type())
        return item_metadata(item)
    if action in ("reveal", "copy"):
        value, encoding = encode_secret(item.get_secret(), request.get("encoding", "auto"))
        if action == "copy":
            copy_until(value, 30)
            return {"encoding": encoding}
        return {
            "value": value[:PREVIEW_LIMIT],
            "encoding": encoding,
            "truncated": len(value) > PREVIEW_LIMIT,
        }
    raise RequestError("Unsupported action.")


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    connection = None
    try:
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise RequestError("Request is too large.")
        request = parse_json(raw)
        connection = secretstorage.dbus_init()
        result = {"ok": True, "result": dispatch(request, connection)}
    except RequestError as exc:
        result = {"ok": False, "error": str(exc)}
    except secretstorage.exceptions.LockedException:
        result = {"ok": False, "error": "Unlock this collection first."}
    except secretstorage.exceptions.PromptDismissedException:
        result = {"ok": False, "error": "The provider prompt was cancelled."}
    except Exception:
        # Provider errors can contain private metadata. Never echo exceptions or requests.
        result = {
            "ok": False,
            "error": "Provider error. Refresh to check the current state before retrying.",
        }
    finally:
        if connection is not None:
            connection.close()
    print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
