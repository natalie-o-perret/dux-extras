import json
import re
import unittest
from pathlib import Path

from backend.auth_bridge import ATTRIBUTES

ROOT = Path(__file__).resolve().parents[1]


class PluginTests(unittest.TestCase):
    def test_each_folder_is_an_installable_plugin(self):
        for folder, plugin_id, component in (
            ("duxSecrets", "duxSecrets", "Secrets.qml"),
            ("duxAnimations", "duxAnimations", "DuxAnimations.qml"),
        ):
            with self.subTest(plugin=plugin_id):
                manifest = json.loads((ROOT / "plugins" / folder / "plugin.json").read_text())
                self.assertEqual(manifest["id"], plugin_id)
                self.assertEqual(manifest["component"], "./" + component)
                self.assertTrue((ROOT / "plugins" / folder / component).is_file())

    def test_dux_secrets_runs_its_helpers_from_its_own_folder(self):
        # Registry installs copy only the plugin folder, so every helper module must live there.
        for store in (ROOT / "plugins" / "duxSecrets").glob("*Store.qml"):
            with self.subTest(store=store.name):
                module = re.search(
                    r'helperCommand: \["python3", "-m", "([a-z_.]+)"\]', store.read_text()
                )
                self.assertIsNotNone(module)
                path = ROOT / "plugins" / "duxSecrets" / (module[1].replace(".", "/") + ".py")
                self.assertTrue(path.is_file(), path)

    def test_authenticator_keeps_the_existing_vault_identity(self):
        self.assertEqual(ATTRIBUTES, {"application": "dux-secrets", "purpose": "authenticator"})


if __name__ == "__main__":
    unittest.main()
