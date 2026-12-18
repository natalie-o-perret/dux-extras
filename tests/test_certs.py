import datetime
import json
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import pkcs12

from backend import certs
from backend.bridge import RequestError

PASSPHRASE = "synthetic passphrase"  # noqa: S105 - test fixture


def synthetic_cert(name):
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, name)])
    now = datetime.datetime.now(datetime.UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    return cert, key


def pem(value):
    if isinstance(value, x509.Certificate):
        return value.public_bytes(serialization.Encoding.PEM)
    return value.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )


class CertificateTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        environment = patch.dict(os.environ, HOME=str(self.home))
        environment.start()
        self.addCleanup(environment.stop)
        devices = patch.object(certs.piv, "list_devices", return_value=[])
        devices.start()
        self.addCleanup(devices.stop)
        self.cert, self.key = synthetic_cert("Synthetic client")
        root, _ = synthetic_cert("Synthetic root")
        bundle = self.home / "bundle.crt"
        bundle.write_bytes(pem(root))
        bundles = patch.object(certs, "SYSTEM_BUNDLES", (str(bundle),))
        bundles.start()
        self.addCleanup(bundles.stop)
        pki = self.home / ".pki"
        pki.mkdir()
        (self.home / "store-cert.pem").write_bytes(pem(self.cert))
        (pki / "client-cert.pem").symlink_to(self.home / "store-cert.pem")
        (pki / "client-key.pem").write_bytes(pem(self.key))

    def entry(self, label):
        listing = certs.list_all()
        self.assertNotIn("PRIVATE", json.dumps(listing))
        return next(c for c in listing["certificates"] if c["label"] == label)

    def test_lists_linked_files_with_their_key_and_system_roots_without(self):
        self.assertTrue(self.entry("Synthetic client")["has_key"])
        self.assertTrue(self.entry("Synthetic client")["can_export_key"])
        self.assertFalse(self.entry("Synthetic root")["has_key"])
        self.assertFalse(self.entry("Synthetic root")["can_export_key"])

    def test_exports_pem_and_passphrase_protected_p12_without_overwriting(self):
        entry = self.entry("Synthetic client")
        request = {"source": entry["source"], "sha256": entry["sha256"]}
        target = self.home / "out.pem"
        certs.export(request | {"format": "pem", "path": str(target)})
        self.assertEqual(target.read_bytes(), pem(self.cert))
        with self.assertRaises(RequestError):
            certs.export(request | {"format": "pem", "path": str(target)})
        bundle = self.home / "out.p12"
        with self.assertRaises(RequestError):
            certs.export(request | {"format": "p12", "path": str(bundle), "password": "short"})
        certs.export(request | {"format": "p12", "path": str(bundle), "password": PASSPHRASE})
        key, cert, _ = pkcs12.load_key_and_certificates(bundle.read_bytes(), PASSPHRASE.encode())
        self.assertEqual(cert, self.cert)
        self.assertEqual(pem(key), pem(self.key))
        self.assertEqual(bundle.stat().st_mode & 0o777, 0o600)

    def test_rejects_stores_outside_the_discovered_list(self):
        entry = self.entry("Synthetic client")
        with self.assertRaises(RequestError):
            certs.export({"source": "files:/etc", "sha256": entry["sha256"], "format": "pem"})

    def test_nss_key_export_keeps_the_passphrase_off_argv(self):
        profile = self.home / ".pki" / "nssdb"
        profile.mkdir()
        der = self.cert.public_bytes(serialization.Encoding.DER)
        with sqlite3.connect(profile / "cert9.db") as db:
            db.execute("create table nssPublic (a0, a3, a11, a102)")
            db.execute(
                "insert into nssPublic values (?, ?, ?, ?)",
                (certs.CKO_CERTIFICATE, b"Browser client", der, b"key-id"),
            )
        with sqlite3.connect(profile / "key4.db") as db:
            db.execute("create table nssPrivate (a0, a102)")
            db.execute("insert into nssPrivate values (?, ?)", (certs.CKO_PRIVATE_KEY, b"key-id"))
        entry = self.entry("Browser client")
        self.assertTrue(entry["has_key"])

        def pk12util(command, **options):
            self.assertNotIn(PASSPHRASE, " ".join(command))
            with open(command[command.index("-w") + 1], "rb") as password:
                self.assertEqual(password.read(), PASSPHRASE.encode())
            Path(command[command.index("-o") + 1]).write_bytes(b"synthetic p12")
            return Mock(returncode=0)

        target = self.home / "browser.p12"
        with patch.object(certs.subprocess, "run", side_effect=pk12util) as run:
            certs.export(
                {
                    "source": entry["source"],
                    "sha256": entry["sha256"],
                    "format": "p12",
                    "path": str(target),
                    "password": PASSPHRASE,
                }
            )
        self.assertEqual(
            run.call_args.args[0][run.call_args.args[0].index("-n") + 1], "Browser client"
        )
        self.assertEqual(target.read_bytes(), b"synthetic p12")


if __name__ == "__main__":
    unittest.main()
