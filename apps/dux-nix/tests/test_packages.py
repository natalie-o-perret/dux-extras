import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from test_backend import backend


class PackageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        cache = patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "cache")})
        cache.start()
        self.addCleanup(cache.stop)
        public = self.root / "editable"
        backend.run("git", "init", "--initial-branch=main", str(public))
        self.path = public / "home.nix"
        self.original = (
            "{ pkgs, ... }: {\n"
            "  # Keep this unrelated setting.\n"
            '  example = "unchanged";\n'
            "  home.packages = with pkgs; [\n"
            "    ripgrep # Keep the existing comment.\n"
            "    beamPackages.erlang\n"
            "  ];\n"
            "}\n"
        )
        self.path.write_text(self.original)
        backend.git(public, "add", "home.nix")
        private = self.root / "system"
        private.mkdir()
        self.private = private / "work.nix"
        self.private.write_text("private configuration stays unchanged\n")
        parser = patch.object(
            backend.shutil, "which", return_value="/nix/store/nix/bin/nix-instantiate"
        )
        parser.start()
        self.addCleanup(parser.stop)
        original_run = subprocess.run

        def commands(command, **kwargs):
            if Path(command[0]).name == "nix-instantiate":
                self.assertEqual(command, ["/nix/store/nix/bin/nix-instantiate", "--parse", "-"])
                return subprocess.CompletedProcess(command, 0, "", "")
            return original_run(command, **kwargs)

        self.commands = commands

    def change(self, action, attribute, fingerprint=None):
        return backend.change_package(
            action,
            attribute,
            fingerprint or backend.package_state(self.root)["fingerprint"],
            self.root,
        )

    def test_add_and_remove_preserve_other_edits_comments_permissions_and_private_files(self):
        os.chmod(self.path, 0o640)
        with (
            patch.object(
                backend, "package_candidates", return_value=[{"configuredElsewhere": False}]
            ),
            patch.object(backend.subprocess, "run", side_effect=self.commands),
        ):
            added = self.change("package-add", "hello")
            self.assertIn("hello", added["configured"])
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
            removed = self.change("package-remove", "hello", added["fingerprint"])
        self.assertNotIn("hello", removed["configured"])
        self.assertEqual(self.path.read_text(), self.original)
        self.assertEqual(self.private.read_text(), "private configuration stays unchanged\n")
        self.assertFalse(list(self.path.parent.glob(".dux-nix-*")))

    def test_removal_is_confined_to_the_named_list_entry(self):
        with patch.object(backend.subprocess, "run", side_effect=self.commands):
            self.change("package-remove", "ripgrep")
        self.assertIn('example = "unchanged"', self.path.read_text())
        self.assertIn("beamPackages.erlang", self.path.read_text())
        self.assertNotIn("ripgrep #", self.path.read_text())

    def test_batch_validates_every_choice_and_saves_once(self):
        changes = [
            {"action": "package-add", "attribute": "hello"},
            {"action": "package-add", "attribute": "jq"},
            {"action": "package-remove", "attribute": "ripgrep"},
        ]
        fingerprint = backend.package_state(self.root)["fingerprint"]
        for candidates in ([], [{"configuredElsewhere": False}, {"configuredElsewhere": True}]):
            with patch.object(backend, "package_candidates", return_value=candidates):
                with self.assertRaises(ValueError):
                    backend.change_packages(changes, fingerprint, self.root)
            self.assertEqual(self.path.read_text(), self.original)
        with (
            patch.object(
                backend, "package_candidates", return_value=[{"configuredElsewhere": False}] * 2
            ) as candidates,
            patch.object(backend.subprocess, "run", side_effect=self.commands),
            patch.object(backend.os, "replace", wraps=os.replace) as replace,
        ):
            result = backend.change_packages(changes, fingerprint, self.root)
        candidates.assert_called_once_with(["hello", "jq"], self.root)
        replace.assert_called_once()
        self.assertEqual(result["configured"], ["beamPackages.erlang", "hello", "jq"])
        self.assertIn('example = "unchanged"', self.path.read_text())
        self.assertEqual(self.private.read_text(), "private configuration stays unchanged\n")

    def test_batch_rejects_malformed_and_duplicate_choices_without_writing(self):
        add = {"action": "package-add", "attribute": "hello"}
        for changes in (
            None,
            {},
            [],
            [None],
            [add, add],
            [dict(add, attribute="hello;bad")],
            [dict(add, action="apply")],
            [dict(add, extra=True)],
        ):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                backend.change_packages(changes, "a" * 64, self.root)
            self.assertEqual(self.path.read_text(), self.original)

    def test_batch_cli_saves_without_building_or_activating(self):
        changes = [{"action": "package-add", "attribute": "hello"}]
        with (
            patch.object(
                backend.sys, "argv", ["backend", "package-save", json.dumps(changes), "a" * 64]
            ),
            patch.object(
                backend, "change_packages", return_value={"configured": ["hello"]}
            ) as save,
            patch.object(backend, "status", return_value={}),
            patch.object(backend, "build") as build,
            patch.object(backend, "apply_preview") as apply,
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(backend.main(), 0)
        save.assert_called_once_with(changes, "a" * 64)
        build.assert_not_called()
        apply.assert_not_called()
        self.assertTrue(json.loads(output.getvalue())["packageEdited"])

    def test_missing_private_or_module_managed_packages_cannot_be_added_or_removed(self):
        for candidates in ([], [{"configuredElsewhere": True}]):
            with patch.object(backend, "package_candidates", return_value=candidates):
                with self.assertRaises(ValueError):
                    self.change("package-add", "hello")
        with self.assertRaises(ValueError):
            self.change("package-remove", "exoctl")
        self.assertEqual(self.path.read_text(), self.original)

    def test_stale_selection_and_concurrent_edits_fail_without_overwriting_them(self):
        fingerprint = backend.package_state(self.root)["fingerprint"]
        self.path.write_text(self.original + "# Another edit\n")
        with self.assertRaisesRegex(ValueError, "Configuration changed"):
            self.change("package-remove", "ripgrep", fingerprint)
        concurrent = self.path.read_text()

        def commands(command, **kwargs):
            if Path(command[0]).name == "nix-instantiate":
                self.path.write_text(concurrent + "# Edited while checking syntax\n")
            return self.commands(command, **kwargs)

        with patch.object(backend.subprocess, "run", side_effect=commands):
            with self.assertRaisesRegex(ValueError, "while editing"):
                self.change("package-remove", "ripgrep")
        self.assertEqual(self.path.read_text(), concurrent + "# Edited while checking syntax\n")
        self.assertFalse(list(self.path.parent.glob(".dux-nix-*")))

    def test_invalid_syntax_or_failed_atomic_save_preserves_the_original(self):
        with patch.object(backend.subprocess, "run", side_effect=self.commands):
            with patch.object(backend.os, "replace", side_effect=OSError("Cannot save")):
                with self.assertRaises(OSError):
                    self.change("package-remove", "ripgrep")
        self.assertEqual(self.path.read_text(), self.original)
        self.assertFalse(list(self.path.parent.glob(".dux-nix-*")))

        def commands(command, **kwargs):
            if Path(command[0]).name == "nix-instantiate":
                raise subprocess.CalledProcessError(1, command, stderr="Invalid syntax")
            return self.commands(command, **kwargs)

        with patch.object(backend.subprocess, "run", side_effect=commands):
            with self.assertRaises(subprocess.CalledProcessError):
                self.change("package-remove", "ripgrep")
        self.assertEqual(self.path.read_text(), self.original)

    def test_symlinks_complex_lists_duplicate_entries_and_expressions_are_refused(self):
        for text in (
            self.original.replace("    beamPackages.erlang", "    (pkgs.hello.override {})"),
            self.original.replace("    beamPackages.erlang", "    ripgrep"),
        ):
            self.path.write_text(text)
            with self.assertRaises(ValueError):
                self.change("package-remove", "ripgrep")
            self.assertEqual(self.path.read_text(), text)
        self.path.unlink()
        self.path.symlink_to(self.private)
        with self.assertRaises(ValueError):
            backend.package_state(self.root)
        self.assertEqual(self.private.read_text(), "private configuration stays unchanged\n")
        for attribute in ("../private", 'hello; builtins.readFile "/private"', "hello\nripgrep"):
            with self.assertRaises(ValueError):
                backend.change_package("package-add", attribute, "a" * 64, self.root)

    def test_search_is_literal_and_uses_the_local_snapshot_without_nix(self):
        original = backend.run
        calls = []

        def commands(*args, **kwargs):
            calls.append(args)
            return original(*args, **kwargs)

        packages = [
            self.index_package("hello", description="Literal he.* match"),
            self.index_package("pi-coding-agent", version="1.5.0"),
        ]
        cache = backend.package_index_path()
        cache.parent.mkdir(parents=True)
        cache.write_text(
            json.dumps({"key": "snapshot", "ownershipVersion": 1, "packages": packages})
        )
        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "history_catalog", return_value={}),
            patch.object(backend, "package_eval", side_effect=AssertionError("No Nix per query")),
        ):
            result = backend.search_packages("he.*", self.root)
            pi = backend.search_packages("pi", self.root)
            self.assertEqual(backend.search_packages("--help", self.root)["results"], [])
        self.assertEqual([p["attribute"] for p in result["results"]], ["hello"])
        self.assertEqual(pi["results"][0]["version"], "1.5.0")
        self.assertEqual(pi["results"][0]["displayName"], "Pi")
        self.assertEqual(result["configured"], ["beamPackages.erlang", "ripgrep"])
        self.assertFalse(result["truncated"])
        self.assertTrue(all(call[0] == "git" for call in calls))
        self.assertEqual(self.path.read_text(), self.original)

    @staticmethod
    def index_package(attribute, **overrides):
        return {
            "attribute": attribute,
            "pname": attribute,
            "version": "1",
            "description": "An app",
            "configuredElsewhere": False,
            "owners": [],
            **overrides,
        }

    def test_index_refresh_is_keyed_by_configuration_and_never_uses_stale_data_after_failure(self):
        packages = [self.index_package("hello"), self.index_package("private-tool")]
        ownership = {
            "configured": ["private-tool"],
            "catalogues": [{"name": "private-tool", "repository": "system"}],
        }
        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "x1"}),
            patch.object(backend, "package_source_key", return_value="a") as key,
            patch.object(backend, "package_ownership", return_value=ownership),
            patch.object(backend, "package_selections", return_value=[]),
            patch.object(backend, "program_options", return_value=[]) as programs,
            patch.object(backend, "package_eval", return_value=packages) as evaluate,
        ):
            result = backend.package_index(self.root)
            self.assertEqual(result["packages"][1]["owners"], ["system"])
            self.assertTrue(result["packages"][1]["configuredElsewhere"])
            self.assertEqual(backend.package_index(self.root), result)
            self.assertEqual(evaluate.call_count, 1)
            cache = backend.package_index_path()
            legacy = result.copy()
            legacy.pop("programsVersion")
            cache.write_text(json.dumps(legacy))
            self.assertEqual(backend.package_index(self.root), result)
            self.assertEqual(programs.call_count, 2)
            self.assertEqual(evaluate.call_count, 1)
            self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
            previous = cache.read_bytes()
            key.return_value = "b"
            evaluate.side_effect = ValueError("Bad configuration")
            with self.assertRaisesRegex(ValueError, "Bad configuration"):
                backend.package_index(self.root)
            self.assertEqual(cache.read_bytes(), previous)
            evaluate.side_effect = None
            key.side_effect = ["b", "c"]
            with self.assertRaisesRegex(ValueError, "Configuration changed"):
                backend.package_index(self.root)
            self.assertEqual(cache.read_bytes(), previous)
            key.side_effect = None
            self.assertEqual(backend.package_index(self.root)["key"], "software-index-v2:b")

    def test_invalid_or_unwritable_index_cache_does_not_block_a_fresh_catalogue(self):
        cache = backend.package_index_path()
        cache.parent.mkdir(parents=True)
        for saved in (
            "invalid json",
            json.dumps({"key": "a", "packages": [self.index_package("bad;expression")]}),
        ):
            cache.write_text(saved)
            self.assertIsNone(backend.read_package_index())
        cache.unlink()
        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "x1"}),
            patch.object(backend, "package_source_key", return_value="a"),
            patch.object(
                backend, "package_ownership", return_value={"configured": [], "catalogues": []}
            ),
            patch.object(backend, "package_eval", return_value=[]),
            patch.object(backend, "package_selections", return_value=[]),
            patch.object(backend, "program_options", return_value=[]),
            patch.object(backend.os, "replace", side_effect=OSError("Cannot cache")),
        ):
            self.assertEqual(backend.package_index(self.root)["packages"], [])
        self.assertEqual(list(cache.parent.iterdir()), [])

    def test_browser_uses_actual_installed_apps_and_deduplicates_aliases(self):
        index = {
            "packages": [
                self.index_package("ripgrep"),
                self.index_package("rg", pname="ripgrep"),
                self.index_package("firefox", configuredElsewhere=True),
            ]
        }
        installed = {"ripgrep": {"versions": {"0.9"}, "paths": {"/nix/store/installed"}}}
        with patch.object(backend, "history_catalog", return_value=installed):
            result = backend.package_browser(index, self.root)
        self.assertEqual(
            [p["attribute"] for p in result["packages"] if p["installed"]], ["ripgrep"]
        )
        self.assertEqual(result["packages"][0]["installedVersion"], "0.9")
        self.assertFalse(result["packages"][0]["installedApp"])
        self.assertTrue(result["packages"][0]["installedTool"])
        self.assertTrue(result["packages"][2]["featured"])
        self.assertEqual(result["packages"][2]["displayName"], "Firefox")
        self.assertFalse(result["packages"][2]["installed"])
        for available in (True, False):
            with (
                patch.object(backend, "history_catalog", side_effect=FileNotFoundError()),
                patch.object(
                    backend,
                    "exported_applications",
                    side_effect=None if available else ValueError("Missing"),
                    return_value=installed,
                ),
            ):
                result = backend.package_browser(index, self.root)
            self.assertTrue(result["notice"])
            self.assertEqual(any(p["installed"] for p in result["packages"]), available)

    def test_installed_wrapper_maps_to_the_exact_editable_entry_only_with_a_fresh_snapshot(self):
        self.path.write_text(self.original.replace("beamPackages.erlang", "scaledVlc"))
        index = {
            "packages": [self.index_package("vlc")],
            "selections": [{"attribute": "scaledVlc", "name": "vlc-scaled", "mainProgram": "vlc"}],
            "selectionFingerprint": backend.package_state(self.root)["fingerprint"],
        }
        installed = {"vlc": {"versions": {"1"}, "paths": set()}}
        with patch.object(backend, "history_catalog", return_value=installed):
            app = backend.package_browser(index, self.root)["packages"][0]
            self.assertEqual(app["attribute"], "vlc")
            self.assertEqual(app["editAttribute"], "scaledVlc")
            self.assertEqual(app["owners"], ["editable"])
            self.path.write_text(self.path.read_text() + "# Another edit\n")
            self.assertNotIn(
                "editAttribute", backend.package_browser(index, self.root)["packages"][0]
            )
            index["selectionFingerprint"] = backend.package_state(self.root)["fingerprint"]
            self.path.write_text(
                self.path.read_text().replace("    scaledVlc", "    secondVlc\n    scaledVlc")
            )
            index["selectionFingerprint"] = backend.package_state(self.root)["fingerprint"]
            index["selections"].append(
                {"attribute": "secondVlc", "name": "other-vlc", "mainProgram": "vlc"}
            )
            self.assertNotIn(
                "editAttribute", backend.package_browser(index, self.root)["packages"][0]
            )

    @unittest.skipUnless(os.environ.get("DUX_NIX_TEST_LIB"), "Needs the pinned Nix library")
    def test_local_binding_details_use_the_wrapper_derivation_not_the_base_package(self):
        text = self.original.replace(
            "{ pkgs, ... }: {",
            """{ pkgs, ... }: let scaledVlc = pkgs.vlc // {
          name = "vlc-scaled";
          drvPath = "/nix/store/00000000000000000000000000000000-vlc-scaled.drv";
        }; in {""",
        ).replace("beamPackages.erlang", "scaledVlc")
        self.path.write_text(text)
        original_run = backend.run

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                self.assertIn("--no-write-lock-file", args)
                return json.dumps({"path": str(self.path.parent)})
            return original_run(*args, **kwargs)

        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "test"}),
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_eval", return_value=[]) as evaluate,
        ):
            backend.package_candidates(
                ["scaledVlc"], self.root, details=True, selected=True, technical=True
            )
        self.assertTrue(evaluate.call_args.kwargs["impure"])
        expression = evaluate.call_args.args[0]
        fixture = """let
          lib = import @lib@;
          package = name: { type = "derivation"; inherit name; version = "1";
            meta.mainProgram = "vlc";
            drvPath = "/nix/store/00000000000000000000000000000000-base.drv";
            outputName = "out";
            outPath = "/nix/store/00000000000000000000000000000000-output";
          };
          hosts.test.pkgs = { inherit lib; ripgrep = package "ripgrep-1"; vlc = package "vlc-1"; };
          hosts.test.config = {
            environment.systemPackages = [];
            home-manager.users.fixture_user.home.packages = [];
          };
        in (@expression@) hosts""".replace("@lib@", os.environ["DUX_NIX_TEST_LIB"]).replace(
            "@expression@", expression
        )
        result = subprocess.run(
            [
                "nix-instantiate",
                "--eval",
                "--strict",
                "--json",
                "--store",
                "dummy://",
                "--expr",
                fixture,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout)[0]["temporaryCommand"],
            "nix shell '/nix/store/00000000000000000000000000000000-vlc-scaled.drv^out'",
        )

    def test_installed_apps_exclude_system_commands_and_combine_desktop_wrappers(self):
        desktop = self.root / "editor/share/applications"
        desktop.mkdir(parents=True)
        (desktop / "editor.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Friendly Editor\nIcon=editor\n"
            "Exec=editor %U\nCategories=Development;TextEditor;\n"
        )
        hidden = self.root / "helper/share/applications"
        hidden.mkdir(parents=True)
        (hidden / "helper.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Background Helper\nNoDisplay=true\n"
        )
        names = [
            "acl",
            "bash",
            "binutils",
            "binutils-unwrapped",
            "ripgrep",
            "editor",
            "editor-unwrapped",
            "helper",
        ]
        index = {"packages": [self.index_package(name) for name in names]}
        installed = {name: {"versions": {"1"}, "paths": {str(self.root / name)}} for name in names}
        installed["editor-unwrapped"]["paths"] = installed["editor"]["paths"]
        with patch.object(backend, "history_catalog", return_value=installed):
            result = backend.package_browser(index, self.root)
        apps = [p for p in result["packages"] if p["installedApp"]]
        self.assertEqual([p["attribute"] for p in apps], ["editor"])
        self.assertEqual(apps[0]["displayName"], "Friendly Editor")
        self.assertEqual(apps[0]["icon"], "editor")
        self.assertEqual(apps[0]["category"], "Development")
        self.assertEqual(
            [p["attribute"] for p in result["packages"] if p["installedTool"]], ["ripgrep"]
        )
        self.assertTrue(all(p["installed"] for p in result["packages"]))
        self.assertEqual(len(result["packages"]), len(names))
        component = next(p for p in result["packages"] if p["attribute"] == "editor-unwrapped")
        self.assertNotIn("displayName", component)
        self.assertNotIn("icon", component)
        self.assertNotIn("desktopId", component)

    def test_synthesised_component_duplicates_are_hidden_without_hiding_real_packages_or_choices(
        self,
    ):
        self.path.write_text(self.original.replace("beamPackages.erlang", "chromium"))
        metadata = {
            "desktopId": "chromium-browser.desktop",
            "displayName": "Chromium",
            "icon": "chromium",
            "description": "Access the Internet",
            "category": "Internet",
        }
        installed = {
            "chromium": {"versions": {"1"}, "paths": {"/browser"}},
            "chromium-unwrapped": {"versions": {"1"}, "paths": {"/component"}},
            "menu-only-app": {"versions": {"2"}, "paths": {"/other"}},
        }

        def desktop(app):
            return (
                metadata
                if "/other" not in app["paths"]
                else {"desktopId": "other.desktop", "displayName": "Another App", "icon": "other"}
            )

        index = {
            "packages": [
                self.index_package("chromium", configuredElsewhere=True, owners=["editable"])
            ]
        }
        with (
            patch.object(backend, "history_catalog", return_value=installed),
            patch.object(backend, "desktop_metadata", side_effect=desktop),
        ):
            result = backend.package_browser(index, self.root)
            self.assertEqual(
                [p["attribute"] for p in result["packages"]], ["chromium", "menu-only-app"]
            )
            self.assertEqual(result["packages"][0]["displayName"], "Chromium")
            self.assertTrue(result["packages"][1]["installedApp"])
            index["packages"].append(self.index_package("chromium-unwrapped"))
            component = backend.package_browser(index, self.root)["packages"][1]
            self.assertEqual(component["attribute"], "chromium-unwrapped")
            self.assertNotIn("displayName", component)
            self.assertNotIn("desktopId", component)
            self.assertTrue(component["installed"])
            index["packages"].pop()
            self.path.write_text(
                self.path.read_text().replace(
                    "    chromium", "    chromium-unwrapped\n    chromium"
                )
            )
            result = backend.package_browser(index, self.root)
            component = next(
                p for p in result["packages"] if p["attribute"] == "chromium-unwrapped"
            )
            self.assertIn(component["attribute"], result["state"]["configured"])
            self.assertTrue(component["installed"])
            self.assertNotIn("displayName", component)

    def test_installed_browser_is_not_confused_with_an_unrelated_same_name_package(self):
        directory = self.root / "browser/share/applications"
        directory.mkdir(parents=True)
        (directory / "helium.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=Helium Browser\n"
            "Comment=A web browser\nCategories=Network;WebBrowser;\n"
        )
        self.path.write_text(self.original.replace("    beamPackages.erlang", "    helium"))
        index = {
            "packages": [
                self.index_package("haskellPackages.helium", pname="helium", version="1.8.1")
            ]
        }
        installed = {"helium": {"versions": {"0.23.1.1"}, "paths": {str(self.root / "browser")}}}
        with patch.object(backend, "history_catalog", return_value=installed):
            result = backend.package_browser(index, self.root)
        compiler, browser = result["packages"]
        self.assertFalse(compiler["installed"])
        self.assertNotIn("desktopId", compiler)
        self.assertTrue(browser["installedApp"])
        self.assertEqual(browser["attribute"], "helium")
        self.assertIn(browser["attribute"], result["state"]["configured"])
        self.assertEqual(browser["installedVersion"], "0.23.1.1")
        self.assertEqual(browser["displayName"], "Helium Browser")
        self.assertEqual(browser["description"], "A web browser")

    def test_desktop_app_metadata_skips_hidden_invalid_and_non_application_entries(self):
        directory = self.root / "app/share/applications"
        directory.mkdir(parents=True)
        invalid = [
            "invalid syntax",
            "[Desktop Entry]\nType=Link\nName=Web Link",
            "[Desktop Entry]\nType=Application\nName=Hidden\nHidden=true",
            "[Desktop Entry]\nType=Application\nName=Hidden\nNoDisplay=true",
            "[Desktop Entry]\nType=Application\nName=Invalid\nNoDisplay=maybe",
            "[Desktop Entry]\nType=Application\nName= ",
        ]
        for i, contents in enumerate(invalid):
            (directory / f"{i}.desktop").write_text(contents)
        app = {"paths": {str(self.root / "app")}}
        self.assertEqual(backend.desktop_metadata(app), {})
        (directory / "valid.desktop").write_text(
            "[Desktop Entry]\nType=Application\nName=100% Real App\nCategories=Audio;\n"
        )
        self.assertEqual(backend.desktop_metadata(app)["displayName"], "100% Real App")
        self.assertEqual(backend.desktop_metadata(app)["category"], "Music & audio")

    def test_browser_cli_streams_the_previous_snapshot_while_refreshing(self):
        cached = {"key": "a", "packages": []}
        for refreshed in (cached, {"key": "b", "packages": []}, ValueError("Refresh failed")):
            with (
                self.subTest(refreshed=refreshed),
                patch.object(backend.sys, "argv", ["backend", "package-index"]),
                patch.object(backend, "read_package_index", return_value=cached),
                patch.object(backend, "package_browser", return_value={"packages": []}),
                patch.object(backend, "package_index", side_effect=[refreshed]),
                redirect_stdout(io.StringIO()) as output,
            ):
                code = backend.main()
            messages = [json.loads(line) for line in output.getvalue().splitlines()]
            self.assertTrue(messages[0]["refreshing"])
            self.assertIn("packageBrowser", messages[0])
            if isinstance(refreshed, Exception):
                self.assertEqual(code, 1)
                self.assertIn("Refresh failed", messages[1]["error"])
            else:
                self.assertEqual(code, 0)
                self.assertEqual("packageBrowser" in messages[1], refreshed["key"] != "a")

    @unittest.skipUnless(os.environ.get("DUX_NIX_TEST_LIB"), "Needs the pinned Nix library")
    def test_full_effective_index_handles_broken_and_nested_packages_without_building(self):
        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "test"}),
            patch.object(backend, "package_source_key", return_value="a"),
            patch.object(
                backend, "package_ownership", return_value={"configured": [], "catalogues": []}
            ),
            patch.object(backend, "package_eval", return_value=[]) as evaluate,
            patch.object(backend, "package_selections", return_value=[]),
            patch.object(backend, "program_options", return_value=[]),
        ):
            backend.package_index(self.root)
        expression = evaluate.call_args.args[0]
        fixture = """let
          lib = import @lib@;
          package = meta: {
            type = "derivation"; name = "example-9"; version = "9"; inherit meta;
            drvPath = throw "Never build or evaluate paths";
          };
          hosts.test.pkgs = {
            inherit lib;
            good = package { description = "Effective overlay description"; };
            broken = package { broken = true; };
            invalid = throw "Not a package";
            badMetadata = package { description = throw "Unavailable"; };
            nullMetadata = (package { description = null; }) // { version = null; };
            group = {
              recurseForDerivations = true; nested = package {};
              invalid = throw "Skip only this entry";
            };
          };
        in (@expression@) hosts""".replace("@lib@", os.environ["DUX_NIX_TEST_LIB"]).replace(
            "@expression@", expression
        )
        result = subprocess.run(
            [
                "nix-instantiate",
                "--eval",
                "--strict",
                "--json",
                "--store",
                "dummy://",
                "--expr",
                fixture,
            ],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "HOME": str(self.root)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        packages = json.loads(result.stdout)
        self.assertEqual(
            [p["attribute"] for p in packages], ["good", "group.nested", "nullMetadata"]
        )
        self.assertEqual(packages[0]["version"], "9")
        self.assertEqual(packages[0]["description"], "Effective overlay description")
        self.assertEqual(packages[2]["version"], "")
        self.assertEqual(packages[2]["description"], "")

    def test_short_and_overlong_searches_never_invoke_nix(self):
        with patch.object(backend, "run") as run:
            for query in ("", "x", "x" * 81):
                with self.assertRaises(ValueError):
                    backend.search_packages(query, self.root)
            run.assert_not_called()

    def test_search_arguments_cannot_be_interpreted_as_command_options(self):
        with (
            patch.object(backend.sys, "argv", ["backend", "package-search", "--", "--help"]),
            patch.object(backend, "search_packages", return_value={"results": []}) as search,
            redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(backend.main(), 0)
        search.assert_called_once_with("--help")

    def test_existing_packages_are_checked_across_all_machine_profiles(self):
        with (
            patch.object(
                backend, "status", return_value={"canBuild": True, "profile": "laptop-b"}
            ),
            patch.object(backend, "run", return_value="[]") as run,
        ):
            self.assertEqual(backend.package_candidates(["hello"], self.root), [])
        command = run.call_args.args
        self.assertIn(f"{self.root / 'system'}#nixosConfigurations", command)
        self.assertIn("builtins.attrValues hosts", command[-1])
        self.assertIn('builtins.getAttr "laptop-b" hosts', command[-1])
        self.assertIn('environment.etc."dux-nix/applications.json".text or "[]"', command[-1])
        self.assertIn("owners = lib.unique", command[-1])

    def test_catalogue_cache_tracks_sources_revisions_and_input_locks(self):
        metadata = {
            "path": "/nix/store/source",
            "locked": {"rev": "a"},
            "locks": {
                "nodes": {"public": {"locked": {"type": "path", "narHash": "a", "lastModified": 1}}}
            },
        }
        snapshot = {
            "configured": ["hello"],
            "catalogues": [{"name": "hello", "repository": "editable"}],
        }
        with (
            patch.object(backend, "run", side_effect=lambda *args, **kwargs: json.dumps(metadata)),
            patch.object(backend, "package_eval", return_value=snapshot) as evaluate,
        ):
            for _ in range(2):
                self.assertEqual(backend.package_catalogue("snapshot", self.root, "x1"), snapshot)
            self.assertEqual(evaluate.call_count, 1)
            metadata["locks"]["nodes"]["public"]["locked"]["lastModified"] = 2
            backend.package_catalogue("snapshot", self.root, "x1")
            self.assertEqual(evaluate.call_count, 1)
            metadata["path"] = "/nix/store/new-source"
            backend.package_catalogue("snapshot", self.root, "x1")
            self.assertEqual(evaluate.call_count, 2)
            metadata["locked"]["rev"] = "b"
            backend.package_catalogue("snapshot", self.root, "x1")
            self.assertEqual(evaluate.call_count, 3)
            metadata["locks"]["nodes"]["public"]["locked"]["narHash"] = "b"
            backend.package_catalogue("snapshot", self.root, "x1")
            self.assertEqual(evaluate.call_count, 4)
            backend.package_catalogue("snapshot", self.root, "l13")
            self.assertEqual(evaluate.call_count, 5)
            cache = self.root / "cache/dux-nix/package-catalogue.json"
            self.assertEqual(cache.stat().st_mode & 0o777, 0o600)
            malformed = json.loads(cache.read_text())
            malformed["data"] = {"configured": "not a list", "catalogues": []}
            cache.write_text(json.dumps(malformed))
            backend.package_catalogue("snapshot", self.root, "l13")
            self.assertEqual(evaluate.call_count, 6)
            cache.write_text("invalid json")
            backend.package_catalogue("snapshot", self.root, "l13")
            self.assertEqual(evaluate.call_count, 7)

    def test_changed_sources_failed_evaluation_and_unwritable_cache_never_serve_stale_data(self):
        metadata = {"path": "/nix/store/source", "locked": {}, "locks": {}}
        snapshot = {"configured": [], "catalogues": []}
        cache = self.root / "cache/dux-nix/package-catalogue.json"
        with (
            patch.object(backend, "run", return_value=json.dumps(metadata)),
            patch.object(backend, "package_eval", return_value=snapshot),
        ):
            backend.package_catalogue("snapshot", self.root, "x1")
        original = cache.read_bytes()
        with (
            patch.object(backend, "run", return_value=json.dumps(dict(metadata, path="/new"))),
            patch.object(backend, "package_eval", side_effect=ValueError("Cannot evaluate")),
        ):
            with self.assertRaisesRegex(ValueError, "Cannot evaluate"):
                backend.package_catalogue("snapshot", self.root, "x1")
        self.assertEqual(cache.read_bytes(), original)
        cache.unlink()
        with (
            patch.object(
                backend,
                "run",
                side_effect=[json.dumps(metadata), json.dumps(dict(metadata, path="/new"))],
            ),
            patch.object(backend, "package_eval", return_value=snapshot),
        ):
            with self.assertRaisesRegex(ValueError, "changed during search"):
                backend.package_catalogue("snapshot", self.root, "x1")
        self.assertFalse(cache.exists())
        with (
            patch.object(backend, "run", return_value=json.dumps(metadata)),
            patch.object(backend, "package_eval", return_value=snapshot),
            patch.object(backend.os, "replace", side_effect=OSError("Cannot cache")),
        ):
            self.assertEqual(backend.package_catalogue("snapshot", self.root, "x1"), snapshot)
        self.assertEqual(list(cache.parent.iterdir()), [])

    def test_package_saves_never_trust_the_display_cache(self):
        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "x1"}),
            patch.object(
                backend, "package_catalogue", side_effect=AssertionError("No cached validation")
            ) as cache,
            patch.object(backend, "package_eval", return_value=[{"configuredElsewhere": True}]),
        ):
            with self.assertRaisesRegex(ValueError, "managed elsewhere"):
                self.change("package-add", "hello")
        cache.assert_not_called()
        self.assertEqual(self.path.read_text(), self.original)

    @unittest.skipUnless(os.environ.get("DUX_NIX_TEST_LIB"), "Needs the pinned Nix library")
    def test_details_normalise_metadata_and_keep_the_actual_overlay_source_and_output(self):
        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "test"}),
            patch.object(backend, "run", return_value="[]") as run,
        ):
            backend.package_candidates(
                ["single", "multiple", "missing"], self.root, details=True, technical=True
            )
        expression = run.call_args.args[-1]
        fixture = """let
          lib = import @lib@;
          package = metadata: {
            type = "derivation";
            name = "example-1";
            version = "1";
            drvPath = "/nix/store/00000000000000000000000000000000-example.drv";
            outputName = "bin";
            outPath = "/nix/store/00000000000000000000000000000000-example";
            meta = metadata;
          };
          hosts.test = {
            pkgs = {
              inherit lib;
              single = package {
                homepage = "https://example.org";
                license = { fullName = "MIT License"; };
                position = "/nix/store/overlay-source/package.nix:12";
              };
              multiple = package {
                homepage = [ "https://one.example" "https://two.example" ];
                license = [ { spdxId = "MIT"; } "Custom" { shortName = "other"; } {} ];
              };
              missing = package {};
            };
            config = {
              environment.systemPackages = [];
              home-manager.users.fixture_user.home.packages = [];
            };
          };
        in (@expression@) hosts"""
        fixture = fixture.replace("@lib@", os.environ["DUX_NIX_TEST_LIB"]).replace(
            "@expression@", expression
        )
        evaluation = subprocess.run(  # noqa: S603 - evaluates only this local fixture
            [
                "nix-instantiate",
                "--eval",
                "--strict",
                "--json",
                "--store",
                "dummy://",
                "--expr",
                fixture,
            ],
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "HOME": str(self.root)},
        )
        self.assertEqual(evaluation.returncode, 0, evaluation.stderr)
        details = json.loads(evaluation.stdout)
        self.assertEqual(details[0]["homepages"], ["https://example.org"])
        self.assertEqual(details[0]["licenses"], ["MIT License"])
        self.assertEqual(details[0]["sourcePosition"], "/nix/store/overlay-source/package.nix:12")
        self.assertEqual(
            details[0]["temporaryCommand"],
            "nix shell '/nix/store/00000000000000000000000000000000-example.drv^bin'",
        )
        self.assertEqual(details[1]["homepages"], ["https://one.example", "https://two.example"])
        self.assertEqual(details[1]["licenses"], ["MIT", "Custom", "other", "Unknown"])
        self.assertEqual(details[2]["homepages"], [])
        self.assertEqual(details[2]["licenses"], [])
        self.assertEqual(details[2]["sourcePosition"], "")
        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "test"}),
            patch.object(backend, "run", return_value="[]") as run,
        ):
            backend.package_candidates(["single"], self.root, details=True)
        basic = (
            fixture.replace(expression, run.call_args.args[-1])
            .replace(
                'drvPath = "/nix/store/00000000000000000000000000000000-example.drv";',
                'drvPath = throw "Basic details must not evaluate derivations";',
            )
            .replace(
                'outPath = "/nix/store/00000000000000000000000000000000-example";',
                'outPath = throw "Basic details must not evaluate outputs";',
            )
        )
        basic_result = subprocess.run(
            evaluation.args[:-1] + [basic], capture_output=True, text=True, check=False
        )
        self.assertEqual(basic_result.returncode, 0, basic_result.stderr)
        basic_details = json.loads(basic_result.stdout)[0]
        self.assertEqual(basic_details["licenses"], ["MIT License"])
        self.assertNotIn("temporaryCommand", basic_details)
        self.assertNotIn("configuredElsewhere", basic_details)
        self.assertNotIn("outputPath", basic_details)
        self.assertEqual(details[2]["longDescription"], "")
        lightweight = fixture.replace("lib.optionalAttrs true", "lib.optionalAttrs false").replace(
            'drvPath = "/nix/store/00000000000000000000000000000000-example.drv";',
            'drvPath = throw "Search must not evaluate derivations";',
        )
        command = evaluation.args[:-1] + [lightweight]
        result = subprocess.run(  # noqa: S603 - same local fixture, no derivation evaluation
            command,
            capture_output=True,
            text=True,
            check=False,
            env={**os.environ, "HOME": str(self.root)},
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("temporaryCommand", json.loads(result.stdout)[0])
        lazy = lightweight.replace(
            "config = {",
            """config = {
          duxNix.applicationCatalogue = [{
            name = "example"; repository = "system";
            path = "/nix/store/00000000000000000000000000000000-example";
          }];
          environment.etc."dux-nix/applications.json".text = throw "Do not serialise the catalogue";
        """,
        )
        legacy = lightweight.replace(
            "config = {",
            """config = {
          environment.etc."dux-nix/applications.json".text = builtins.toJSON [
            { name = "example"; repository = "editable";
              path = "/nix/store/00000000000000000000000000000000-example"; }
          ];
        """,
        )
        for variant in (lazy, legacy):
            result = subprocess.run(  # noqa: S603 - local lazy/fallback/cache fixtures only
                evaluation.args[:-1] + [variant],
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ, "HOME": str(self.root)},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn("owners", json.loads(result.stdout)[0])

    def test_same_name_libraries_do_not_inherit_featured_app_branding(self):
        index = {
            "packages": [
                self.index_package(
                    "audacity", version="3.7.8", configuredElsewhere=True, owners=["editable"]
                ),
                self.index_package("haskellPackages.audacity", pname="audacity", version="0.0.2.2"),
            ]
        }
        installed = {"audacity": {"versions": {"3.7.8"}, "paths": set()}}
        with patch.object(backend, "history_catalog", return_value=installed):
            app, library = backend.package_browser(index, self.root)["packages"]
        self.assertEqual(app["displayName"], "Audacity")
        self.assertTrue(app["installedApp"])
        self.assertNotIn("displayName", library)
        self.assertNotIn("icon", library)
        self.assertFalse(library["configuredElsewhere"])
        self.assertEqual(library["owners"], [])

    def test_index_verifies_same_name_ownership_and_reuses_the_verified_cache(self):
        packages = [
            self.index_package("audacity"),
            self.index_package("haskellPackages.audacity", pname="audacity"),
        ]
        ownership = {
            "configured": ["audacity"],
            "catalogues": [{"name": "audacity", "repository": "editable"}],
        }
        exact = [dict(packages[0], configuredElsewhere=True, owners=["editable"]), packages[1]]
        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "x1"}),
            patch.object(backend, "package_source_key", return_value="a"),
            patch.object(backend, "package_ownership", return_value=ownership),
            patch.object(backend, "package_selections", return_value=[]),
            patch.object(backend, "program_options", return_value=[]),
            patch.object(backend, "package_eval", return_value=packages),
            patch.object(backend, "package_candidates", return_value=exact) as verify,
        ):
            result = backend.package_index(self.root)
            self.assertTrue(result["packages"][0]["configuredElsewhere"])
            self.assertFalse(result["packages"][1]["configuredElsewhere"])
            self.assertEqual(result["packages"][1]["owners"], [])
            self.assertEqual(backend.package_index(self.root), result)
            verify.assert_called_once_with(["audacity", "haskellPackages.audacity"], self.root)

    @unittest.skipUnless(os.environ.get("DUX_NIX_TEST_LIB"), "Needs the pinned Nix library")
    def test_ownership_compares_identity_even_when_name_and_version_are_identical(self):
        with (
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "test"}),
            patch.object(backend, "package_eval", return_value=[]) as evaluate,
        ):
            backend.package_candidates(["audacity", "alias", "haskellPackages.audacity"], self.root)
        expression = evaluate.call_args.args[0]
        fixture = """let
          lib = import @lib@;
          package = suffix: { type = "derivation"; name = "audacity-1"; version = "1"; meta = {};
            drvPath = "/nix/store/00000000000000000000000000000000-${suffix}.drv";
            outPath = "/nix/store/00000000000000000000000000000000-${suffix}";
          };
          app = package "app";
          hosts.test.pkgs = { inherit lib; audacity = app; alias = app;
            haskellPackages.audacity = package "library"; };
          hosts.test.config = {
            environment.systemPackages = [app];
            home-manager.users.fixture_user.home.packages = [];
            duxNix.applicationCatalogue = [{
              name = "audacity"; repository = "editable"; path = toString app;
            }];
          };
        in (@expression@) hosts""".replace("@lib@", os.environ["DUX_NIX_TEST_LIB"]).replace(
            "@expression@", expression
        )
        result = subprocess.run(
            [
                "nix-instantiate",
                "--eval",
                "--strict",
                "--json",
                "--store",
                "dummy://",
                "--expr",
                fixture,
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        app, alias, library = json.loads(result.stdout)
        self.assertTrue(app["configuredElsewhere"])
        self.assertEqual(app["owners"], ["editable"])
        self.assertEqual(alias["outputPath"], app["outputPath"])
        self.assertEqual(alias["owners"], ["editable"])
        self.assertFalse(library["configuredElsewhere"])
        self.assertEqual(library["owners"], [])

    def test_local_previews_include_the_public_checkout_but_published_previews_do_not(self):
        (self.path.parent / "flake.nix").write_text("{}")
        before = {
            "canBuild": True,
            "profile": "laptop-b",
            "running": {"system": "/nix/store/old"},
        }
        for published in (False, True):
            with (
                self.subTest(published=published),
                patch.object(backend, "status", return_value=before),
                patch.object(backend, "checkout_profile", return_value=("laptop-b", "")),
                patch.object(backend, "run", return_value=""),
                patch.object(Path, "is_dir", return_value=True),
                patch.object(
                    backend.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess(
                        [], 0, '[{"outputs":{"out":"/nix/store/new"}}]'
                    ),
                ) as process,
            ):
                backend.build(self.root, source=Path("/isolated") if published else None)
            command = process.call_args.args[0]
            self.assertEqual("--override-input" in command, not published)
            self.assertEqual("--no-update-lock-file" in command, published)
            if not published:
                self.assertIn(f"path:{self.path.parent}", command)


if __name__ == "__main__":
    unittest.main()
