import base64
import copy
import json
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from backend import auth
from backend.bridge import RequestError
from backend.google_migration import MigrationPayload

SECRET = base64.b32encode(b"12345678901234567890").decode().rstrip("=")
URI = "otpauth://totp/Test:fixture?secret=" + SECRET + "&issuer=Test"
PASSWORD = "synthetic backup password"  # noqa: S105 - synthetic fixture


def google_uri(index=0, size=1, batch_id=7, name="fixture", **values):
    payload = MigrationPayload(version=1, batch_size=size, batch_index=index, batch_id=batch_id)
    payload.otp_parameters.add(
        secret=b"12345678901234567890",
        name=name,
        issuer="Test",
        algorithm=1,
        digits=1,
        type=2,
        **values,
    )
    return "otpauth-migration://offline?data=" + urllib.parse.quote(
        base64.b64encode(payload.SerializeToString()).decode(), safe=""
    )


class AuthTests(unittest.TestCase):
    def test_rfc4226_hotp(self):
        entry = auth.account({"name": "RFC", "secret": SECRET, "type": "hotp"})
        for counter, expected in enumerate(
            (
                "755224",
                "287082",
                "359152",
                "969429",
                "338314",
                "254676",
                "287922",
                "162583",
                "399871",
                "520489",
            )
        ):
            with self.subTest(counter=counter):
                entry["counter"] = counter
                self.assertEqual(auth.otp(entry, 0), expected)

    def test_rfc6238_all_algorithms(self):
        vectors = (
            (59, "94287082", "46119246", "90693936"),
            (1111111109, "07081804", "68084774", "25091201"),
            (1111111111, "14050471", "67062674", "99943326"),
            (1234567890, "89005924", "91819424", "93441116"),
            (2000000000, "69279037", "90698825", "38618901"),
            (20000000000, "65353130", "77737706", "47863826"),
        )
        for algorithm, length, column in (("SHA1", 20, 1), ("SHA256", 32, 2), ("SHA512", 64, 3)):
            secret = base64.b32encode((b"1234567890" * 7)[:length]).decode()
            entry = auth.account(
                {"name": "RFC", "secret": secret, "algorithm": algorithm, "digits": 8}
            )
            for vector in vectors:
                with self.subTest(algorithm=algorithm, timestamp=vector[0]):
                    self.assertEqual(auth.otp(entry, vector[0]), vector[column])

    def test_uri_and_cycle_boundaries(self):
        entry = auth.uri_account(URI)
        self.assertEqual((entry["issuer"], entry["name"]), ("Test", "fixture"))
        before, after = auth.snapshot([entry], 59.9)[0], auth.snapshot([entry], 60)[0]
        self.assertEqual((before["expires"], after["expires"]), (60000, 90000))
        self.assertNotEqual(before["code"], after["code"])
        self.assertNotIn("secret", before)
        self.assertNotIn(SECRET, json.dumps(before))

    def test_invalid_uri_is_rejected(self):
        for uri in (
            "",
            "https://example.com",
            URI + "&secret=" + SECRET,
            URI + "&digits=7",
            URI + "&period=0",
            URI + "&period=1.5",
            URI + "&algorithm=MD5",
            URI + "&t0=10",
            URI + "&broken",
            URI.replace("issuer=Test", "issuer=Other"),
            URI.replace(SECRET, "!").replace("Test:", "%FF:"),
            "otpauth://hotp/Test?secret=" + SECRET,
        ):
            with self.subTest(uri=uri), self.assertRaises(RequestError):
                auth.uri_account(uri)

    def test_account_validation(self):
        for values in (
            {"digits": True},
            {"period": -1},
            {"counter": 2**64},
            {"secret": "MZ"},
            {"secret": ""},
            {"type": "steam"},
            {"id": "invalid"},
            {"issuer": "bad\0label"},
        ):
            with self.subTest(values=values), self.assertRaises(RequestError):
                auth.account({"name": "test", "secret": SECRET} | values)

    def test_google_wire_fields_match_official_schema(self):
        # Handwritten wire bytes avoid testing the descriptor against its own encoder.
        otp = b"\x0a\x03123\x12\x04name\x1a\x04Test\x20\x03\x28\x02\x30\x01\x38\x7b"
        raw = b"\x0a" + bytes([len(otp)]) + otp + b"\x10\x01\x18\x02\x20\x01\x28\x07"
        uri = "otpauth-migration://offline?data=" + base64.b64encode(raw).decode()
        key, index, _, entries = auth.google_payload(uri)
        self.assertEqual((key, index), ((1, 7, 2), 1))
        self.assertEqual(
            (
                entries[0]["algorithm"],
                entries[0]["digits"],
                entries[0]["type"],
                entries[0]["counter"],
            ),
            ("SHA512", 8, "hotp", 123),
        )

    def test_split_google_batch_out_of_order_and_duplicate(self):
        batch = auth.ImportBatch()
        batch.add(google_uri(1, 2, name="second"))
        self.assertEqual(batch.progress(), {"parts": 1, "total": 2})
        with self.assertRaisesRegex(RequestError, "incomplete"):
            batch.entries()
        batch.add(google_uri(1, 2, name="second"))
        batch.add(google_uri(0, 2, name="first"))
        self.assertEqual([e["name"] for e in batch.entries()], ["first", "second"])

    def test_google_batch_conflicts_and_mixed_exports_fail(self):
        for second in (google_uri(name="different"), google_uri(batch_id=8), google_uri(size=2)):
            batch = auth.ImportBatch()
            batch.add(google_uri())
            with self.subTest(second=second), self.assertRaises(RequestError):
                batch.add(second)

    def test_malformed_google_exports_fail(self):
        for uri in (
            "otpauth-migration://offline?data=!!!!",
            "otpauth-migration://offline?data=Cv8=",
            google_uri(index=2, size=2),
        ):
            with self.subTest(uri=uri), self.assertRaises(RequestError):
                auth.google_payload(uri)
        payload = MigrationPayload(version=1, batch_size=1)
        payload.otp_parameters.add(secret=b"test", name="test", algorithm=4, type=2, digits=1)
        with self.assertRaisesRegex(RequestError, "Unsupported"):
            auth.google_payload(
                "otpauth-migration://offline?data="
                + base64.b64encode(payload.SerializeToString()).decode()
            )

    def test_duplicate_import_does_not_roll_back_hotp(self):
        existing = auth.account(
            {"name": "test", "secret": SECRET, "type": "hotp", "counter": 2**53 + 7}
        )
        old = existing | {"counter": 0}
        merged, added = auth.merge_accounts([existing], [old, old])
        self.assertEqual((merged, added), ([existing], 0))
        self.assertEqual(auth.snapshot(merged)[0]["counter"], str(2**53 + 7))

    def test_aegis_round_trip_and_randomisation(self):
        entries = [
            auth.uri_account(URI),
            auth.account({"name": "hotp", "secret": SECRET, "type": "hotp", "counter": 2**53 + 3}),
        ]
        raw = auth.export_aegis(entries, PASSWORD)
        self.assertNotIn(SECRET.encode(), raw)
        self.assertNotIn(PASSWORD.encode(), raw)
        self.assertEqual(auth.import_aegis(raw, PASSWORD), entries)
        self.assertNotEqual(auth.export_aegis(entries, PASSWORD), raw)

    def test_aegis_export_decodes_with_spec_primitives(self):
        entry = auth.uri_account(URI)
        vault = json.loads(auth.export_aegis([entry], PASSWORD))
        slot = vault["header"]["slots"][0]
        self.assertIs(slot["repaired"], True)
        key = Scrypt(
            salt=bytes.fromhex(slot["salt"]), length=32, n=slot["n"], r=slot["r"], p=slot["p"]
        ).derive(PASSWORD.encode())
        master = AESGCM(key).decrypt(
            bytes.fromhex(slot["key_params"]["nonce"]),
            bytes.fromhex(slot["key"] + slot["key_params"]["tag"]),
            None,
        )
        params = vault["header"]["params"]
        db = json.loads(
            AESGCM(master).decrypt(
                bytes.fromhex(params["nonce"]),
                base64.b64decode(vault["db"]) + bytes.fromhex(params["tag"]),
                None,
            )
        )
        self.assertEqual(db["version"], 3)
        self.assertEqual(
            db["entries"][0]["info"], {"secret": SECRET, "algo": "SHA1", "digits": 6, "period": 30}
        )
        self.assertEqual(db["entries"][0]["uuid"], entry["id"])

    def test_official_aegis_encrypted_fixture(self):
        raw = (Path(__file__).parent / "fixtures/aegis_encrypted.json").read_bytes()
        # The upstream fixture also has Steam and seven-digit accounts. Check its
        # encryption independently of our deliberately narrower account validation.
        with patch.object(auth, "account", side_effect=lambda entry: entry):
            entries = auth.import_aegis(raw, "test")
        self.assertEqual(len(entries), 7)
        self.assertEqual(entries[0]["secret"], "4SJHB4GSD43FZBAI7C2HLRJGPQ")
        self.assertEqual(entries[5]["counter"], 10300)
        with self.assertRaisesRegex(RequestError, "six- and eight-digit"):
            auth.import_aegis(raw, "test")

    def test_aegis_password_encoding_is_utf8(self):
        entries = [auth.uri_account(URI)]
        password = "caf\u00e9 fixture \U0001f511"  # noqa: S105 - synthetic fixture
        self.assertEqual(auth.import_aegis(auth.export_aegis(entries, password), password), entries)

    def test_wrong_password_tampering_and_kdf_budget_fail(self):
        vault = json.loads(auth.export_aegis([auth.uri_account(URI)], PASSWORD))
        with self.assertRaisesRegex(RequestError, "Wrong password"):
            auth.import_aegis(json.dumps(vault), "wrong")
        for field in ("tag", "nonce"):
            damaged = copy.deepcopy(vault)
            original = damaged["header"]["params"][field]
            damaged["header"]["params"][field] = (
                "00" if original[:2] != "00" else "01"
            ) + original[2:]
            with self.subTest(field=field), self.assertRaises(RequestError):
                auth.import_aegis(json.dumps(damaged), PASSWORD)
        vault["header"]["slots"][0]["n"] = 2**30
        with self.assertRaises(RequestError), patch.object(auth, "Scrypt") as derive:
            auth.import_aegis(json.dumps(vault), PASSWORD)
        derive.assert_not_called()

    def test_invalid_backups_and_weak_export_passwords_fail(self):
        for raw in (b"{}", b"[]", b'{"version":1,"db":{}}', b"not JSON"):
            with self.subTest(raw=raw), self.assertRaises(RequestError):
                auth.import_aegis(raw)
        for password in (None, "short", "x" * 1025):
            with self.subTest(password=password), self.assertRaises(RequestError):
                auth.export_aegis([], password)


if __name__ == "__main__":
    unittest.main()
