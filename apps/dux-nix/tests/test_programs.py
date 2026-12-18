import json
import os
import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

import test_packages
from test_backend import backend


class ProgramTests(unittest.TestCase):
    def setUp(self):
        test_packages.PackageTests.setUp(self)
        self.original = self.original[:-2] + (
            "  programs.ghostty = {\n"
            "    enable = true; # Keep this comment.\n"
            '    settings.theme = "keep-me";\n'
            "  };\n}\n"
        )
        self.path.write_text(self.original)
        self.enterContext(
            patch.object(backend, "status", return_value={"canBuild": True, "profile": "test"})
        )

    def program(self, **overrides):
        text = self.path.read_text()
        enabled = "enable = true;" in text
        offset = text.index("enable = " + str(enabled).lower() + ";")
        return {
            "option": "programs.ghostty.enable",
            "name": "ghostty",
            "mainProgram": "ghostty",
            "enabled": enabled,
            "path": "/nix/store/00000000000000000000000000000000-ghostty",
            "removeAttributes": [],
            "reason": "",
            "position": {
                "file": str(self.path),
                "line": text[:offset].count("\n") + 1,
                "column": offset - text.rfind("\n", 0, offset),
            },
            **overrides,
        }

    def save(self, changes, fingerprint=None):
        return backend.change_packages(
            changes, fingerprint or backend.package_state(self.root)["fingerprint"], self.root
        )

    def test_disable_and_restore_preserve_settings_comments_modes_and_private_files(self):
        os.chmod(self.path, 0o640)
        with (
            patch.object(backend, "program_options", side_effect=lambda *args: [self.program()]),
            patch.object(backend, "check_program_changes") as verify,
            patch.object(backend.subprocess, "run", side_effect=self.commands),
        ):
            disabled = self.save(
                [{"action": "program-disable", "attribute": "programs.ghostty.enable"}]
            )
            self.assertFalse(disabled["programs"]["programs.ghostty.enable"])
            self.assertEqual(
                self.path.read_text(), self.original.replace("enable = true;", "enable = false;")
            )
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o640)
            verify.assert_called_once()
            restored = self.save(
                [{"action": "program-enable", "attribute": "programs.ghostty.enable"}]
            )
        self.assertTrue(restored["programs"]["programs.ghostty.enable"])
        self.assertEqual(self.path.read_text(), self.original)
        self.assertEqual(self.private.read_text(), "private configuration stays unchanged\n")

    def test_module_and_package_changes_are_one_atomic_save_including_duplicate_sources(self):
        self.path.write_text(self.original.replace("beamPackages.erlang", "ghostty"))
        with (
            patch.object(
                backend,
                "program_options",
                return_value=[self.program(removeAttributes=["ghostty"])],
            ),
            patch.object(backend, "check_program_changes"),
            patch.object(
                backend, "package_candidates", return_value=[{"configuredElsewhere": False}]
            ),
            patch.object(backend.subprocess, "run", side_effect=self.commands),
            patch.object(backend.os, "replace", wraps=os.replace) as replace,
        ):
            result = self.save(
                [
                    {"action": "program-disable", "attribute": "programs.ghostty.enable"},
                    {"action": "package-add", "attribute": "hello"},
                ]
            )
        replace.assert_called_once()
        self.assertEqual(result["configured"], ["hello", "ripgrep"])
        self.assertIn("enable = false; # Keep this comment.", self.path.read_text())
        self.assertIn('settings.theme = "keep-me"', self.path.read_text())

    def test_private_overrides_failed_evaluation_and_stale_settings_never_save(self):
        with (
            patch.object(backend, "program_options", return_value=[self.program()]),
            patch.object(backend.subprocess, "run", side_effect=self.commands),
            patch.object(
                backend, "check_program_changes", side_effect=ValueError("Private override")
            ),
        ):
            with self.assertRaisesRegex(ValueError, "Private override"):
                self.save([{"action": "program-disable", "attribute": "programs.ghostty.enable"}])
        self.assertEqual(self.path.read_text(), self.original)
        for records in (
            [],
            [self.program(reason="Custom launcher")],
            [self.program(enabled=False)],
        ):
            with (
                patch.object(backend, "program_options", return_value=records),
                self.assertRaises(ValueError),
            ):
                self.save([{"action": "program-disable", "attribute": "programs.ghostty.enable"}])
        fingerprint = backend.package_state(self.root)["fingerprint"]
        self.path.write_text(self.original + "# Another edit\n")
        with self.assertRaisesRegex(ValueError, "Configuration changed"):
            self.save(
                [{"action": "program-disable", "attribute": "programs.ghostty.enable"}], fingerprint
            )
        self.assertTrue(self.path.read_text().endswith("# Another edit\n"))

    def test_utf8_positions_and_flat_options_edit_only_the_requested_boolean(self):
        text = '{ note = "é"; programs.ghostty.enable = true; unrelated.enable = true; }'
        column = len(text[: text.index("programs.ghostty.enable")].encode("utf-8")) + 1
        program = self.program(position={"line": 1, "column": column})
        start, end = backend.program_value_span(text, program)
        updated = text[:start] + "false" + text[end:]
        self.assertIn("programs.ghostty.enable = false;", updated)
        self.assertIn("unrelated.enable = true;", updated)
        self.assertIn('note = "é"', updated)

    def test_program_option_and_position_validation_reject_unsafe_targets(self):
        for option in (
            "services.ssh.enable",
            "programs.ghostty.package",
            "../private",
            "programs.a.b.enable",
        ):
            with self.subTest(option=option), self.assertRaises(ValueError):
                self.save([{"action": "program-disable", "attribute": option}])
        for position in ({"line": 0, "column": 1}, {"line": 1, "column": 100000}):
            with self.assertRaises(ValueError):
                backend.program_value_span(self.original, self.program(position=position))
        expression = self.original.replace("enable = true;", "enable = lib.mkForce true;")
        with self.assertRaises(ValueError):
            backend.program_value_span(expression, self.program())
        self.assertEqual(self.path.read_text(), self.original)

    def test_terminal_module_discovery_does_not_require_a_desktop_entry(self):
        self.path.write_text(self.original.replace("ghostty", "opencode"))
        value = self.program(
            option="programs.opencode.enable", name="opencode", mainProgram="opencode"
        )
        original_run = backend.run

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                return json.dumps({"path": str(self.path.parent)})
            return original_run(*args, **kwargs)

        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_eval", return_value=[value]),
            patch.object(
                backend,
                "desktop_metadata",
                side_effect=AssertionError("No desktop launcher required"),
            ),
        ):
            result = backend.program_options(self.root, "test")
        self.assertEqual(result[0]["option"], "programs.opencode.enable")
        self.assertEqual(result[0]["reason"], "")

    def test_terminal_module_toggle_preserves_conversation_data_and_private_settings(self):
        self.original = self.original.replace("ghostty", "opencode")
        self.path.write_text(self.original)
        history = self.root / "user-data/opencode/session.json"
        history.parent.mkdir(parents=True)
        history.write_text('{"conversation": "Keep this conversation"}')

        def program(*args):
            return [
                self.program(
                    option="programs.opencode.enable", name="opencode", mainProgram="opencode"
                )
            ]

        with (
            patch.object(backend, "program_options", side_effect=program),
            patch.object(backend, "check_program_changes"),
            patch.object(backend.subprocess, "run", side_effect=self.commands),
        ):
            removed = self.save(
                [{"action": "program-disable", "attribute": "programs.opencode.enable"}]
            )
            self.assertFalse(removed["programs"]["programs.opencode.enable"])
            self.save([{"action": "program-enable", "attribute": "programs.opencode.enable"}])
        self.assertEqual(self.path.read_text(), self.original)
        self.assertEqual(history.read_text(), '{"conversation": "Keep this conversation"}')
        self.assertEqual(self.private.read_text(), "private configuration stays unchanged\n")

    def test_module_owned_cli_tools_are_reachable_in_the_installed_tools_category(self):
        self.path.write_text(self.original.replace("ghostty", "cli-tool"))
        program = self.program(
            option="programs.cli-tool.enable", name="cli-tool", mainProgram="cli-tool"
        )
        index = {
            "packages": [
                test_packages.PackageTests.index_package("cli-tool", configuredElsewhere=True)
            ],
            "programs": [program],
            "selectionFingerprint": backend.package_state(self.root)["fingerprint"],
        }
        with patch.object(
            backend,
            "history_catalog",
            return_value={"cli-tool": {"versions": {"1"}, "paths": set()}},
        ):
            app = backend.package_browser(index, self.root)["packages"][0]
        self.assertEqual(app["editOption"], "programs.cli-tool.enable")
        self.assertTrue(app["installedTool"])
        self.assertFalse(app["installedApp"])
        self.assertEqual(app["category"], "Command-line tools")

    def test_browser_maps_only_fresh_matching_module_packages_and_explains_blocked_integrations(
        self,
    ):
        program = self.program()
        index = {
            "packages": [
                test_packages.PackageTests.index_package("ghostty", configuredElsewhere=True),
                test_packages.PackageTests.index_package(
                    "other.ghostty", pname="ghostty", outputPath="/another-package"
                ),
            ],
            "programs": [program],
            "selectionFingerprint": backend.package_state(self.root)["fingerprint"],
        }
        with patch.object(backend, "history_catalog", return_value={}):
            result = backend.package_browser(index, self.root)
            self.assertEqual(result["packages"][0]["editOption"], "programs.ghostty.enable")
            self.assertNotIn("editOption", result["packages"][1])
            self.assertTrue(result["state"]["programs"]["programs.ghostty.enable"])
            program["reason"] = "Custom launcher"
            app = backend.package_browser(index, self.root)["packages"][0]
            self.assertNotIn("editOption", app)
            self.assertEqual(app["removalReason"], "Custom launcher")
            self.path.write_text(self.original + "# Changed configuration\n")
            result = backend.package_browser(index, self.root)
            self.assertNotIn("editOption", result["packages"][0])
            self.assertEqual(result["state"]["programs"], {})

    def test_discovery_uses_real_source_positions_without_guessing_from_comments(self):
        original_run = backend.run

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                return json.dumps({"path": str(self.path.parent)})
            return original_run(*args, **kwargs)

        value = self.program()
        value.pop("reason")
        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_eval", return_value=[value]) as evaluate,
            patch.object(
                backend, "desktop_metadata", return_value={"desktopId": "ghostty.desktop"}
            ),
        ):
            result = backend.program_options(self.root, "test")
        self.assertEqual(result[0]["reason"], "")
        start, end = backend.program_value_span(self.original, result[0])
        self.assertEqual(self.original[start:end], "true")
        self.assertIn("unsafeGetAttrPos", evaluate.call_args.args[0])
        for name in ("dank-material-shell", "nushell", "ssh", "git"):
            protected = value | {"option": f"programs.{name}.enable"}
            with (
                patch.object(backend, "run", side_effect=commands),
                patch.object(backend, "package_eval", return_value=[protected]),
                patch.object(
                    backend, "desktop_metadata", return_value={"desktopId": "app.desktop"}
                ),
            ):
                self.assertEqual(backend.program_options(self.root, "test", [protected]), [])
        self.path.write_text(self.original + "# config.programs.ghostty.package is referenced\n")
        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_eval", return_value=[value]),
            patch.object(
                backend, "desktop_metadata", return_value={"desktopId": "ghostty.desktop"}
            ),
        ):
            self.assertEqual(backend.program_options(self.root, "test")[0]["reason"], "")

    def test_staged_validation_checks_all_profiles_without_touching_real_configuration(self):
        updated = self.original.replace("enable = true;", "enable = false;")
        for valid, keys in ((True, ["a", "a"]), (False, ["a"]), (True, ["a", "b"])):
            staged_paths = []

            def commands(*args, paths=staged_paths, expected=valid, **kwargs):
                if args[:3] == ("nix", "flake", "metadata"):
                    return json.dumps({"path": str(self.path.parent)})
                self.assertEqual(args[:3], ("nix", "eval", "--json"))
                staged = Path(args[args.index("desktop-input") + 1].removeprefix("path:"))
                paths.append(staged)
                self.assertEqual((staged / "home.nix").read_text(), updated)
                self.assertEqual(self.path.read_text(), self.original)
                self.assertIn(
                    "(profile: check profile hosts.${profile}) (builtins.attrNames hosts)", args[-1]
                )
                self.assertIn("--no-write-lock-file", args)
                return json.dumps({"valid": expected, "roots": []})

            with (
                patch.object(backend, "run", side_effect=commands),
                patch.object(backend, "package_source_key", side_effect=keys),
            ):
                if valid and keys[-1] == "a":
                    backend.check_program_changes(
                        self.root,
                        "test",
                        updated,
                        {"programs.ghostty.enable": self.program()},
                        {"programs.ghostty.enable": False},
                    )
                else:
                    with self.assertRaises(ValueError):
                        backend.check_program_changes(
                            self.root,
                            "test",
                            updated,
                            {"programs.ghostty.enable": self.program()},
                            {"programs.ghostty.enable": False},
                        )
            self.assertTrue(staged_paths)
            self.assertTrue(all(not path.exists() for path in staged_paths))
        self.assertEqual(self.path.read_text(), self.original)

    @unittest.skipUnless(os.environ.get("DUX_NIX_TEST_LIB"), "Needs the pinned Nix library")
    def test_nix_discovery_reports_the_literal_enable_position_and_program_details(self):
        original_run = backend.run

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                return json.dumps({"path": str(self.path.parent)})
            return original_run(*args, **kwargs)

        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_eval", return_value=[]) as evaluate,
        ):
            backend.program_options(self.root, "test")
        expression = evaluate.call_args.args[0]
        fixture = (
            """let
          lib = import @lib@;
          package = name: { type = "derivation"; name = "${name}-1"; version = "1";
            drvPath = "/nix/store/00000000000000000000000000000000-${name}.drv";
            outPath = "/nix/store/00000000000000000000000000000000-${name}";
            meta.mainProgram = name;
          };
          pkgs = { inherit lib; ghostty = package "ghostty"; ripgrep = package "ripgrep";
            beamPackages.erlang = package "erlang";
          };
          raw = import @home@ { inherit pkgs; };
          hosts.test = {
            inherit pkgs;
            config.home-manager.users.fixture_user = raw // {
              programs.ghostty = raw.programs.ghostty // { package = pkgs.ghostty; };
            };
            config.environment.systemPackages = [];
          };
        in (@expression@) hosts""".replace("@lib@", os.environ["DUX_NIX_TEST_LIB"])
            .replace("@home@", str(self.path))
            .replace("@expression@", expression)
        )
        command = [
            "nix-instantiate",
            "--eval",
            "--strict",
            "--json",
            "--store",
            "dummy://",
            "--expr",
            fixture,
        ]
        evaluated = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(evaluated.returncode, 0, evaluated.stderr)
        program = json.loads(evaluated.stdout)[0]
        self.assertEqual(program["option"], "programs.ghostty.enable")
        self.assertEqual(program["position"], self.program()["position"])
        start, end = backend.program_value_span(self.original, program)
        self.assertEqual(self.original[start:end], "true")
        mixed = fixture.replace(
            "in (" + expression + ") hosts",
            "in ("
            + expression
            + """)
          (hosts // { other = hosts.test // { config = hosts.test.config // {
            home-manager.users.fixture_user = raw // {
              programs.ghostty = { enable = false; package = pkgs.ghostty; };
            };
          }; }; })""",
        )
        protected = subprocess.run(
            command[:-1] + [mixed], capture_output=True, text=True, check=False
        )
        self.assertEqual(protected.returncode, 0, protected.stderr)
        self.assertEqual(json.loads(protected.stdout), [])
        self.path.write_text(self.original.replace("enable = true;", "enable = false;"))
        disabled = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertEqual(disabled.returncode, 0, disabled.stderr)
        disabled_program = json.loads(disabled.stdout)[0]
        self.assertTrue(disabled_program["unavailable"])
        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_eval", return_value=[disabled_program]),
            patch.object(backend, "desktop_metadata", return_value={}),
        ):
            restorable = backend.program_options(self.root, "test", [program | {"reason": ""}])
        self.assertFalse(restorable[0]["enabled"])
        self.assertEqual(restorable[0]["name"], "ghostty")
        with patch.object(backend, "package_eval", return_value=[]) as evaluate:
            backend.package_candidates(
                ["programs.ghostty.enable"], self.root, details=True, technical=True, program=True
            )
        fixture = fixture.replace(expression, evaluate.call_args.args[0])
        details = subprocess.run(
            command[:-1] + [fixture], capture_output=True, text=True, check=False
        )
        self.assertEqual(details.returncode, 0, details.stderr)
        self.assertIn("ghostty.drv", json.loads(details.stdout)[0]["temporaryCommand"])

    @unittest.skipUnless(os.environ.get("DUX_NIX_TEST_LIB"), "Needs the pinned Nix library")
    def test_nix_staging_rejects_private_retained_packages_on_any_profile(self):
        captured = []

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                return json.dumps({"path": str(self.path.parent)})
            captured.append(args[-1])
            return '{"valid": true, "roots": []}'

        option = "programs.ghostty.enable"
        program = self.program(paths={"one": "/first-output", "two": "/second-output"})
        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_source_key", return_value="a"),
        ):
            backend.check_program_changes(
                self.root, "one", self.original, {option: program}, {option: False}
            )
        expression = captured[0]
        fixture = """let
          host = enabled: paths: {
            pkgs.lib = import @lib@;
            config.home-manager.users.fixture_user = {
              programs.ghostty = { enable = enabled;
                package = throw "Disabled package must stay lazy"; };
              home.packages = paths;
              home.file = {};
            };
            config.environment.systemPackages = [];
          };
          hosts = { one = host false []; two = host @enabled@ @paths@; };
        in (@expression@) hosts""".replace("@expression@", expression).replace(
            "@lib@", os.environ["DUX_NIX_TEST_LIB"]
        )
        for enabled, paths, expected in (
            ("false", "[]", True),
            ("true", "[]", False),
            ("false", '["/second-output"]', False),
        ):
            value = fixture.replace("@enabled@", enabled).replace("@paths@", paths)
            evaluated = subprocess.run(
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
            self.assertEqual(evaluated.returncode, 0, evaluated.stderr)
            self.assertEqual(json.loads(evaluated.stdout)["valid"], expected)

    def test_related_files_are_linked_by_dependency_not_application_names(self):
        graph = {
            "launcher.drv": {"wrapper.drv"},
            "wrapper.drv": {"app.drv"},
            "unrelated.drv": set(),
        }
        file = {
            "group": "xdg.dataFile",
            "name": "applications/example.desktop",
            "roots": ["/nix/store/launcher.drv"],
            "enablePosition": None,
        }
        program = self.program(
            derivations={"test": "/nix/store/app.drv"}, configArgument=True, files=[file]
        )
        with patch.object(backend, "derivation_graph", return_value=graph):
            backend.link_program_files([program], self.original)
        rule = program["integrations"][0]["rule"]
        self.assertIn(
            'xdg.dataFile."applications/example.desktop".enable = config.programs.ghostty.enable;',
            rule,
        )
        self.assertEqual(program["reason"], "")
        with (
            patch.object(backend, "program_options", return_value=[program]),
            patch.object(backend, "check_program_changes") as verify,
            patch.object(backend.subprocess, "run", side_effect=self.commands),
        ):
            self.save([{"action": "program-disable", "attribute": program["option"]}])
        self.assertIn(rule, self.path.read_text())
        self.assertEqual(self.path.read_text().count(rule), 1)
        self.assertIn(rule, verify.call_args.args[2])
        self.assertIn('settings.theme = "keep-me"', self.path.read_text())
        file["enablePosition"] = {"line": 1, "column": 1}
        with patch.object(backend, "derivation_graph", return_value=graph):
            backend.link_program_files([program], self.path.read_text())
        self.assertEqual(program["reason"], "")
        with patch.object(backend, "derivation_graph", return_value=graph):
            backend.link_program_files([program], self.original)
        self.assertTrue(program["reason"])

    def test_derivation_graph_supports_both_nix_formats_and_cycles(self):
        for data in (
            {"/nix/store/launcher.drv": {"inputDrvs": {"/nix/store/app.drv": []}}},
            {"derivations": {"launcher.drv": {"inputs": {"drvs": {"app.drv": {}}}}}, "version": 4},
        ):
            with patch.object(backend, "run", return_value=json.dumps(data)):
                graph = backend.derivation_graph(["/nix/store/launcher.drv"])
            self.assertTrue(
                backend.depends_on(graph, ["/nix/store/launcher.drv"], ["/nix/store/app.drv"])
            )
        self.assertFalse(backend.depends_on({"a": {"b"}, "b": {"a"}}, ["a"], ["c"]))

    def test_package_list_removal_also_links_its_launcher_and_reinstall_keeps_the_link(self):
        (self.path.parent / "flake.nix").write_text("{}")
        file = {
            "group": "xdg.dataFile",
            "name": "applications/example.desktop",
            "roots": ["/nix/store/launcher.drv"],
            "enablePosition": None,
        }
        choice = {
            "attribute": "ripgrep",
            "path": "/nix/store/app",
            "paths": {"test": "/nix/store/app"},
            "derivations": {"test": "/nix/store/app.drv"},
            "configArgument": True,
            "files": [file],
        }
        with (
            patch.object(backend, "program_options", return_value=[]),
            patch.object(backend, "package_source_key", return_value="a"),
            patch.object(backend, "package_selections", return_value=[choice]),
            patch.object(backend, "derivation_graph", return_value={"launcher.drv": {"app.drv"}}),
            patch.object(backend, "check_program_changes") as verify,
            patch.object(
                backend, "package_candidates", return_value=[{"configuredElsewhere": False}]
            ),
            patch.object(backend.subprocess, "run", side_effect=self.commands),
        ):
            self.save([{"action": "package-remove", "attribute": "ripgrep"}])
            rule = choice["integrations"][0]["rule"]
            self.assertIn("with pkgs; ripgrep", rule)
            self.assertIn(rule, self.path.read_text())
            self.assertEqual(verify.call_args.args[-1], {"ripgrep": False})
            self.save([{"action": "package-add", "attribute": "ripgrep"}])
        self.assertIn("ripgrep", backend.package_state(self.root)["configured"])
        self.assertEqual(self.path.read_text().count(rule), 1)

    def test_source_changes_during_discovery_also_reject_the_atomic_save(self):
        (self.path.parent / "flake.nix").write_text("{}")
        with (
            patch.object(backend, "program_options", return_value=[self.program()]),
            patch.object(backend, "package_selections", return_value=[]),
            patch.object(backend, "package_source_key", side_effect=["before", "after"]),
            patch.object(backend, "check_program_changes"),
            patch.object(backend.subprocess, "run", side_effect=self.commands),
            self.assertRaisesRegex(ValueError, "Configuration changed during verification"),
        ):
            self.save([{"action": "program-disable", "attribute": "programs.ghostty.enable"}])
        self.assertEqual(self.path.read_text(), self.original)

    def test_build_tools_do_not_own_an_apps_launcher_or_generated_files(self):
        launcher = {
            "group": "xdg.dataFile",
            "name": "applications/example.desktop",
            "roots": ["/nix/store/launcher.drv"],
            "enablePosition": None,
        }
        extension = launcher | {"name": "extensions/example", "roots": ["/nix/store/extension.drv"]}
        app = self.program(
            derivations={"test": "/nix/store/app.drv"},
            configArgument=True,
            files=[launcher, extension],
        )
        compiler = self.program(
            option="programs.go.enable",
            derivations={"test": "/nix/store/go.drv"},
            configArgument=True,
            files=[launcher, extension],
        )
        graph = {"launcher.drv": {"app.drv"}, "app.drv": {"go.drv"}, "extension.drv": {"go.drv"}}
        with patch.object(backend, "derivation_graph", return_value=graph):
            backend.link_program_files([app, compiler], self.original)
        self.assertEqual(len(app["integrations"]), 1)
        self.assertEqual(compiler["integrations"], [])

    def test_file_associations_are_filtered_reversibly_without_losing_comments_or_fallbacks(self):
        text = self.original.replace(
            "}\n",
            '  xdg.mimeApps.defaultApplications."text/plain" = [\n'
            '    "example.desktop" # Keep this comment.\n'
            '    "fallback.desktop"\n  ];\n}\n',
        )
        offset = text.index("xdg.mimeApps.defaultApplications.")
        association = {
            "group": "xdg.mimeApps.defaultApplications",
            "name": "text/plain",
            "values": ["example.desktop", "fallback.desktop"],
            "position": {"line": text[:offset].count("\n") + 1, "column": 3},
        }
        file = {
            "group": "xdg.dataFile",
            "name": "applications/example.desktop",
            "roots": ["/nix/store/app.drv"],
            "enablePosition": None,
        }
        program = self.program(
            derivations={"test": "/nix/store/app.drv"},
            configArgument=True,
            files=[file],
            associations=[association],
        )
        with patch.object(backend, "derivation_graph", return_value={}):
            backend.link_program_files([program], text)
        entry = program["mimeFilters"][0]
        start, end, prefix = backend.mime_filter_edit(text, entry)
        updated = text[:start] + prefix + text[end:]
        self.assertIn("config.programs.ghostty.enable", updated)
        self.assertIn('"fallback.desktop"', updated)
        self.assertIn("# Keep this comment.", updated)
        self.assertEqual(backend.mime_filter_edit(updated, entry)[2], "")
        complex_text = text[:start] + "customExpression" + text[end:]
        with self.assertRaises(ValueError):
            backend.mime_filter_edit(complex_text, entry)

    def test_staged_validation_rejects_an_indirect_retained_app(self):
        original_run = backend.run

        def commands(*args, **kwargs):
            if args[:3] == ("nix", "flake", "metadata"):
                return json.dumps({"path": str(self.path.parent)})
            if args[:3] == ("nix", "eval", "--json"):
                return json.dumps({"valid": True, "roots": ["/nix/store/private-launcher.drv"]})
            return original_run(*args, **kwargs)

        program = self.program(derivations={"test": "/nix/store/app.drv"})
        with (
            patch.object(backend, "run", side_effect=commands),
            patch.object(backend, "package_source_key", return_value="a"),
            patch.object(
                backend, "derivation_graph", return_value={"private-launcher.drv": {"app.drv"}}
            ),
            self.assertRaisesRegex(ValueError, "still needs this app"),
        ):
            backend.check_program_changes(
                self.root,
                "test",
                self.original,
                {program["option"]: program},
                {program["option"]: False},
            )
        self.assertEqual(self.path.read_text(), self.original)
