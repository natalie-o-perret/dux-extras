"""OTP validation, Google migration and interoperable encrypted Aegis backups."""

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from google.protobuf.message import DecodeError

from .bridge import RequestError, parse_json
from .google_migration import MigrationPayload

MAX_ACCOUNTS = 1000
MAX_BACKUP = 16 * 1024 * 1024
ALGORITHMS = {"SHA1", "SHA256", "SHA512"}


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise RequestError("Invalid OTP numeric parameter.")
    return value


def decode_secret(value):
    if not isinstance(value, str):
        raise RequestError("The OTP secret must be Base32 text.")
    value = "".join(value.split()).upper().rstrip("=")
    if not value or len(value) > 2048:
        raise RequestError("Invalid OTP secret length.")
    try:
        raw = base64.b32decode(value + "=" * (-len(value) % 8))
    except ValueError as exc:
        raise RequestError("Invalid Base32 OTP secret.") from exc
    if not raw or base64.b32encode(raw).decode().rstrip("=") != value:
        raise RequestError("Invalid Base32 OTP secret.")
    return raw


def account(value):
    if not isinstance(value, dict):
        raise RequestError("Invalid OTP account.")
    result = dict(value)
    for key in ("name", "issuer"):
        field = result.get(key, "")
        if not isinstance(field, str) or "\0" in field or len(field) > 1024:
            raise RequestError("Invalid account label.")
        result[key] = field
    if not result["name"] and not result["issuer"]:
        raise RequestError("An account name or issuer is required.")
    if result.get("type", "totp") not in ("totp", "hotp"):
        raise RequestError("Only TOTP and HOTP accounts are supported. Nothing was imported.")
    result["type"] = result.get("type", "totp")
    algorithm = result.get("algorithm", "SHA1")
    if not isinstance(algorithm, str) or algorithm.upper() not in ALGORITHMS:
        raise RequestError("Unsupported OTP algorithm. Nothing was imported.")
    result["algorithm"] = algorithm.upper()
    result["secret"] = base64.b32encode(decode_secret(result.get("secret"))).decode().rstrip("=")
    result["digits"] = integer(result.get("digits", 6), 6, 8)
    if result["digits"] not in (6, 8):
        raise RequestError("Only six- and eight-digit codes are supported.")
    result["period"] = integer(result.get("period", 30), 1, 86400)
    result["counter"] = integer(result.get("counter", 0), 0, 2**64 - 1)
    try:
        result["id"] = str(uuid.UUID(result["id"])) if "id" in result else str(uuid.uuid4())
    except (ValueError, TypeError, AttributeError) as exc:
        raise RequestError("Invalid account identifier.") from exc
    return {
        key: result[key]
        for key in (
            "id",
            "name",
            "issuer",
            "type",
            "secret",
            "algorithm",
            "digits",
            "period",
            "counter",
        )
    }


def otp(entry, timestamp=None):
    timestamp = time.time() if timestamp is None else timestamp
    if timestamp < 0:
        raise RequestError("The system clock is invalid.")
    counter = int(timestamp) // entry["period"] if entry["type"] == "totp" else entry["counter"]
    digest = hmac.new(
        decode_secret(entry["secret"]), counter.to_bytes(8, "big"), entry["algorithm"].lower()
    ).digest()
    offset = digest[-1] & 15
    number = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(number % 10 ** entry["digits"]).zfill(entry["digits"])


def snapshot(entries, timestamp=None):
    timestamp = time.time() if timestamp is None else timestamp
    result = []
    for entry in entries:
        visible = {key: value for key, value in entry.items() if key != "secret"}
        visible["counter"] = str(entry["counter"])
        visible["code"] = otp(entry, timestamp)
        visible["expires"] = (
            (int(timestamp) // entry["period"] + 1) * entry["period"] * 1000
            if entry["type"] == "totp"
            else 0
        )
        result.append(visible)
    return result


def uri_account(uri):
    if not isinstance(uri, str) or len(uri) > 65536:
        raise RequestError("Invalid OTP URI.")
    try:
        parsed = urllib.parse.urlsplit(uri.strip())
        pairs = urllib.parse.parse_qsl(
            parsed.query, keep_blank_values=True, strict_parsing=True, errors="strict"
        )
        label = urllib.parse.unquote(parsed.path.removeprefix("/"), errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise RequestError("Invalid OTP URI parameters.") from exc
    if parsed.scheme != "otpauth" or parsed.netloc not in ("totp", "hotp") or parsed.fragment:
        raise RequestError("Use an otpauth:// URI or a Google Authenticator export QR.")
    params = dict(pairs)
    if len(params) != len(pairs):
        raise RequestError("Duplicate OTP URI parameters are not allowed.")
    if set(params) - {"secret", "issuer", "algorithm", "digits", "period", "counter"}:
        raise RequestError("Unsupported OTP URI parameters. Nothing was imported.")
    prefix, separator, name = label.partition(":")
    issuer = params.get("issuer", prefix if separator else "")
    if separator and issuer and issuer != prefix:
        raise RequestError("The issuer and account label disagree.")
    try:
        if parsed.netloc == "hotp" and "counter" not in params:
            raise RequestError("HOTP requires an explicit counter.")
        return account(
            {
                "name": name if separator else label,
                "issuer": issuer,
                "secret": params.get("secret"),
                "type": parsed.netloc,
                "algorithm": params.get("algorithm", "SHA1"),
                "digits": int(params.get("digits", "6")),
                "period": int(params.get("period", "30")),
                "counter": int(params.get("counter", "0")),
            }
        )
    except (ValueError, UnicodeError) as exc:
        raise RequestError("Invalid OTP URI parameters.") from exc


def google_payload(uri):
    if not isinstance(uri, str) or len(uri) > 65536:
        raise RequestError("Invalid Google export URI.")
    try:
        parsed = urllib.parse.urlsplit(uri.strip())
        data = urllib.parse.unquote(parsed.query.removeprefix("data="), errors="strict")
    except (ValueError, UnicodeError) as exc:
        raise RequestError("Invalid Google export URI.") from exc
    if parsed.scheme != "otpauth-migration" or parsed.netloc != "offline" or parsed.fragment:
        raise RequestError("Not a Google Authenticator export URI.")
    parts = parsed.query.split("&")
    if len(parts) != 1 or not parts[0].startswith("data="):
        raise RequestError("Invalid Google export data.")
    try:
        raw = base64.b64decode(data + "=" * (-len(data) % 4), altchars=b"-_", validate=True)
        payload = MigrationPayload.FromString(raw)
    except (ValueError, DecodeError) as exc:
        raise RequestError("Invalid Google Authenticator export.") from exc
    if payload.version not in (0, 1):
        raise RequestError("Unsupported Google export version.")
    size = integer(payload.batch_size or 1, 1, 100)
    index = integer(payload.batch_index, 0, size - 1)
    entries = []
    for source in payload.otp_parameters:
        if (
            source.algorithm not in (1, 2, 3)
            or source.digits not in (1, 2)
            or source.type not in (1, 2)
        ):
            raise RequestError("Unsupported account in the Google export. Nothing was imported.")
        name = source.name
        if source.issuer and name.startswith(source.issuer + ":"):
            name = name[len(source.issuer) + 1 :]
        entries.append(
            account(
                {
                    "name": name,
                    "issuer": source.issuer,
                    "secret": base64.b32encode(source.secret).decode(),
                    "algorithm": {1: "SHA1", 2: "SHA256", 3: "SHA512"}[source.algorithm],
                    "digits": {1: 6, 2: 8}[source.digits],
                    "type": "hotp" if source.type == 1 else "totp",
                    "counter": source.counter,
                }
            )
        )
    if not entries or len(entries) > MAX_ACCOUNTS:
        raise RequestError("The Google export contains no supported accounts or is too large.")
    return (payload.version, payload.batch_id, size), index, hashlib.sha256(raw).digest(), entries


class ImportBatch:
    def __init__(self):
        self.batches = {}
        self.uris = {}

    def add(self, uri):
        if not isinstance(uri, str):
            raise RequestError("Invalid OTP URI.")
        uri = uri.strip()
        if uri.startswith("otpauth-migration://"):
            key, index, fingerprint, entries = google_payload(uri)
            if self.batches and key not in self.batches:
                raise RequestError("Scan QR parts from the same Google export.")
            batch = self.batches.setdefault(key, {})
            if index in batch and batch[index][0] != fingerprint:
                raise RequestError("Conflicting Google export parts. Start the import again.")
            batch[index] = (fingerprint, entries)
        else:
            self.uris.setdefault(uri, uri_account(uri))
        if (
            sum(len(part[1]) for parts in self.batches.values() for part in parts.values())
            + len(self.uris)
            > MAX_ACCOUNTS
        ):
            raise RequestError("Import is too large.")

    def progress(self):
        return {
            "parts": sum(len(parts) for parts in self.batches.values()) + len(self.uris),
            "total": sum(key[2] for key in self.batches) + len(self.uris),
        }

    def complete(self):
        progress = self.progress()
        return progress["total"] > 0 and progress["parts"] == progress["total"]

    def entries(self):
        if not self.complete():
            progress = self.progress()
            raise RequestError(
                f"Google export is incomplete ({progress['parts']}/{progress['total']} QR parts). "
                "Nothing was imported."
            )
        entries = list(self.uris.values())
        for key, parts in self.batches.items():
            for index in range(key[2]):
                entries.extend(parts[index][1])
        if len(entries) > MAX_ACCOUNTS:
            raise RequestError("Too many accounts. Nothing was imported.")
        return entries


def merge_accounts(existing, imported):
    def identity(entry):
        return tuple(
            entry[key]
            for key in ("type", "issuer", "name", "secret", "algorithm", "digits", "period")
        )

    result = list(existing)
    seen = {identity(entry) for entry in result}
    added = 0
    for source in imported:
        entry = account(source)
        key = identity(entry)
        if key in seen:
            continue
        entry["id"] = str(uuid.uuid4())
        result.append(entry)
        seen.add(key)
        added += 1
    if len(result) > MAX_ACCOUNTS:
        raise RequestError("Too many accounts. Nothing was imported.")
    return result, added


def _seal(key, plaintext):
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext, None)
    return ciphertext[:-16], {"nonce": nonce.hex(), "tag": ciphertext[-16:].hex()}


def _open(key, ciphertext, params):
    nonce, tag = bytes.fromhex(params["nonce"]), bytes.fromhex(params["tag"])
    if len(nonce) != 12 or len(tag) != 16:
        raise ValueError("Invalid AES-GCM parameters")
    return AESGCM(key).decrypt(nonce, ciphertext + tag, None)


def export_aegis(entries, password):
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise RequestError("Use a backup passphrase of 12 to 1024 characters.")
    db = {"version": 3, "entries": [], "groups": []}
    for source in entries:
        entry = account(source)
        if entry["type"] == "hotp" and entry["counter"] > 2**63 - 1:
            raise RequestError("This HOTP counter is too large for the Aegis backup format.")
        info = {"secret": entry["secret"], "algo": entry["algorithm"], "digits": entry["digits"]}
        key = "period" if entry["type"] == "totp" else "counter"
        info[key] = entry[key]
        db["entries"].append(
            {
                "type": entry["type"],
                "uuid": entry["id"],
                "name": entry["name"],
                "issuer": entry["issuer"],
                "note": "",
                "favorite": False,
                "icon": None,
                "icon_mime": None,
                "icon_hash": None,
                "info": info,
                "groups": [],
            }
        )
    master, salt = os.urandom(32), os.urandom(32)
    wrapping = Scrypt(salt=salt, length=32, n=32768, r=8, p=1).derive(password.encode())
    wrapped, key_params = _seal(wrapping, master)
    ciphertext, params = _seal(master, json.dumps(db, ensure_ascii=True).encode())
    return json.dumps(
        {
            "version": 1,
            "header": {
                "slots": [
                    {
                        "type": 1,
                        "uuid": str(uuid.uuid4()),
                        "key": wrapped.hex(),
                        "key_params": key_params,
                        "n": 32768,
                        "r": 8,
                        "p": 1,
                        "salt": salt.hex(),
                        "repaired": True,
                        "is_backup": False,
                    }
                ],
                "params": params,
            },
            "db": base64.b64encode(ciphertext).decode(),
        },
        indent=2,
    ).encode()


def import_aegis(raw, password=""):
    if len(raw) > MAX_BACKUP:
        raise RequestError("Backup is too large.")
    if not isinstance(password, str) or len(password) > 1024:
        raise RequestError("Invalid backup password.")
    try:
        vault = parse_json(raw)
        if vault["version"] != 1:
            raise RequestError("Unsupported Aegis backup version.")
        db = vault["db"]
        if isinstance(db, str):
            slots = vault["header"]["slots"]
            if not isinstance(slots, list) or not 1 <= len(slots) <= 8:
                raise ValueError("Invalid slots")
            plaintext = None
            budget = 0
            for slot in slots:
                if slot["type"] != 1:
                    continue
                n = integer(slot["n"], 2, 262144)
                r, p = integer(slot["r"], 1, 8), integer(slot["p"], 1, 4)
                budget += n * r * p
                if n & (n - 1) or budget > 2097152:
                    raise RequestError("Backup's password derivation is too expensive.")
                salt = bytes.fromhex(slot["salt"])
                if not 16 <= len(salt) <= 64:
                    raise ValueError("Invalid salt")
                wrapping = Scrypt(salt=salt, length=32, n=n, r=r, p=p).derive(password.encode())
                try:
                    master = _open(wrapping, bytes.fromhex(slot["key"]), slot["key_params"])
                    if len(master) != 32:
                        raise ValueError("Invalid master key")
                    plaintext = _open(
                        master, base64.b64decode(db, validate=True), vault["header"]["params"]
                    )
                    break
                except InvalidTag:
                    continue
            if plaintext is None:
                raise RequestError("Wrong password or damaged backup. Nothing was imported.")
            db = parse_json(plaintext)
        else:
            raise RequestError("Use an encrypted Aegis backup. Plaintext backups are not accepted.")
        if not isinstance(db, dict) or db.get("version") not in (1, 2, 3):
            raise RequestError("Unsupported Aegis account format.")
        entries = db["entries"]
        if not isinstance(entries, list) or len(entries) > MAX_ACCOUNTS:
            raise RequestError("Invalid account list or too many accounts.")
        return [
            account(
                {
                    "id": entry["uuid"],
                    "type": entry["type"],
                    "name": entry["name"],
                    "issuer": entry.get("issuer", ""),
                    "secret": entry["info"]["secret"],
                    "algorithm": entry["info"].get("algo", "SHA1"),
                    "digits": entry["info"].get("digits", 6),
                    "period": entry["info"].get("period", 30),
                    "counter": entry["info"].get("counter", 0),
                }
            )
            for entry in entries
        ]
    except (KeyError, TypeError, ValueError, UnicodeError, AttributeError) as exc:
        raise RequestError("Invalid or damaged Aegis backup. Nothing was imported.") from exc
