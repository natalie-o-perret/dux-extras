import contextlib
import io
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from test_auth import SECRET, URI

from backend import auth, auth_bridge
from backend.bridge import RequestError


class AuthBridgeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.runtime = Path(self.temporary.name)
        self.environment = patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.runtime))
        self.environment.start()
        self.addCleanup(self.environment.stop)
        self.entries = [auth.uri_account(URI)]
        self.item = Mock()
        self.item.is_locked.return_value = False
        self.item.get_secret.return_value = json.dumps(
            {"version": 1, "accounts": self.entries}
        ).encode()
        self.search = patch.object(auth_bridge, "search_items", return_value=[self.item])
        self.search.start()
        self.addCleanup(self.search.stop)

    def request(self, action, **values):
        return auth_bridge.answer({"action": action, **values}, Mock())

    def test_list_never_returns_seeds(self):
        result = self.request("list")
        self.assertTrue(result["ok"])
        self.assertNotIn(SECRET, json.dumps(result))
        self.item.unlock.assert_not_called()
        self.item.set_secret.assert_not_called()

    def test_locked_vault_never_returns_codes_or_unlocks(self):
        self.item.is_locked.return_value = True
        result = self.request("list")
        self.assertTrue(result["locked"])
        self.item.get_secret.assert_not_called()
        self.item.unlock.assert_not_called()

    def test_duplicate_import_performs_no_write(self):
        self.assertIn("Imported 0", self.request("import_uri", uri=URI)["result"]["message"])
        self.item.set_secret.assert_not_called()

    def test_atomic_import_keeps_previous_accounts(self):
        result = self.request("import_uri", uri=URI.replace("fixture?", "other?"))
        self.assertTrue(result["ok"])
        raw = self.item.set_secret.call_args.args[0]
        self.assertEqual(len(json.loads(raw)["accounts"]), 2)
        self.assertEqual(json.loads(raw)["accounts"][0], self.entries[0])
        self.assertEqual(
            self.item.set_secret.call_args.kwargs["content_type"], auth_bridge.CONTENT_TYPE
        )

    def test_stale_hotp_counter_fails_without_writing(self):
        entry = self.entries[0] | {"type": "hotp", "counter": 2**53 + 9}
        self.item.get_secret.return_value = json.dumps({"version": 1, "accounts": [entry]}).encode()
        self.assertFalse(self.request("next", id=entry["id"], expected_counter="0")["ok"])
        self.item.set_secret.assert_not_called()
        self.assertTrue(
            self.request("next", id=entry["id"], expected_counter=str(entry["counter"]))["ok"]
        )
        stored = json.loads(self.item.set_secret.call_args.args[0])["accounts"][0]
        self.assertEqual(stored["counter"], entry["counter"] + 1)

    def test_delete_uses_snapshot_and_only_removes_selected(self):
        entry = self.entries[0]
        self.assertTrue(self.request("delete", id=entry["id"], expected_counter="0")["ok"])
        self.assertEqual(json.loads(self.item.set_secret.call_args.args[0])["accounts"], [])

    @patch.object(auth_bridge, "copy_until")
    def test_copy_recomputes_code_and_bounds_clipboard_lifetime(self, copier):
        with patch.object(auth_bridge.time, "time", return_value=59.9):
            result = self.request("copy", id=self.entries[0]["id"])
        self.assertTrue(result["ok"])
        copier.assert_called_once_with(auth.otp(self.entries[0], 59.9), 1)

    def test_duplicate_or_corrupt_vault_is_not_overwritten(self):
        with patch.object(auth_bridge, "search_items", return_value=[self.item, self.item]):
            self.assertFalse(self.request("import_uri", uri=URI)["ok"])
        self.item.get_secret.return_value = b'{"version":999,"accounts":[]}'
        self.assertFalse(self.request("import_uri", uri=URI)["ok"])
        self.item.set_secret.assert_not_called()

    def test_creation_never_replaces_or_implicitly_unlocks(self):
        with (
            patch.object(auth_bridge, "search_items", return_value=[]),
            patch.object(auth_bridge, "get_collection_by_alias") as collection,
        ):
            collection.return_value.is_locked.return_value = True
            self.assertTrue(self.request("import_uri", uri=URI)["locked"])
            collection.return_value.create_item.assert_not_called()
            collection.return_value.unlock.assert_not_called()
            collection.return_value.is_locked.return_value = False
            self.assertTrue(self.request("import_uri", uri=URI)["ok"])
            self.assertFalse(collection.return_value.create_item.call_args.kwargs["replace"])

    def test_backup_publication_is_private_and_never_overwrites(self):
        destination = self.runtime / "backup.json"
        auth_bridge.export_file(str(destination), b"encrypted")
        self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o600)
        with self.assertRaisesRegex(RequestError, "already exists"):
            auth_bridge.export_file(str(destination), b"replacement")
        self.assertEqual(destination.read_bytes(), b"encrypted")
        self.assertEqual(list(self.runtime.glob(".dux-auth-*")), [])
        link = self.runtime / "link.json"
        link.symlink_to(destination)
        with self.assertRaises(RequestError):
            auth_bridge.export_file(str(link), b"replacement")
        with self.assertRaises(OSError):
            auth_bridge.read_file(str(link), 100)

    def test_files_are_local_regular_and_bounded(self):
        for value in ("relative", "https://example.com/qr", "file://remote/qr", "file:///qr#bad"):
            with self.subTest(value=value), self.assertRaises(RequestError):
                auth_bridge.local_path(value)
        path = self.runtime / "fixture"
        path.write_bytes(b"abc")
        with self.assertRaises(RequestError):
            auth_bridge.read_file(str(path), 2)
        self.assertEqual(auth_bridge.read_file(path.as_uri(), 3), b"abc")

    def test_unsafe_runtime_and_lock_symlinks_fail(self):
        os.chmod(self.runtime, 0o755)  # noqa: S103 - exercise rejection of unsafe directories
        with self.assertRaises(RequestError), auth_bridge.vault_lock():
            self.fail("Unsafe directory was accepted")
        os.chmod(self.runtime, 0o700)
        (self.runtime / "dux-authenticator.lock").symlink_to(self.runtime / "elsewhere")
        with self.assertRaises(OSError), auth_bridge.vault_lock():
            self.fail("Symlink lock was accepted")

    @patch.object(auth_bridge, "qr_image")
    def test_incomplete_qr_import_cannot_write(self, decoder):
        from test_auth import google_uri

        decoder.return_value = [google_uri(size=2)]
        self.assertFalse(self.request("import_images", paths=["/unused"])["ok"])
        self.item.set_secret.assert_not_called()

    def test_edit_validates_every_field_and_keeps_the_seed_unless_replaced(self):
        entry = self.entries[0]
        request = {"id": entry["id"], "expected_counter": str(entry["counter"])}
        for bad in (
            {"issuer": "", "name": ""},
            {"name": None},
            {"digits": 7},
            {"algorithm": "MD5"},
            {"counter": "-1"},
            {"counter": 5},
            {"secret": "not base32!"},
        ):
            with self.subTest(bad=bad):
                self.assertFalse(self.request("edit", **request, **bad)["ok"])
        self.item.set_secret.assert_not_called()
        changes = {"issuer": "Renamed", "name": "me", "digits": 8, "period": 60, "secret": ""}
        self.assertTrue(self.request("edit", **request, **changes)["ok"])
        saved = json.loads(self.item.set_secret.call_args.args[0])["accounts"]
        self.assertEqual(saved, [entry | changes | {"secret": entry["secret"]}])
        hotp = {"type": "hotp", "counter": "9007199254740993", "secret": "JBSWY3DPEHPK3PXQ"}
        self.assertTrue(self.request("edit", **request, **hotp)["ok"])
        saved = json.loads(self.item.set_secret.call_args.args[0])["accounts"][0]
        self.assertEqual((saved["counter"], saved["secret"]), (9007199254740993, hotp["secret"]))
        self.assertEqual(saved["type"], "hotp")

    def test_reorder_saves_a_permutation_or_nothing(self):
        other = auth.merge_accounts(self.entries, [auth.uri_account(URI.replace("fixture?", "o?"))])
        self.entries = other[0]
        self.item.get_secret.return_value = json.dumps(
            {"version": 1, "accounts": self.entries}
        ).encode()
        first, second = (entry["id"] for entry in self.entries)
        for ids in ([first], [first, first], [first, second, "extra"], "nope", [1, 2]):
            with self.subTest(ids=ids):
                self.assertFalse(self.request("reorder", ids=ids)["ok"])
        self.assertTrue(self.request("reorder", ids=[first, second])["ok"])
        self.item.set_secret.assert_not_called()
        self.assertTrue(self.request("reorder", ids=[second, first])["ok"])
        raw = self.item.set_secret.call_args.args[0]
        self.assertEqual(json.loads(raw)["accounts"], self.entries[::-1])

    def test_text_file_imports_every_uri_or_nothing(self):
        path = self.runtime / "codes.txt"
        other = URI.replace("fixture?", "other?")
        path.write_text(f"﻿{URI}\r\n\n  {other}  \n")
        result = self.request("import_images", paths=[str(path)])
        self.assertIn("Imported 1", result["result"]["message"])
        self.item.set_secret.reset_mock()
        path.write_text(f"{other}\nnot-a-uri\n")
        self.assertFalse(self.request("import_images", paths=[str(path)])["ok"])
        path.write_bytes(b"\xff\xfe")
        self.assertFalse(self.request("import_images", paths=[str(path)])["ok"])
        self.item.set_secret.assert_not_called()

    @patch.object(auth_bridge.subprocess, "run")
    def test_qr_decoder_uses_stdin_not_secret_arguments(self, run):
        path = self.runtime / "qr.png"
        image = b"\x89PNG\r\n\x1a\nsynthetic"
        path.write_bytes(image)
        run.return_value = Mock(returncode=0, stdout=(URI + "\n").encode())
        self.assertEqual(auth_bridge.qr_image(str(path)), [URI])
        self.assertEqual(run.call_args.kwargs["input"], image)
        self.assertNotIn(str(path), run.call_args.args[0])
        self.assertEqual(run.call_args.kwargs["env"]["MAGICK_DISK_LIMIT"], "0")

    def test_camera_cleans_up_its_child_after_scan(self):
        reader, writer = os.pipe()
        os.write(writer, (URI + "\n").encode())
        os.close(writer)
        with os.fdopen(reader, "rb") as stream:
            child = Mock(stdout=stream, pid=12345)
            with (
                patch.object(auth_bridge.subprocess, "Popen", return_value=child) as popen,
                patch.object(auth_bridge.os, "killpg") as kill,
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(len(auth_bridge.scan_camera("/dev/video0")), 1)
            self.assertEqual(json.loads(output.getvalue())["event"], "scan")
            self.assertIn("--nodisplay", popen.call_args.args[0])
            kill.assert_called_once()
            child.wait.assert_called_once()

    def test_provider_errors_do_not_leak_seeds(self):
        self.item.get_secret.side_effect = RuntimeError(SECRET)
        result = self.request("list")
        self.assertFalse(result["ok"])
        self.assertNotIn(SECRET, json.dumps(result))


if __name__ == "__main__":
    unittest.main()
