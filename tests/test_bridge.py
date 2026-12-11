import contextlib
import io
import json
import unittest
from unittest.mock import Mock, patch

from backend import bridge

COLLECTION = "/org/freedesktop/secrets/collection/test"
ITEM = COLLECTION + "/1"


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.item = Mock(item_path=ITEM)
        self.item.get_label.return_value = "Synthetic mail token"
        self.item.get_attributes.return_value = {"service": "test", "account": "fixture"}
        self.item.get_modified.return_value = 123
        self.item.is_locked.return_value = False
        self.item.get_secret.return_value = b"synthetic-secret"
        self.item.get_secret_content_type.return_value = "application/x-test"
        self.collection = Mock(collection_path=COLLECTION)
        self.collection.get_label.return_value = "Test keyring"
        self.collection.is_locked.return_value = False
        self.collection.get_all_items.return_value = [self.item]
        self.collection.create_item.return_value = self.item
        self.provider = patch.object(bridge, "get_all_collections", return_value=[self.collection])
        self.provider.start()
        self.addCleanup(self.provider.stop)

    def request(self, action, **values):
        return bridge.dispatch(
            {"action": action, "collection": COLLECTION, "item": ITEM, **values}, Mock()
        )

    def test_browsing_never_retrieves_secrets(self):
        self.request("collections")
        result = self.request("items")
        self.assertEqual(result[0]["attributes"]["service"], "test")
        self.item.get_secret.assert_not_called()
        self.item.get_secret_content_type.assert_not_called()
        self.collection.unlock.assert_not_called()

    def test_all_items_skip_locked_keyrings_and_name_their_keyring(self):
        locked = Mock(collection_path="/locked")
        locked.is_locked.return_value = True
        with patch.object(bridge, "get_all_collections", return_value=[locked, self.collection]):
            result = bridge.dispatch({"action": "all_items"}, Mock())
        self.assertEqual([(i["path"], i["collection"]) for i in result], [(ITEM, COLLECTION)])
        locked.get_all_items.assert_not_called()
        locked.unlock.assert_not_called()
        self.item.get_secret.assert_not_called()

    def test_locked_collection_does_not_unlock_implicitly(self):
        self.collection.is_locked.return_value = True
        with self.assertRaises(bridge.RequestError):
            self.request("reveal")
        self.collection.unlock.assert_not_called()
        self.item.get_secret.assert_not_called()

    def test_metadata_edits_do_not_replace_secret(self):
        self.request("rename_item", label="New label", expected="Synthetic mail token")
        self.request(
            "set_attributes", attributes='{"other":"value"}', expected=self.item.get_attributes()
        )
        self.item.set_label.assert_called_once_with("New label")
        self.item.set_attributes.assert_called_once_with({"other": "value"})
        self.item.set_secret.assert_not_called()
        self.item.get_secret.assert_not_called()
        self.item.get_secret_content_type.assert_not_called()

    def test_stale_metadata_is_not_written(self):
        with self.assertRaises(bridge.RequestError):
            self.request("set_attributes", attributes="{}", expected={"old": "value"})
        self.item.set_attributes.assert_not_called()

    def test_invalid_attributes_never_write(self):
        for value in ("[]", '{"number":1}', '{"x":"1","x":"2"}', '{"x":"\\u0000"}'):
            with self.subTest(value=value), self.assertRaises(bridge.RequestError):
                self.request("set_attributes", attributes=value, expected={})
        self.item.set_attributes.assert_not_called()

    def test_create_never_replaces_matching_attributes(self):
        self.request("create_item", label="New entry", attributes="{}", secret="", encoding="text")
        self.collection.create_item.assert_called_once_with(
            "New entry", {}, b"", replace=False, content_type="text/plain; charset=utf-8"
        )

    def test_replace_preserves_metadata_and_content_type(self):
        self.request(
            "replace_secret",
            secret="AP8=",
            encoding="base64",
            expected=bridge.item_metadata(self.item),
        )
        self.item.set_secret.assert_called_once_with(b"\x00\xff", content_type="application/x-test")
        self.item.set_label.assert_not_called()
        self.item.set_attributes.assert_not_called()

    def test_invalid_base64_does_not_replace_secret(self):
        with self.assertRaises(bridge.RequestError):
            self.request(
                "replace_secret",
                secret="not base64!",
                encoding="base64",
                expected=bridge.item_metadata(self.item),
            )
        self.item.set_secret.assert_not_called()

    def test_binary_and_control_characters_use_base64(self):
        for value in (b"\x00\xff", b"\x1b[31mred", "hidden\u202ename".encode()):
            self.item.get_secret.return_value = value
            result = self.request("reveal")
            self.assertEqual(result["encoding"], "base64")
            self.assertEqual(
                bridge.secret_bytes({"secret": result["value"], "encoding": "base64"})[0], value
            )

    def test_reveal_is_bounded_and_hex_is_exact(self):
        self.item.get_secret.return_value = b"a" * 5000
        result = self.request("reveal", encoding="hex")
        self.assertTrue(result["truncated"])
        self.assertEqual(result["value"], "61" * (bridge.PREVIEW_LIMIT // 2))

    @patch.object(bridge, "copy_until")
    def test_copy_uses_the_complete_value_not_the_preview(self, copy):
        self.item.get_secret.return_value = b"a" * 5000
        self.request("copy")
        copy.assert_called_once_with("a" * 5000, 30)

    def test_delete_refuses_stale_item_snapshot(self):
        expected = bridge.item_metadata(self.item)
        self.item.get_modified.return_value = 456
        with self.assertRaises(bridge.RequestError):
            self.request("delete_item", expected=expected)
        self.item.delete.assert_not_called()

    def test_collection_delete_refuses_new_entries(self):
        with self.assertRaises(bridge.RequestError):
            self.request("delete_collection", confirmation="Test keyring", expected_items=[])
        self.collection.delete.assert_not_called()
        self.request("delete_collection", confirmation="Test keyring", expected_items=[ITEM])
        self.collection.delete.assert_called_once()

    def test_item_must_belong_to_selected_collection(self):
        with self.assertRaises(bridge.RequestError):
            self.request(
                "delete_item", item="/somewhere/else", expected=bridge.item_metadata(self.item)
            )
        self.item.delete.assert_not_called()

    def test_lock_state_is_verified(self):
        with self.assertRaises(bridge.RequestError):
            self.request("lock")
        self.collection.lock.assert_called_once()

    @patch.object(bridge.subprocess, "Popen")
    def test_codes_stay_for_every_paste_and_outlive_the_helper(self, popen):
        child = popen.return_value
        child.wait.side_effect = bridge.subprocess.TimeoutExpired("wl-copy", 0.5)
        bridge.copy_until("123456", 7)
        command = popen.call_args.args[0]
        self.assertNotIn("123456", command)
        self.assertNotIn("--paste-once", command)
        for flag in ("timeout", "7s", "--sensitive", "--foreground"):
            self.assertIn(flag, command)
        self.assertTrue(popen.call_args.kwargs["start_new_session"])
        child.stdin.write.assert_called_once_with(b"123456")
        child.stdin.close.assert_called_once()
        child.wait.side_effect = None
        child.wait.return_value = 1
        with self.assertRaises(bridge.RequestError):
            bridge.copy_until("123456", 7)

    @patch.object(bridge.subprocess, "Popen")
    def test_invalid_clipboard_lifetimes_never_start_a_process(self, popen):
        for lifetime in (0, 31, True, "1", 1.5):
            with self.subTest(lifetime=lifetime), self.assertRaises(bridge.RequestError):
                bridge.copy_until("123456", lifetime)
        popen.assert_not_called()

    def test_provider_errors_are_redacted(self):
        with (
            patch.object(bridge.secretstorage, "dbus_init", side_effect=RuntimeError("PRIVATE")),
            patch.object(
                bridge.sys, "stdin", io.TextIOWrapper(io.BytesIO(b'{"action":"collections"}\n'))
            ),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            bridge.main()
        self.assertNotIn("PRIVATE", output.getvalue())
        self.assertFalse(json.loads(output.getvalue())["ok"])

    def test_oversized_request_never_connects(self):
        raw = io.TextIOWrapper(io.BytesIO(b"x" * (bridge.MAX_REQUEST + 1)))
        with (
            patch.object(bridge.sys, "stdin", raw),
            patch.object(bridge.secretstorage, "dbus_init") as connect,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            bridge.main()
        connect.assert_not_called()
        self.assertFalse(json.loads(output.getvalue())["ok"])


if __name__ == "__main__":
    unittest.main()
