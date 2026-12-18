import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_backend import backend


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.path = self.root / "config.json"
        self.settings = {
            "checkout": str(self.root),
            "homeManagerUser": "example_user",
            "profiles": {"workstation": "Example workstation"},
            "configurationDirectory": "",
            "packagesDirectory": "",
            "homeSource": "modules/home.nix",
            "editableDirectory": "modules",
            "sourceInput": None,
        }
        environment = patch.dict(os.environ, {"DUX_NIX_CONFIG": str(self.path)})
        environment.start()
        self.addCleanup(environment.stop)

    def test_missing_and_invalid_configuration_fail_closed(self):
        self.assertIn("error", backend.load_configuration())
        self.path.write_text("not JSON")
        self.assertIn("error", backend.load_configuration())
        for field, value in (
            ("checkout", "relative"),
            ("homeManagerUser", 'unsafe"; throw "expression'),
            ("profiles", {}),
            ("profiles", {"bad profile": "Example"}),
            ("configurationDirectory", "../outside"),
            ("packagesDirectory", "/outside"),
            ("editableDirectory", "../outside"),
            ("homeSource", "module.txt"),
            ("sourceInput", "--option"),
        ):
            with self.subTest(field=field, value=value):
                self.path.write_text(json.dumps(self.settings | {field: value}))
                self.assertIn("error", backend.load_configuration())

    def test_single_checkout_and_edit_scope_come_from_configuration(self):
        self.path.write_text(json.dumps(self.settings))
        settings = backend.load_configuration()
        self.assertEqual(settings, self.settings)
        with patch.dict(backend.CONFIGURATION, settings, clear=True):
            self.assertTrue(backend.unified_checkout(self.root))
            self.assertEqual(backend.configuration_repo(self.root), self.root)
            self.assertEqual(backend.package_repo(self.root), self.root)
            self.assertEqual(backend.home_source(self.root), "modules/home.nix")
            self.assertEqual(backend.local_public_flags(self.root), ["--no-update-lock-file"])
            self.assertIn('homeUser = "example_user"', backend.package_context("workstation"))
            self.assertNotIn("@home-user@", backend.package_context("workstation"))
            backend.run("git", "init", "--initial-branch=main", str(self.root))
            (self.root / "modules").mkdir()
            home = self.root / "modules/home.nix"
            home.write_text(
                "{ pkgs, ... }: {\n  home.packages = with pkgs; [\n    hello\n  ];\n}\n"
            )
            (self.root / "machine.nix").write_text(home.read_text())
            backend.git(self.root, "add", ".")
            self.assertEqual(backend.package_source(self.root)[0], home)
            with self.assertRaises(ValueError):
                backend.package_source(self.root, "machine.nix")
