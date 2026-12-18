import io
import json
import os
import shutil
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

import test_packages
from test_backend import backend


class SourcePackageTests(unittest.TestCase):
    def setUp(self):
        test_packages.PackageTests.setUp(self)
        self.source = "extras/creative-tools.nix"
        self.source_path = self.path.parent / self.source
        self.source_path.parent.mkdir()
        self.source_text = """{ config, lib, pkgs, ... }: {
  config = lib.mkIf config.creativeTools.enable {
    home.packages = with pkgs; [
      example-editor # Keep this comment.
      example-player
    ];
    example.setting = "keep me";
  };
}
"""
        self.source_path.write_text(self.source_text)
        self.original = self.original.replace(
            "  home.packages", "  imports = [ ./extras/creative-tools.nix ];\n  home.packages"
        )
        self.path.write_text(self.original)
        backend.git(self.path.parent, "add", ".")
        self.status_function = backend.status
        self.enterContext(
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "one"})
        )

    def selection(self, root=None):
        root = root or self.root
        attributes = backend.package_source(root, self.source)[3]
        return {
            "source": self.source,
            "sourceKey": self.source + "::example-editor",
            "attribute": "example-editor",
            "enabled": "example-editor" in attributes,
            "name": "example-editor",
            "mainProgram": "example-editor",
            "reason": "",
            "path": "/nix/store/example-editor",
            "paths": {"one": "/nix/store/example-editor", "two": "/nix/store/example-editor"},
            "profiles": {"one": True, "two": False},
            "derivations": {},
            "files": [],
            "associations": [],
        }

    def test_discovery_only_accepts_reachable_tracked_public_package_lists(self):
        (self.path.parent / "untracked.nix").write_text(self.source_text)
        with (
            patch.object(backend, "package_module_bindings", return_value=""),
            patch.object(
                backend,
                "package_eval",
                return_value={
                    "one": [
                        "home.nix",
                        self.source,
                        "untracked.nix",
                        "../system/work.nix",
                    ],
                    "two": ["home.nix"],
                },
            ),
        ):
            self.assertEqual(
                backend.imported_package_sources(self.root, "one"),
                {self.source: {"one": True, "two": False}},
            )
        value = self.selection() | {"profiles": {"one": True, "two": True}}
        with (
            patch.object(
                backend,
                "imported_package_sources",
                return_value={self.source: {"one": True, "two": False}},
            ),
            patch.object(backend, "package_selections", return_value=[value]),
        ):
            self.assertEqual(
                backend.imported_package_selections(self.root, "one")[0]["profiles"],
                {"one": True, "two": False},
            )
        for value in (
            "../system/work.nix::example-editor",
            "home.nix::hello",
            self.source + "::builtins.abort x",
            "/etc/source.nix::hello",
        ):
            with self.assertRaises(ValueError):
                backend.source_package_key(value)
        self.source_path.unlink()
        self.source_path.symlink_to(self.private)
        with self.assertRaises(ValueError):
            backend.package_source(self.root, self.source)

    def test_imported_changes_invalidate_the_shared_queue_fingerprint(self):
        first = backend.package_state(self.root)
        self.assertIn("example-editor", first["sourcePackages"][self.source])
        self.source_path.write_text(self.source_text + "# Another edit\n")
        self.assertNotEqual(first["fingerprint"], backend.package_state(self.root)["fingerprint"])

    def test_imported_cache_metadata_cannot_supply_unsafe_files_or_options(self):
        value = self.selection()
        self.assertTrue(backend.valid_source_package(value))
        for invalid in (
            value | {"source": "../private.nix"},
            value | {"paths": None},
            value | {"files": [{"group": "services.ssh", "name": "x", "roots": []}]},
            value | {"details": {"editOption": "programs.bash.enable"}},
        ):
            self.assertFalse(backend.valid_source_package(invalid))

    def test_browser_maps_a_conditional_choice_even_on_the_inactive_profile(self):
        record = self.selection()
        index = {
            "packages": [
                test_packages.PackageTests.index_package(
                    "example-editor", configuredElsewhere=True, owners=["editable"]
                )
            ],
            "sourceSelections": [record],
            "selectionFingerprint": backend.package_state(self.root)["fingerprint"],
        }
        with patch.object(backend, "history_catalog", return_value={}):
            app = backend.package_browser(index, self.root)["packages"][0]
        self.assertEqual(app["editSource"], self.source + "::example-editor")
        self.assertTrue(app["sourceEnabled"])
        self.assertFalse(app["installed"])
        self.source_path.write_text(self.source_text + "# Changed source\n")
        with patch.object(backend, "history_catalog", return_value={}):
            self.assertNotIn("editSource", backend.package_browser(index, self.root)["packages"][0])

    def test_transaction_preserves_modes_and_rolls_back_a_failed_second_replacement(self):
        self.path.chmod(0o640)
        self.source_path.chmod(0o600)
        updated_home = self.original + "# Home change\n"
        updated_source = self.source_text.replace("      example-editor # Keep this comment.\n", "")
        original_replace = backend.replace_package_file
        failed = False

        def replace(path, data, mode):
            nonlocal failed
            if path == self.path and not failed:
                failed = True
                raise OSError("Simulated disk failure")
            return original_replace(path, data, mode)

        with (
            patch.object(backend, "replace_package_file", side_effect=replace),
            self.assertRaises(OSError),
        ):
            backend.save_package_files(
                self.root, {"home.nix": updated_home, self.source: updated_source}
            )
        self.assertEqual(self.path.read_text(), self.original)
        self.assertEqual(self.source_path.read_text(), self.source_text)
        self.assertFalse(backend.package_save_journal(self.root).exists())
        backend.save_package_files(
            self.root, {"home.nix": updated_home, self.source: updated_source}
        )
        self.assertEqual(self.path.read_text(), updated_home)
        self.assertEqual(self.source_path.read_text(), updated_source)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(self.source_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.private.read_text(), "private configuration stays unchanged\n")

    def test_interrupted_transaction_recovers_only_its_own_writes(self):
        updated = self.source_text + "# Saved by this app\n"
        journal = backend.package_save_journal(self.root)
        journal.write_text(
            json.dumps(
                {
                    "version": 1,
                    "files": [
                        {
                            "source": self.source,
                            "before": self.source_text,
                            "after": updated,
                            "mode": 0o640,
                        }
                    ],
                }
            )
        )
        self.source_path.write_text(updated)
        self.assertTrue(backend.recover_package_save(self.root))
        self.assertEqual(self.source_path.read_text(), self.source_text)
        self.assertFalse(journal.exists())
        journal.write_text(
            json.dumps(
                {
                    "version": 1,
                    "files": [
                        {
                            "source": self.source,
                            "before": self.source_text,
                            "after": updated,
                            "mode": 0o640,
                        }
                    ],
                }
            )
        )
        self.source_path.write_text(self.source_text + "# A user's edit\n")
        with self.assertRaisesRegex(ValueError, "wasn't overwritten"):
            backend.recover_package_save(self.root)
        self.assertTrue(self.source_path.read_text().endswith("# A user's edit\n"))
        self.assertTrue(journal.exists())

    def test_status_recovers_an_interrupted_save_before_offering_a_build(self):
        updated = self.source_text + "# Interrupted write\n"
        backend.package_save_journal(self.root).write_text(
            json.dumps(
                {
                    "version": 1,
                    "files": [
                        {
                            "source": self.source,
                            "before": self.source_text,
                            "after": updated,
                            "mode": 0o600,
                        }
                    ],
                }
            )
        )
        self.source_path.write_text(updated)
        with (
            patch.object(backend, "installed", return_value=({"profile": "one"}, "")),
            patch.object(
                backend, "repository", side_effect=[{"name": "system"}, {"name": "editable"}]
            ),
            patch.object(backend, "public_pin", return_value="a" * 40),
            patch.object(backend, "generations", return_value=[]),
            patch.object(backend, "apply_support", return_value={"canApply": False}),
        ):
            # setUp replaces status for save tests, call its original implementation here.
            status = self.status_function(self.root)
        self.assertTrue(status["canBuild"])
        self.assertTrue(status["packageSaveRecovered"])
        self.assertIn("was rolled back", status["setupNotice"])
        self.assertEqual(self.source_path.read_text(), self.source_text)

    def test_source_details_cli_keeps_the_request_identity_and_owning_file(self):
        target = self.source + "::example-editor"
        output = io.StringIO()
        with (
            patch("sys.argv", ["backend", "package-source-technical-details", target]),
            patch.object(
                backend, "package_candidates", return_value=[{"attribute": "example-editor"}]
            ) as candidates,
            redirect_stdout(output),
        ):
            self.assertEqual(backend.main(), 0)
        self.assertEqual(candidates.call_args.args[0], ["example-editor"])
        self.assertEqual(candidates.call_args.kwargs["source_file"], self.source)
        self.assertTrue(candidates.call_args.kwargs["selected"])
        self.assertEqual(json.loads(output.getvalue())["packageDetails"]["attribute"], target)

    def test_mixed_save_edits_the_owning_list_and_keeps_other_apps_and_conditions(self):
        self.original = self.original.replace(
            "  home.packages", "  programs.example-program.enable = true;\n  home.packages"
        )
        self.path.write_text(self.original)
        backend.git(self.path.parent, "add", ".")
        backend.git(
            self.path.parent,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-m",
            "Fixture",
        )
        snapshot = self.root / "snapshot"
        original_run = backend.run

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                if snapshot.exists():
                    for path in (snapshot / "home.nix", snapshot / self.source):
                        path.write_bytes(
                            (self.path.parent / path.relative_to(snapshot)).read_bytes()
                        )
                else:
                    shutil.copytree(
                        self.path.parent, snapshot, ignore=shutil.ignore_patterns(".git")
                    )
                return json.dumps({"path": str(snapshot)})
            return original_run(*args, **kwargs)

        def selections(root, profile, known=()):
            return [self.selection(root)]

        def programs(root, profile, known=()):
            path, text, _, _ = backend.package_source(root)
            offset = text.index("programs.example-program.enable")
            return [
                {
                    "option": "programs.example-program.enable",
                    "name": "example-program",
                    "mainProgram": "example-program",
                    "enabled": "programs.example-program.enable = true" in text,
                    "path": "/nix/store/example-program",
                    "reason": "",
                    "removeAttributes": [],
                    "position": {
                        "file": str(path),
                        "line": text[:offset].count("\n") + 1,
                        "column": offset - text.rfind("\n", 0, offset),
                    },
                }
            ]

        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_source_key", return_value="a"),
            patch.object(backend, "imported_package_selections", side_effect=selections),
            patch.object(backend, "program_options", side_effect=programs),
            patch.object(backend, "check_program_changes") as validate,
            patch.object(
                backend, "package_candidates", return_value=[{"configuredElsewhere": False}]
            ),
            patch.object(backend.subprocess, "run", side_effect=self.commands),
        ):
            result = backend.change_packages(
                [
                    {
                        "action": "source-package-remove",
                        "attribute": self.source + "::example-editor",
                    },
                    {"action": "package-add", "attribute": "hello"},
                    {"action": "program-disable", "attribute": "programs.example-program.enable"},
                ],
                backend.package_state(self.root)["fingerprint"],
                self.root,
            )
            self.assertNotIn("example-editor", result["sourcePackages"][self.source])
            self.assertIn("hello", result["configured"])
            self.assertFalse(result["programs"]["programs.example-program.enable"])
            self.assertIn("example-player", self.source_path.read_text())
            self.assertIn("lib.mkIf config.creativeTools.enable", self.source_path.read_text())
            self.assertIn('example.setting = "keep me"', self.source_path.read_text())
            self.assertEqual(validate.call_args.args[-1], {self.source + "::example-editor": False})
            restored = backend.change_packages(
                [
                    {"action": "source-package-add", "attribute": self.source + "::example-editor"},
                ],
                result["fingerprint"],
                self.root,
            )
        self.assertIn("example-editor", restored["sourcePackages"][self.source])
        self.assertIn("hello", restored["configured"])
        self.assertEqual(self.private.read_text(), "private configuration stays unchanged\n")

    @unittest.skipUnless(os.environ.get("DUX_NIX_TEST_LIB"), "Needs the pinned Nix library")
    def test_nix_import_discovery_and_conditional_metadata_are_generic(self):
        self.path.write_text(
            self.original.replace("{ pkgs, ... }", "{ config, lib, pkgs, ... }").replace(
                "imports = [ ./extras/creative-tools.nix ];",
                "imports = lib.optionals config.creativeTools.enable "
                "[ ./extras/creative-tools.nix ];",
            )
        )
        original_run = backend.run

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                return json.dumps({"path": str(self.path.parent)})
            return original_run(*args, **kwargs)

        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_eval", return_value={}) as evaluate,
        ):
            backend.imported_package_sources(self.root, "one")
            discovery = evaluate.call_args.args[0]
            evaluate.return_value = []
            backend.package_selections(self.root, "one", self.source)
            metadata = evaluate.call_args.args[0]
        fixture = """let
          lib = import @lib@;
          package = name: { type = "derivation"; name = "${name}-1";
            drvPath = "/nix/store/00000000000000000000000000000000-${name}.drv";
            outPath = "/nix/store/00000000000000000000000000000000-${name}";
          };
          pkgs = { inherit lib; ripgrep = package "ripgrep";
            beamPackages.erlang = package "erlang";
            example-editor = package "example-editor";
            example-player = package "example-player";
          };
          host = active: { inherit pkgs;
            config.home-manager.users.fixture_user.creativeTools.enable = active;
          };
          hosts = { one = host true; two = host false; };
        in (@expression@) hosts""".replace("@lib@", os.environ["DUX_NIX_TEST_LIB"])
        for expression, expected in (
            (discovery, {"one": ["home.nix", self.source], "two": ["home.nix"]}),
            (metadata, None),
        ):
            result = subprocess.run(
                [
                    "nix-instantiate",
                    "--eval",
                    "--strict",
                    "--json",
                    "--store",
                    "dummy://",
                    "--expr",
                    fixture.replace("@expression@", expression),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            if expected:
                self.assertEqual(data, expected)
            else:
                self.assertEqual(
                    {p["attribute"] for p in data}, {"example-editor", "example-player"}
                )
                self.assertTrue(all(p["enabled"] for p in data))
                self.assertTrue(all(p["profiles"] == {"one": True, "two": False} for p in data))

    @unittest.skipUnless(os.environ.get("DUX_NIX_TEST_LIB"), "Needs the pinned Nix library")
    def test_staged_reinstall_preserves_the_original_profile_condition(self):
        captured = []

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                return json.dumps({"path": str(self.path.parent)})
            captured.append(args[-1])
            return '{"valid": true, "roots": []}'

        record = self.selection()
        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_source_key", return_value="a"),
        ):
            backend.check_program_changes(
                self.root,
                "one",
                self.original,
                {record["sourceKey"]: record},
                {record["sourceKey"]: True},
            )
        fixture = """let
          lib = import @lib@;
          host = present: { pkgs.lib = lib;
            config.home-manager.users.fixture_user.home = {
              packages = if present then ["/nix/store/example-editor"] else [];
              file = {};
            };
            config.environment.systemPackages = [];
          };
        in (@expression@) { one = host @one@; two = host @two@; }
        """.replace("@lib@", os.environ["DUX_NIX_TEST_LIB"]).replace("@expression@", captured[0])
        for one, two, expected in (
            ("true", "false", True),
            ("false", "false", False),
            ("true", "true", False),
        ):
            value = fixture.replace("@one@", one).replace("@two@", two)
            result = subprocess.run(
                [
                    "nix-instantiate",
                    "--eval",
                    "--strict",
                    "--json",
                    "--store",
                    "dummy://",
                    "--expr",
                    value,
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["valid"], expected)
