import json
import unittest
from pathlib import Path

from backend.auth_bridge import ATTRIBUTES

ROOT = Path(__file__).resolve().parents[1]


class PluginTests(unittest.TestCase):
    def test_one_plugin_hosts_both_panels(self):
        manifest = json.loads((ROOT / "plugin" / "plugin.json").read_text())
        self.assertEqual(manifest["id"], "duxSecrets")
        self.assertEqual(manifest["component"], "./Secrets.qml")
        self.assertEqual(
            {file.name for file in (ROOT / "plugin").glob("*.qml")},
            {
                "Secrets.qml",
                "SecretsPanel.qml",
                "SecretsStore.qml",
                "AuthenticatorPanel.qml",
                "AuthenticatorStore.qml",
                "CertificatesPanel.qml",
                "CertificatesStore.qml",
            },
        )
        self.assertFalse((ROOT / "authenticator").exists())

    def test_authenticator_keeps_the_existing_vault_identity(self):
        self.assertEqual(ATTRIBUTES, {"application": "dux-secrets", "purpose": "authenticator"})


if __name__ == "__main__":
    unittest.main()
