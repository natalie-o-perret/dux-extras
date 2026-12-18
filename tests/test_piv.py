import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_certs import pem, synthetic_cert

from backend import certs, piv
from backend.bridge import RequestError


@unittest.skipUnless(hasattr(piv, "PivSession"), "YubiKey Python support is not installed")
class PivTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.cert, _ = synthetic_cert("Synthetic hardware client")
        self.device = Mock(fingerprint="Yubico YubiKey OTP+FIDO+CCID 00 00")
        self.certificates = {piv.SLOT.AUTHENTICATION: self.cert}
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.enterContext(patch.object(certs, "SYSTEM_BUNDLES", ()))
        self.devices = self.enterContext(
            patch.object(piv, "list_devices", return_value=[self.device])
        )
        self.connection = self.enterContext(
            patch.object(piv, "ScardSmartCardConnection", autospec=True)
        )
        self.session = self.enterContext(
            patch.object(piv, "PivSession", autospec=True)
        ).return_value
        self.session.get_certificate.side_effect = self.get_certificate
        self.session.get_slot_metadata.return_value.public_key = self.cert.public_key()

    def get_certificate(self, slot):
        if slot not in self.certificates:
            raise piv.ApduError(b"", piv.SW.FILE_NOT_FOUND)
        return self.certificates[slot]

    def test_lists_hardware_and_confirms_matching_key_without_using_it(self):
        listing = certs.list_all()
        entry = listing["certificates"][0]
        self.assertEqual(entry["slot"], "9a")
        self.assertTrue(entry["has_key"])
        self.assertFalse(entry["can_export_key"])
        self.assertEqual(entry["key_status"], "On YubiKey (not exportable)")
        self.assertNotIn("PRIVATE", json.dumps(listing))
        self.assertNotIn("reader", listing["sources"][0])
        self.connection.assert_called_once_with(self.device.reader.createConnection.return_value)
        self.connection.return_value.__exit__.assert_called_once()
        self.device.open_connection.assert_not_called()
        self.assertEqual(
            {call[0] for call in self.session.method_calls},
            {"get_certificate", "get_slot_metadata"},
        )
        self.session.get_certificate.assert_any_call(piv.SLOT.RETIRED20)
        self.assertNotIn(
            unittest.mock.call(piv.SLOT.ATTESTATION), self.session.get_certificate.call_args_list
        )

    def test_exports_public_pem_but_rejects_private_key_export(self):
        entry = certs.list_all()["certificates"][0]
        target = self.home / "hardware.pem"
        request = entry | {"format": "pem", "path": str(target)}
        certs.export(request)
        self.assertEqual(target.read_bytes(), pem(self.cert))
        self.connection.reset_mock()
        with self.assertRaisesRegex(RequestError, "cannot be exported"):
            certs.export(request | {"format": "p12", "path": str(self.home / "hardware.p12")})
        self.connection.assert_not_called()
        self.assertFalse((self.home / "hardware.p12").exists())

    def test_real_sdk_only_sends_read_commands_to_a_synthetic_card(self):
        from cryptography.hazmat.primitives.serialization import Encoding
        from ykman.pcsc import ScardSmartCardConnection
        from yubikit.core import Tlv
        from yubikit.piv import PivSession

        card = self.device.reader.createConnection.return_value
        card.getATR.return_value = [0x3B, 0xF0]
        certificate = Tlv(0x53, Tlv(0x70, self.cert.public_bytes(Encoding.DER)))

        def transmit(command):
            instruction = command[1]
            if instruction == 0xA4:  # SELECT application
                return [], 0x90, 0
            if instruction == 0xFD:  # GET VERSION, before slot metadata was supported
                return [5, 2, 0], 0x90, 0
            self.assertEqual(instruction, 0xCB, "Only GET DATA is allowed after initialisation")
            if bytes.fromhex("5c035fc105") in bytes(command):
                return list(certificate), 0x90, 0
            return [], 0x6A, 0x82

        card.transmit.side_effect = transmit
        with (
            patch.object(piv, "PivSession", PivSession),
            patch.object(piv, "ScardSmartCardConnection", ScardSmartCardConnection),
        ):
            listing = certs.list_all()
        self.assertNotIn("error", listing["sources"][0])
        entry = listing["certificates"][0]
        self.assertEqual(
            entry["sha256"], certs.describe({"id": "synthetic"}, self.cert, {})["sha256"]
        )
        self.assertEqual(entry["key_status"], "Unknown (device metadata unavailable)")
        card.disconnect.assert_called_once()

    def test_old_devices_missing_keys_and_mismatched_keys_are_not_claimed_available(self):
        other_cert, _ = synthetic_cert("Different key")
        for metadata, error, expected in (
            (None, piv.NotSupportedError(), "Unknown"),
            (None, piv.ApduError(b"", piv.SW.REFERENCE_DATA_NOT_FOUND), "No private key"),
            (Mock(public_key=other_cert.public_key()), None, "does not match"),
        ):
            with self.subTest(expected=expected):
                self.session.get_slot_metadata.side_effect = error
                self.session.get_slot_metadata.return_value = metadata
                entry = certs.list_all()["certificates"][0]
                self.assertFalse(entry["has_key"])
                self.assertFalse(entry["can_export_key"])
                self.assertIn(expected, entry["key_status"])

    def test_identical_certificates_in_two_slots_remain_distinct(self):
        self.certificates[piv.SLOT.SIGNATURE] = self.cert
        entries = certs.list_all()["certificates"]
        self.assertEqual(len(entries), 2)
        self.assertEqual({entry["slot"] for entry in entries}, {"9a", "9c"})
        self.assertNotEqual(entries[0]["id"], entries[1]["id"])
        certs.export(entries[1] | {"format": "pem", "path": str(self.home / "slot.pem")})
        with self.assertRaisesRegex(RequestError, "certificate is gone"):
            certs.export(entries[0] | {"slot": "82", "format": "pem"})

    def test_device_probe_never_opens_connections_and_detects_removal(self):
        present = certs.dispatch({"action": "devices"})
        self.assertEqual(present["devices"], ["piv:" + self.device.fingerprint])
        self.connection.assert_not_called()
        self.devices.return_value = []
        self.assertEqual(certs.dispatch({"action": "devices"}), {"devices": []})
        with self.assertRaisesRegex(RequestError, "store is gone"):
            certs.export({"source": present["devices"][0], "format": "pem"})

    def test_discovery_errors_are_distinct_from_no_device_and_do_not_leak_exceptions(self):
        self.devices.side_effect = RuntimeError("sensitive driver details")
        listing = certs.list_all()
        self.assertIn("PC/SC", listing["sources"][0]["error"])
        self.assertNotIn("sensitive", json.dumps(listing))
        self.assertEqual(listing["devices"], ["piv:unavailable"])
        with patch.object(piv, "list_devices", None):
            listing = certs.list_all()
        self.assertIn("Install yubikey-manager", listing["sources"][0]["error"])
        self.assertEqual(listing["devices"], ["piv:missing-dependency"])

    def test_busy_or_unreadable_device_does_not_hide_local_certificates(self):
        pki = self.home / ".pki"
        pki.mkdir()
        (pki / "client.pem").write_bytes(pem(self.cert))
        for failure in (RuntimeError("private driver error"), piv.ApduError(b"", 0x6982)):
            with self.subTest(failure=type(failure).__name__):
                self.session.get_certificate.side_effect = failure
                listing = certs.list_all()
                self.assertEqual(len(listing["certificates"]), 1)
                self.assertEqual(
                    listing["sources"][-1]["error"],
                    "Could not read YubiKey PIV. It may be busy, removed or disabled.",
                )
                self.assertNotIn("private driver error", json.dumps(listing))
                self.connection.return_value.__exit__.assert_called()


if __name__ == "__main__":
    unittest.main()
