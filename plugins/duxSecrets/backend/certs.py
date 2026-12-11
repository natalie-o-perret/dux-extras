"""List certificates from the usual local stores and export them privately.

One request over stdin, one reply on stdout. Stores are only read, never changed.
"""

import hashlib
import json
import os
import signal
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12

from . import piv
from .auth_bridge import export_file, read_file
from .bridge import MAX_REQUEST, RequestError, parse_json

MAX_FILE = 4 * 1024 * 1024
CKO_CERTIFICATE = (1).to_bytes(4, "big")
CKO_PRIVATE_KEY = (3).to_bytes(4, "big")
SYSTEM_BUNDLES = (
    "/etc/ssl/certs/ca-certificates.crt",
    "/etc/ssl/certs/ca-bundle.crt",
    "/etc/pki/tls/certs/ca-bundle.crt",
)
NSS_PROFILES = (
    (".pki/nssdb", "Chromium / Helium"),
    (".config/zen/*", "Zen"),
    (".zen/*", "Zen"),
    (".config/mozilla/firefox/*", "Firefox"),
    (".mozilla/firefox/*", "Firefox"),
    (".librewolf/*", "LibreWolf"),
)
FILE_FOLDERS = (".pki", ".ssl", ".certs", ".dotnet/corefx/cryptography/x509stores/*")
FILE_SUFFIXES = {".pem", ".crt", ".cer", ".der", ".key", ".p12", ".pfx"}


def spki(public_key):
    return public_key.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )


def sources():
    home = Path.home()
    found = []
    bundle = next((path for path in SYSTEM_BUNDLES if Path(path).is_file()), None)
    if bundle:
        found.append({"id": "system", "label": "System trust", "kind": "system", "path": bundle})
    for pattern, name in NSS_PROFILES:
        for folder in sorted(home.glob(pattern)):
            if (folder / "cert9.db").is_file():
                profile = folder.name.partition(".")[2] or folder.name
                label = name if pattern == ".pki/nssdb" else f"{name} - {profile}"
                found.append(
                    {"id": "nss:" + str(folder), "label": label, "kind": "nss", "path": str(folder)}
                )
    for pattern in FILE_FOLDERS:
        for folder in sorted(home.glob(pattern)):
            if folder.is_dir() and not folder.is_symlink():
                label = "~/" + str(folder.relative_to(home))
                found.append(
                    {
                        "id": "files:" + str(folder),
                        "label": label,
                        "kind": "files",
                        "path": str(folder),
                    }
                )
    return found + piv.sources()


def system_items(source):
    # The bundle is a system symlink chain, so resolve it before the no-follow read.
    raw = read_file(str(Path(source["path"]).resolve()), MAX_FILE)
    return [(cert, {}) for cert in x509.load_pem_x509_certificates(raw)]


def file_items(source):
    certs, keys = [], []
    for path in sorted(Path(source["path"]).iterdir()):
        suffix = path.suffix.lower()
        # Home Manager links these files from the store, so follow links to regular files.
        target = path.resolve()
        if suffix not in FILE_SUFFIXES or not target.is_file():
            continue
        raw = read_file(str(target), MAX_FILE)
        if suffix in (".p12", ".pfx"):
            for password in (None, b""):
                try:
                    key, cert, extra = pkcs12.load_key_and_certificates(raw, password)
                except ValueError:
                    continue
                keys += [key] if key else []
                certs += [value for value in (cert, *extra) if value]
                break
            continue
        if b"-----BEGIN" not in raw:
            try:
                certs.append(x509.load_der_x509_certificate(raw))
            except ValueError:
                pass
            continue
        if b"CERTIFICATE-----" in raw:
            try:
                certs += x509.load_pem_x509_certificates(raw)
            except ValueError:
                pass
        if b"PRIVATE KEY-----" in raw:
            try:
                keys.append(serialization.load_pem_private_key(raw, None))
            except (ValueError, TypeError):
                # Encrypted or unsupported keys stay listed as certificates without a key.
                pass
    by_spki = {spki(key.public_key()): key for key in keys}
    return [(cert, {"key": by_spki.get(spki(cert.public_key()))}) for cert in certs]


def rows(database, query, parameters):
    uri = Path(database).as_uri() + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as connection:
        return connection.execute(query, parameters).fetchall()


def nss_items(source):
    folder = Path(source["path"])
    certs = rows(
        folder / "cert9.db",
        "select a3, a11, a102 from nssPublic where a0 = ?",
        (CKO_CERTIFICATE,),
    )
    key_ids = set()
    if (folder / "key4.db").is_file():
        key_ids = {
            bytes(row[0])
            for row in rows(
                folder / "key4.db", "select a102 from nssPrivate where a0 = ?", (CKO_PRIVATE_KEY,)
            )
        }
    result = []
    for nickname, value, key_id in certs:
        try:
            cert = x509.load_der_x509_certificate(bytes(value))
        except ValueError:
            continue
        nickname = bytes(nickname).decode("utf-8", "replace")
        result.append((cert, {"nickname": nickname, "nss_key": bytes(key_id) in key_ids}))
    return result


def items(source):
    return {"system": system_items, "files": file_items, "nss": nss_items, "piv": piv.items}[
        source["kind"]
    ](source)


def common_name(name):
    try:
        values = name.get_attributes_for_oid(x509.NameOID.COMMON_NAME)
    except ValueError:
        values = []
    return str(values[0].value) if values else name.rfc4514_string()


def describe(source, cert, extra):
    digest = hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
    exportable = bool(extra.get("key") or extra.get("nss_key"))
    slot = extra.get("slot", "")
    return {
        "id": source["id"] + "#" + (slot + "#" if slot else "") + digest,
        "source": source["id"],
        "sha256": digest,
        "label": extra.get("nickname") or common_name(cert.subject),
        "subject": cert.subject.rfc4514_string(),
        "issuer": cert.issuer.rfc4514_string(),
        "not_before": cert.not_valid_before_utc.isoformat(),
        "not_after": cert.not_valid_after_utc.isoformat(),
        "has_key": extra.get("has_key", exportable),
        "can_export_key": exportable,
        "key_status": extra.get("key_status", "Available" if exportable else "Not available"),
        "slot": slot,
    }


def list_all():
    found, certificates = [], []
    discovered = sources()
    for source in discovered:
        public = {key: source[key] for key in ("id", "label", "kind")}
        try:
            seen = set()
            for cert, extra in items(source):
                entry = describe(source, cert, extra)
                if entry["id"] not in seen:
                    seen.add(entry["id"])
                    certificates.append(entry)
        except (OSError, ValueError, RequestError, sqlite3.Error) as exc:
            # Never echo file contents or paths from errors. The source still shows as unreadable.
            public["error"] = (
                str(exc)
                if source["kind"] == "piv" and isinstance(exc, RequestError)
                else "Could not read " + source["label"] + "."
            )
        found.append(public)
    return {
        "sources": found,
        "certificates": certificates,
        "devices": [source["id"] for source in discovered if source["kind"] == "piv"],
    }


def nss_pkcs12(folder, nickname, password):
    with tempfile.TemporaryDirectory(prefix="dux-certs-") as temporary:
        output = Path(temporary) / "export.p12"
        reader, writer = os.pipe()
        try:
            os.write(writer, password.encode())
            os.close(writer)
            writer = None
            # The passphrase goes through an inherited pipe, never argv or a file.
            command = ["pk12util", "-o", str(output), "-n", nickname, "-d", "sql:" + str(folder)]
            command += ["-w", f"/dev/fd/{reader}", "-K", ""]
            result = subprocess.run(  # noqa: S603 - fixed NSS tool on the wrapper PATH
                command,
                pass_fds=(reader,),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=60,
            )
        finally:
            os.close(reader)
            if writer is not None:
                os.close(writer)
        if result.returncode or not output.is_file():
            raise RequestError(
                "The browser could not export this key. Close it or remove its primary password."
            )
        return output.read_bytes()


def export(request):
    source = next((s for s in sources() if s["id"] == request.get("source")), None)
    if source is None:
        raise RequestError("This store is gone. Refresh the list.")
    if source["kind"] == "piv" and request.get("format") == "p12":
        raise RequestError(
            "YubiKey private keys cannot be exported. Export the certificate as PEM."
        )
    found = next(
        (
            (cert, extra)
            for cert, extra in items(source)
            if hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
            == request.get("sha256")
            and extra.get("slot", "") == request.get("slot", "")
        ),
        None,
    )
    if found is None:
        raise RequestError("This certificate is gone. Refresh the list.")
    cert, extra = found
    if request.get("format") == "pem":
        export_file(request.get("path"), cert.public_bytes(serialization.Encoding.PEM))
        return {"message": "Certificate exported."}
    if request.get("format") != "p12":
        raise RequestError("Unsupported export format.")
    password = request.get("password")
    if not isinstance(password, str) or not 12 <= len(password) <= 1024:
        raise RequestError("Use a passphrase of at least 12 characters.")
    if extra.get("key"):
        raw = pkcs12.serialize_key_and_certificates(
            common_name(cert.subject).encode(),
            extra["key"],
            cert,
            None,
            serialization.BestAvailableEncryption(password.encode()),
        )
    elif extra.get("nss_key"):
        raw = nss_pkcs12(source["path"], extra["nickname"], password)
    else:
        raise RequestError("No private key is available for this certificate.")
    export_file(request.get("path"), raw)
    return {"message": "Certificate and private key exported."}


def dispatch(request):
    action = request.get("action") if isinstance(request, dict) else None
    if action == "list":
        return list_all()
    if action == "devices":
        return {"devices": [source["id"] for source in piv.sources()]}
    if action == "export":
        return export(request)
    raise RequestError("Unsupported certificate action.")


def main():
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        raw = sys.stdin.buffer.readline(MAX_REQUEST + 1)
        if len(raw) > MAX_REQUEST:
            raise RequestError("Request is too large.")
        result = {"ok": True, "result": dispatch(parse_json(raw))}
    except RequestError as exc:
        result = {"ok": False, "error": str(exc)}
    except Exception:
        # Store errors can contain paths or key details. Never echo exceptions or requests.
        result = {"ok": False, "error": "Certificate operation failed. Refresh and retry."}
    print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
