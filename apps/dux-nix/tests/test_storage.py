import fcntl
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

import storage


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)

    def test_real_scan_is_read_only_and_does_not_follow_symlinks(self):
        root = self.home / "work"
        root.mkdir()
        nested = root / "folder\nwith\ttabs"
        nested.mkdir()
        source = nested / "source"
        source.write_bytes(b"not disposable" * 1024)
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "large").write_bytes(b"x" * 32768)
        (root / "linked").symlink_to(outside, target_is_directory=True)
        (root / "hard-link").hardlink_to(source)
        sizes, warning = storage.measure([root], 3)
        self.assertEqual(warning, "")
        self.assertIn(str(nested), sizes)
        self.assertNotIn(str(root / "linked"), sizes)
        self.assertEqual(source.read_bytes(), b"not disposable" * 1024)
        self.assertLess(sizes[str(root)], 32768)

    def test_permission_errors_keep_partial_results_and_are_visible(self):
        error = subprocess.CalledProcessError(
            1, "du", output="4096\t/home/example\0", stderr="Permission denied"
        )
        with patch.object(storage, "run", side_effect=error):
            sizes, warning = storage.measure([Path("/home/example")], 3)
        self.assertEqual(sizes, {"/home/example": 4096})
        self.assertIn("Permission denied", warning)
        with patch.object(storage, "run", side_effect=subprocess.TimeoutExpired("du", 240)):
            self.assertEqual(storage.measure([self.home], 3)[0], {})

    def test_breakdown_is_nested_sorted_and_keeps_parent_totals(self):
        sizes = {str(self.home): 100000}
        sizes.update({str(self.home / f"child-{i}"): i * 100 for i in range(25)})
        trees = storage.folder_tree(sizes, [self.home], self.home)
        self.assertEqual(len(trees), 1)
        tree = trees[0]
        self.assertEqual(tree["bytes"], 100000)
        self.assertEqual(tree["hiddenChildren"], 5)
        self.assertEqual(len(tree["children"]), 20)
        self.assertEqual(tree["children"][0]["bytes"], 2400)
        self.assertEqual(tree["children"][-1]["bytes"], 500)

    def test_scan_only_measures_and_queries_local_container_usage(self):
        def measure(paths, depth):
            return {str(path): 4096 for path in paths}, "Some folders are unreadable"

        with (
            patch.object(storage, "measure", side_effect=measure),
            patch.object(storage, "podman_usage", return_value={"rows": []}),
            patch.object(storage, "earthly_builders", return_value=[]),
            patch.object(storage.shutil, "which", return_value="/tool"),
            patch.object(storage, "plan") as plan,
        ):
            result = storage.scan(self.home)
        self.assertEqual(len(result["folders"]), 4)
        self.assertEqual(len(result["warnings"]), 2)
        self.assertEqual(len(result["actions"]), 5)
        self.assertFalse(result["actions"][-1]["available"])
        self.assertIn("No verified running", result["actions"][-1]["unavailableReason"])
        self.assertGreater(result["disk"]["total"], 0)
        plan.assert_not_called()

    def test_container_estimates_are_separate_and_force_local_mode(self):
        with (
            patch.object(storage.shutil, "which", return_value="/podman"),
            patch.object(
                storage,
                "run",
                return_value=json.dumps([{"Type": "Images", "RawSize": 100, "RawReclaimable": 80}]),
            ) as run,
        ):
            usage = storage.podman_usage()
        self.assertEqual(usage["rows"][0]["reclaimable"], 80)
        self.assertEqual(run.call_args.args[1], "--remote=false")
        for bad in ("invalid json", "{}", '[{"Type":"Images"}]'):
            with (
                self.subTest(bad=bad),
                patch.object(storage.shutil, "which", return_value="/podman"),
                patch.object(storage, "run", return_value=bad),
            ):
                self.assertIn("error", storage.podman_usage())

    def test_native_plans_never_delete_generations_containers_or_volumes(self):
        expected = {
            "nix-gc": ["/tools/nix", "--store", "daemon", "store", "gc"],
            "podman-images": [
                "/tools/podman",
                "--remote=false",
                "image",
                "prune",
                "--all",
                "--force",
            ],
            "npm-cache": [
                "/tools/npm",
                "cache",
                "clean",
                "--force",
                "--cache",
                str(self.home / ".npm"),
            ],
        }
        with (
            patch.object(storage.Path, "home", return_value=self.home),
            patch.object(storage.shutil, "which", side_effect=lambda name: "/tools/" + name),
            patch.object(storage, "run", return_value="") as run,
        ):
            for action, command in expected.items():
                with self.subTest(action=action):
                    preview = storage.plan(action)
                    self.assertEqual(preview["command"], command)
                    self.assertEqual(len(preview["token"]), 64)
            run.assert_not_called()

    def test_go_preview_only_queries_its_cache_and_refuses_unexpected_paths(self):
        expected = self.home / ".cache/go-build"
        with (
            patch.object(storage.Path, "home", return_value=self.home),
            patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.home / ".cache")}),
            patch.object(storage.shutil, "which", return_value="/tools/go"),
            patch.object(storage, "run", return_value=str(expected)) as run,
        ):
            self.assertEqual(storage.plan("go-cache")["command"], ["/tools/go", "clean", "-cache"])
            run.assert_called_once_with("/tools/go", "env", "GOCACHE")
            for path in ("off", str(self.home), "/", str(self.home / "project")):
                run.return_value = path
                with self.subTest(path=path), self.assertRaises(ValueError):
                    storage.plan("go-cache")

    def test_symlinked_cache_and_parent_are_never_cleaned(self):
        target = self.home / "project"
        target.mkdir()
        for cache in (self.home / ".npm", self.home / ".cache"):
            cache.symlink_to(target, target_is_directory=True)
            with self.subTest(cache=cache), self.assertRaisesRegex(ValueError, "symlinked"):
                storage.cache_path(cache / "child", self.home)
        for path in (self.home, Path("/"), Path("relative")):
            with self.subTest(path=path), self.assertRaises(ValueError):
                storage.cache_path(path, self.home)

    def test_changing_the_go_cache_invalidates_the_confirmation(self):
        first = self.home / ".cache"
        second = self.home / "another-cache"
        with (
            patch.object(storage.Path, "home", return_value=self.home),
            patch.object(storage.shutil, "which", return_value="/tools/go"),
            patch.dict(os.environ, {"XDG_CACHE_HOME": str(first)}),
            patch.object(storage, "run", return_value=str(first / "go-build")) as run,
        ):
            token = storage.plan("go-cache")["token"]
            run.return_value = str(second / "go-build")
            with patch.dict(os.environ, {"XDG_CACHE_HOME": str(second)}):
                with self.assertRaisesRegex(ValueError, "changed"):
                    storage.clean("go-cache", token)
            self.assertTrue(all(call.args[1:] == ("env", "GOCACHE") for call in run.call_args_list))

    def test_invalid_missing_and_changed_confirmation_cannot_clean(self):
        with (
            patch.object(storage.shutil, "which", return_value="/tools/nix"),
            patch.object(storage, "run") as run,
        ):
            for action in ("../project", "rm -rf /", "earthly-prune", "podman-volumes"):
                with self.subTest(action=action), self.assertRaises(ValueError):
                    storage.plan(action)
            for token in (None, "", "incorrect"):
                with self.subTest(token=token), self.assertRaisesRegex(ValueError, "confirm"):
                    storage.clean("nix-gc", token)
            token = storage.plan("nix-gc")["token"]
            with patch.object(storage.shutil, "which", return_value="/different/nix"):
                with self.assertRaisesRegex(ValueError, "changed"):
                    storage.clean("nix-gc", token)
            run.assert_not_called()
        with patch.object(storage.shutil, "which", return_value=None):
            self.assertIn("error", storage.podman_usage())
            with self.assertRaisesRegex(ValueError, "not available"):
                storage.plan("nix-gc")

    def test_confirmed_cleanup_executes_only_the_fixed_command(self):
        with (
            patch.object(storage.shutil, "which", return_value="/tools/nix"),
            patch.object(
                storage.subprocess,
                "run",
                return_value=subprocess.CompletedProcess(
                    [], 0, "freed cache", "\nNative tool statistics"
                ),
            ) as run,
        ):
            token = storage.plan("nix-gc")["token"]
            self.assertEqual(
                storage.clean("nix-gc", token),
                {"cleaned": "nix-gc", "output": "freed cache\nNative tool statistics"},
            )
            self.assertEqual(
                run.call_args.args[0], ["/tools/nix", "--store", "daemon", "store", "gc"]
            )
            self.assertTrue(run.call_args.kwargs["check"])
            self.assertEqual(run.call_args.kwargs["timeout"], 1800)

    def test_cli_preview_confirmation_and_failure_with_a_fake_native_tool(self):
        tool = self.home / "nix"
        log = self.home / "called"
        tool.write_text(
            f"#!{sys.executable}\nimport pathlib, sys\n"
            f"pathlib.Path({str(log)!r}).write_text(' '.join(sys.argv[1:]))\n"
            "print('fake cleanup output')\n"
            "print('fake failure detail', file=sys.stderr)\n"
            "sys.exit(1 if pathlib.Path(__file__).with_name('fail').exists() else 0)\n"
        )
        tool.chmod(0o700)
        helper = [sys.executable, str(Path(storage.__file__))]
        environment = {**os.environ, "PATH": str(self.home)}

        def cli(*args):
            return subprocess.run(  # noqa: S603 - fixture helper and fixed test arguments
                helper + list(args), env=environment, text=True, capture_output=True, check=False
            )

        preview = cli("preview", "nix-gc")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        token = json.loads(preview.stdout)["plan"]["token"]
        self.assertFalse(log.exists())
        rejected = cli("clean", "nix-gc", "wrong-token")
        self.assertEqual(rejected.returncode, 1)
        self.assertFalse(log.exists())
        cleaned = cli("clean", "nix-gc", token)
        self.assertEqual(cleaned.returncode, 0, cleaned.stderr)
        self.assertEqual(log.read_text(), "--store daemon store gc")
        self.assertIn("fake cleanup output", json.loads(cleaned.stdout)["output"])
        (self.home / "fail").touch()
        failed = cli("clean", "nix-gc", token)
        self.assertEqual(failed.returncode, 1)
        self.assertIn("Some entries may already have been removed", failed.stdout)
        self.assertIn("fake failure detail", failed.stdout)

    def recent_list(self):
        path = self.home / "recently-used.xbel"
        path.write_text('<xbel version="1.0"><bookmark href="file:///private/report"/></xbel>')
        self.enterContext(patch.object(storage.Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, {"XDG_DATA_HOME": str(self.home)}))
        return path

    def test_privacy_preview_is_read_only_and_confirm_only_clears_the_recent_list(self):
        path = self.recent_list()
        personal = self.home / "report"
        personal.write_text("Keep this file")
        original = path.read_bytes()
        preview = storage.plan("recent-files")
        self.assertEqual(preview["entries"], 1)
        self.assertNotIn("file:///private", json.dumps(preview))
        self.assertEqual(path.read_bytes(), original)
        self.assertTrue(storage.privacy_scan()["actions"][0]["available"])
        for token in (None, "", "incorrect"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                storage.clean("recent-files", token)
            self.assertEqual(path.read_bytes(), original)
        result = storage.clean("recent-files", preview["token"])
        self.assertEqual(result["cleaned"], "recent-files")
        self.assertEqual(
            path.read_bytes(), b'<?xml version="1.0" encoding="UTF-8"?>\n<xbel version="1.0"/>\n'
        )
        self.assertEqual(storage.plan("recent-files")["entries"], 0)
        self.assertEqual(personal.read_text(), "Keep this file")
        self.assertFalse(storage.privacy_scan()["actions"][0]["available"])

    def test_recent_file_changes_or_replacement_invalidate_confirmation(self):
        path = self.recent_list()
        token = storage.plan("recent-files")["token"]
        path.write_text('<xbel><bookmark href="file:///new"/></xbel>')
        with self.assertRaisesRegex(ValueError, "changed"):
            storage.clean("recent-files", token)
        token = storage.plan("recent-files")["token"]
        replacement = self.home / "replacement"
        replacement.write_bytes(path.read_bytes())
        replacement.replace(path)
        with self.assertRaisesRegex(ValueError, "changed"):
            storage.clean("recent-files", token)
        self.assertIn(b"new", path.read_bytes())

    def test_privacy_refuses_links_outside_home_invalid_xml_and_locked_files(self):
        path = self.recent_list()
        original = path.read_bytes()
        with path.open("rb") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                storage.plan("recent-files")
        for content in ("<not-xbel/>", "<broken", "<!DOCTYPE xbel><xbel/>"):
            path.write_text(content)
            self.assertFalse(storage.privacy_scan()["actions"][0]["available"])
            with self.assertRaises((ValueError, ElementTree.ParseError)):
                storage.plan("recent-files")
        path.write_bytes(original)
        other = self.home / "other"
        path.rename(other)
        path.symlink_to(other)
        with self.assertRaisesRegex(ValueError, "symlinked"):
            storage.plan("recent-files")
        path.unlink()
        path.hardlink_to(other)
        with self.assertRaisesRegex(ValueError, "hard links"):
            storage.plan("recent-files")
        with patch.dict(os.environ, {"XDG_DATA_HOME": "/outside-home"}):
            with self.assertRaises(ValueError):
                storage.plan("recent-files")
        self.assertEqual(other.read_bytes(), original)
        path.unlink()
        self.assertFalse(storage.privacy_scan()["actions"][0]["available"])

    def test_cache_size_preview_is_not_a_promise_of_recovered_space(self):
        path = self.home / ".npm"
        path.mkdir()
        with (
            patch.object(storage.Path, "home", return_value=self.home),
            patch.object(storage.shutil, "which", return_value="/tools/npm"),
            patch.object(storage, "measure", return_value=({str(path): 4096}, "")) as measure,
        ):
            self.assertEqual(storage.plan("npm-cache")["bytes"], 4096)
            measure.return_value = ({str(path): 2048}, "Partial result")
            self.assertIsNone(storage.plan("npm-cache")["bytes"])

    def earthly_builder(self, identifier="a" * 64, tcp=False, tls=False):
        return {
            "id": identifier,
            "name": "earthly-buildkitd",
            "image": "docker.io/earthbuild/buildkitd:v0.8.18",
            "imageId": "sha256:" + "b" * 64,
            "started": "2026-12-18T12:00:00Z",
            "running": True,
            "network": "bridge",
            "marker": "1234abcdef",
            "tcp": tcp,
            "tls": tls,
            "mounts": [
                {"Destination": "/tmp/earthbuild", "Type": "volume", "Name": "earthly-cache"}  # noqa: S108 - container metadata only
            ],
        }

    def test_earthly_discovery_is_metadata_only_and_rejects_unverified_builders(self):
        builder = self.earthly_builder()
        for overrides, expected in (
            ({}, 1),
            ({"image": "example.test/not-earthly:latest"}, 0),
            ({"marker": ""}, 0),
            ({"running": False}, 0),
            ({"tcp": True, "network": "host"}, 0),
            ({"mounts": [{"Destination": "/run", "Type": "bind"}]}, 0),
            ({"mounts": [{"Destination": "/var/run", "Type": "bind"}]}, 0),
        ):
            value = {**builder, **overrides}
            with (
                self.subTest(overrides=overrides),
                patch.object(storage.shutil, "which", return_value="/tools/podman"),
                patch.object(storage, "run", side_effect=[builder["id"], json.dumps(value)]) as run,
            ):
                self.assertEqual(len(storage.earthly_builders()), expected)
                self.assertTrue(
                    all(call.args[1] == "--remote=false" for call in run.call_args_list)
                )
                self.assertFalse(any("exec" in call.args for call in run.call_args_list))

    def test_earthly_inspection_failures_are_visible_without_hiding_other_cleanup(self):
        with (
            patch.object(storage, "measure", return_value=({}, "")),
            patch.object(storage, "podman_usage", return_value={"rows": []}),
            patch.object(storage, "earthly_builders", side_effect=ValueError("Malformed metadata")),
        ):
            result = storage.scan(self.home)
        earthly = next(action for action in result["actions"] if action["id"] == "earthly-cache")
        self.assertFalse(earthly["available"])
        self.assertIn("Malformed metadata", earthly["unavailableReason"])
        self.assertTrue(any(action["id"] == "nix-gc" for action in result["actions"]))

    def test_earthly_refuses_missing_tools_invalid_ids_and_malformed_metadata(self):
        with patch.object(storage.shutil, "which", return_value=None):
            with self.assertRaisesRegex(ValueError, "unavailable"):
                storage.earthly_builders()
        builder = self.earthly_builder()
        for value in (
            [],
            {**builder, "tcp": "false"},
            {**builder, "mounts": [None]},
            {**builder, "name": None},
            {**builder, "id": "b" * 64},
        ):
            with (
                self.subTest(value=value),
                patch.object(storage.shutil, "which", return_value="/tools/podman"),
                patch.object(storage, "run", side_effect=[builder["id"], json.dumps(value)]),
            ):
                if isinstance(value, dict) and value.get("id") == "b" * 64:
                    self.assertEqual(storage.earthly_builders(), [])
                else:
                    with self.assertRaises(ValueError):
                        storage.earthly_builders()
        with (
            patch.object(storage.shutil, "which", return_value="/tools/podman"),
            patch.object(storage, "run", return_value="--all"),
        ):
            with self.assertRaisesRegex(ValueError, "identity"):
                storage.earthly_builders()

    def test_earthly_cli_with_fake_podman_only_prunes_after_matching_confirmation(self):
        builder = self.earthly_builder(tcp=True, tls=True)
        metadata = self.home / "builder.json"
        metadata.write_text(json.dumps(builder))
        log = self.home / "calls.jsonl"
        tool = self.home / "podman"
        tool.write_text(
            f"#!{sys.executable}\nimport json, pathlib, sys\n"
            f"builder = json.loads(pathlib.Path({str(metadata)!r}).read_text())\n"
            "args = sys.argv[1:]\n"
            f"with pathlib.Path({str(log)!r}).open('a') as log:\n"
            "    log.write(json.dumps(args) + '\\n')\n"
            "assert args[0] == '--remote=false'\n"
            "if args[1] == 'ps': print(builder['id'])\n"
            "elif args[1] == 'inspect': print(json.dumps(builder))\n"
            "else:\n"
            "    assert args[1] == 'exec' and builder['id'] in args\n"
            "    assert '/usr/bin/buildctl' in args and 'tcp://127.0.0.1:8372' in args\n"
            "    assert args[-2:] in (['debug', 'info'], ['prune', '--all'])\n"
            "    print('Fake BuildKit output')\n"
            "    fail = pathlib.Path(__file__).with_name('fail').exists()\n"
            "    if args[-2:] == ['prune', '--all'] and fail:\n"
            "        sys.exit('Fake prune failure')\n"
        )
        tool.chmod(0o700)
        environment = {
            **os.environ,
            "PATH": str(self.home),
            "EARTHLY_BUILDKIT_HOST": "tcp://remote.example:8372",
        }
        action = "earthly-cache:" + builder["id"]

        def cli(*args):
            result = subprocess.run(  # noqa: S603 - fixture helper and fixed test arguments
                [sys.executable, storage.__file__, *args],
                env=environment,
                text=True,
                capture_output=True,
                check=False,
            )
            return result.returncode, json.loads(result.stdout)

        def prunes():
            return [
                json.loads(line)
                for line in log.read_text().splitlines()
                if json.loads(line)[-2:] == ["prune", "--all"]
            ]

        code, result = cli("preview", action)
        self.assertEqual(code, 0, result)
        token = result["plan"]["token"]
        self.assertEqual(prunes(), [])
        self.assertEqual(cli("clean", action, "incorrect")[0], 1)
        metadata.write_text(json.dumps({**builder, "started": "a different start time"}))
        self.assertEqual(cli("clean", action, token)[0], 1)
        self.assertEqual(prunes(), [])
        metadata.write_text(json.dumps(builder))
        code, result = cli("clean", action, token)
        self.assertEqual(code, 0, result)
        self.assertEqual(result["cleaned"], action)
        self.assertEqual(len(prunes()), 1)
        (self.home / "fail").touch()
        code, result = cli("clean", action, token)
        self.assertEqual(code, 1)
        self.assertIn("Some entries may already have been removed", result["error"])
        self.assertIn("Fake prune failure", result["error"])

    def test_earthly_preview_pins_local_container_and_never_uses_earthly_config(self):
        builder = self.earthly_builder()
        with (
            patch.object(storage.shutil, "which", return_value="/tools/podman"),
            patch.object(storage, "earthly_builders", return_value=[builder]),
            patch.object(storage, "run", return_value="BuildKit local version") as run,
            patch.dict(
                os.environ,
                {
                    "EARTHLY_BUILDKIT_HOST": "tcp://remote.example:8372",
                    "CONTAINER_HOST": "ssh://remote.example",
                },
            ),
        ):
            preview = storage.plan("earthly-cache:" + builder["id"])
        self.assertEqual(preview["command"][:3], ["/tools/podman", "--remote=false", "exec"])
        self.assertIn(builder["id"], preview["command"])
        self.assertEqual(
            preview["command"][-4:],
            ["--addr", "unix:///run/buildkit/buildkitd.sock", "prune", "--all"],
        )
        self.assertIn("NO_PROXY=*", preview["command"])
        self.assertNotIn("remote.example", json.dumps(preview))
        self.assertFalse(
            any(flag in preview["command"] for flag in ("--reset", "run", "start", "restart", "rm"))
        )
        self.assertEqual(run.call_args.args[-2:], ("debug", "info"))
        self.assertIsNone(preview["bytes"])

    def test_earthly_tcp_uses_container_loopback_and_verified_tls_without_host_keys(self):
        builder = self.earthly_builder(tcp=True, tls=True)
        with (
            patch.object(storage.shutil, "which", return_value="/tools/podman"),
            patch.object(storage, "earthly_builders", return_value=[builder]),
            patch.object(storage, "run", return_value="local TLS builder"),
        ):
            preview = storage.plan("earthly-cache")
        self.assertIn("tcp://127.0.0.1:8372", preview["command"])
        for flag, value in (
            ("--tlscacert", "/etc/ca.pem"),
            ("--tlscert", "/etc/cert.pem"),
            ("--tlskey", "/etc/key.pem"),
            ("--tlsservername", "127.0.0.1"),
        ):
            self.assertEqual(preview["command"][preview["command"].index(flag) + 1], value)
        self.assertNotIn("--tls-skip-verify", preview["command"])

    def test_changed_earthly_builder_or_missing_confirmation_never_prunes(self):
        builder = self.earthly_builder()
        with (
            patch.object(storage.shutil, "which", return_value="/tools/podman"),
            patch.object(storage, "earthly_builders", return_value=[builder]) as builders,
            patch.object(storage, "run", return_value="local"),
            patch.object(storage.subprocess, "run") as execute,
        ):
            token = storage.plan("earthly-cache")["token"]
            for value in (None, "", "incorrect"):
                with self.assertRaises(ValueError):
                    storage.clean("earthly-cache", value)
            builders.return_value = [{**builder, "started": "2026-12-18T13:00:00Z"}]
            with self.assertRaisesRegex(ValueError, "changed"):
                storage.clean("earthly-cache", token)
            builders.return_value = []
            with self.assertRaisesRegex(ValueError, "not running"):
                storage.clean("earthly-cache", token)
            execute.assert_not_called()

    def test_confirmed_earthly_cleanup_only_prunes_the_reviewed_builders_cache(self):
        builder = self.earthly_builder()
        with (
            patch.object(storage.shutil, "which", return_value="/tools/podman"),
            patch.object(storage, "earthly_builders", return_value=[builder]),
            patch.object(storage, "run", return_value="local"),
            patch.object(
                storage.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, "Freed cache", ""),
            ) as execute,
        ):
            preview = storage.plan("earthly-cache")
            result = storage.clean("earthly-cache", preview["token"])
        self.assertEqual(result["cleaned"], "earthly-cache")
        self.assertEqual(execute.call_args.args[0], preview["command"])
        self.assertEqual(execute.call_args.args[0][-2:], ["prune", "--all"])

    def test_each_local_earthly_builder_has_an_independent_review_action(self):
        builders = [
            self.earthly_builder(),
            {**self.earthly_builder("c" * 64), "name": "second-builder"},
        ]
        with (
            patch.object(storage, "measure", return_value=({}, "")),
            patch.object(storage, "podman_usage", return_value={"rows": []}),
            patch.object(storage, "earthly_builders", return_value=builders),
            patch.object(storage.shutil, "which", return_value="/tools/podman"),
            patch.object(storage, "run", return_value="local"),
        ):
            report = storage.scan(self.home)
            actions = [
                item for item in report["actions"] if item["id"].startswith("earthly-cache:")
            ]
            self.assertEqual(len(actions), 2)
            preview = storage.plan(actions[1]["id"])
            self.assertIn(builders[1]["id"], preview["command"])
            self.assertNotIn(builders[0]["id"], preview["command"])


if __name__ == "__main__":
    unittest.main()
