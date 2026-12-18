import contextlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("backend", Path(__file__).parents[1] / "backend.py")
backend = importlib.util.module_from_spec(spec)
with patch.dict(os.environ, {"DUX_NIX_CONFIG": str(Path(__file__).with_name("config.json"))}):
    spec.loader.exec_module(backend)


class UpdateTests(unittest.TestCase):
    def test_preparation_uses_published_files_and_leaves_local_edits_and_pins_alone(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            repo = root / "system"
            backend.run("git", "init", "--initial-branch=main", str(repo))
            backend.git(repo, "remote", "add", "origin", "https://example.test/private.git")
            (repo / "config.nix").write_text("published")
            lock = {
                "root": "root",
                "nodes": {
                    "root": {"inputs": {"desktop-input": "public", "dux-extras": "secrets"}},
                    "public": {"locked": {"rev": "b" * 40}},
                    "secrets": {"locked": {"rev": "c" * 40}},
                },
            }
            (repo / "flake.lock").write_text(json.dumps(lock))
            backend.git(repo, "add", ".")
            backend.git(
                repo,
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.invalid",
                "commit",
                "-m",
                "Published",
            )
            revision = backend.git(repo, "rev-parse", "HEAD")
            backend.git(repo, "update-ref", "refs/remotes/origin/main", revision)
            (repo / "config.nix").write_text("uncommitted local work")
            (repo / "untracked").write_text("keep me")
            original = backend.run
            snapshots = []

            def commands(*args, **kwargs):
                if args[0] == "git" and "fetch" in args:
                    self.assertIn("refs/heads/main:refs/remotes/origin/main", args)
                    return ""
                if args[0] == "nix":
                    self.assertEqual(args[:4], ("nix", "flake", "update", "desktop-input"))
                    snapshot = Path(args[-1])
                    self.assertNotEqual(snapshot, repo)
                    updated = json.loads((snapshot / "flake.lock").read_text())
                    updated["nodes"]["public"]["locked"]["rev"] = "d" * 40
                    (snapshot / "flake.lock").write_text(json.dumps(updated))
                    return ""
                return original(*args, **kwargs)

            def build(root_arg, current, source):
                self.assertEqual(root_arg, root)
                self.assertEqual((source / "config.nix").read_text(), "published")
                self.assertFalse((source / "untracked").exists())
                self.assertEqual(backend.git(source, "rev-parse", "HEAD"), revision)
                updated = json.loads((source / "flake.lock").read_text())
                self.assertEqual(updated["nodes"]["secrets"], lock["nodes"]["secrets"])
                snapshots.append(source)
                return {"system": "/nix/store/preview", "sameSystem": False}

            before = backend.git(repo, "status", "--porcelain")
            with (
                patch.object(backend, "status", return_value={"canBuild": True}),
                patch.object(backend, "run", side_effect=commands),
                patch.object(backend, "build", side_effect=build),
            ):
                preview = backend.prepare_update(root)
            self.assertTrue(preview["preparedUpdate"])
            self.assertEqual(preview["privateRevision"], revision)
            self.assertEqual(preview["publicRevision"], "d" * 40)
            self.assertEqual(backend.git(repo, "status", "--porcelain"), before)
            self.assertEqual(json.loads((repo / "flake.lock").read_text()), lock)
            self.assertEqual((repo / "config.nix").read_text(), "uncommitted local work")
            self.assertTrue(snapshots and not snapshots[0].exists())

    def test_failed_fetch_and_unsafe_remote_never_build(self):
        for url in ("ssh://example.test/private", "https://example.test/private"):
            with (
                self.subTest(url=url),
                patch.object(backend, "status", return_value={"canBuild": True}),
                patch.object(backend, "git", return_value=url),
                patch.object(backend, "run", side_effect=subprocess.CalledProcessError(1, "git")),
                patch.object(backend, "build") as build,
            ):
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    backend.prepare_update()
                build.assert_not_called()

    def test_snapshot_with_wrong_disks_cannot_build(self):
        with (
            patch.object(
                backend,
                "status",
                return_value={
                    "canBuild": True,
                    "profile": "laptop-b",
                },
            ),
            patch.object(backend, "checkout_profile", return_value=("laptop-a", "")),
            patch.object(backend.subprocess, "run") as process,
        ):
            with self.assertRaisesRegex(ValueError, "disk profile"):
                backend.build(source=Path("/isolated"))
            process.assert_not_called()


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        history = patch.object(backend, "generations", return_value=[])
        history.start()
        self.addCleanup(history.stop)
        support = patch.object(backend, "apply_support", return_value={"canApply": False})
        support.start()
        self.addCleanup(support.stop)
        self.root = Path(self.tmp.name)
        self.current = self.root / "running-system"
        self.metadata = self.current / "etc/dux-nix/installed.json"
        self.metadata.parent.mkdir(parents=True)
        self.devices = {
            mount: str(self.root / name)
            for mount, name in (("/", "root-device"), ("/boot", "boot-device"))
        }
        for path in self.devices.values():
            Path(path).touch()

    def install(self, profile):
        self.metadata.write_text(
            json.dumps(
                {
                    "profile": profile,
                    "devices": self.devices,
                    "privateRevision": "a" * 40,
                    "publicRevision": "b" * 40,
                }
            )
        )

    def mounts(self, *args, **kwargs):
        self.assertEqual(args[0], "findmnt")
        return self.devices[args[-1]]

    def test_both_profiles_are_verified_without_using_the_hostname(self):
        for profile in backend.PROFILES:
            with self.subTest(profile=profile):
                self.install(profile)
                with patch.object(backend, "run", side_effect=self.mounts):
                    info, error = backend.installed(self.current)
                self.assertEqual(info["profile"], profile)
                self.assertEqual(error, "")

    def test_missing_unknown_and_mismatched_metadata_fail_closed(self):
        self.assertEqual(backend.installed(self.current), ({}, ""))
        self.install("other; unsafe")
        self.assertIn("Unknown", backend.installed(self.current)[1])
        self.install("laptop-b")
        with patch.object(backend, "run", return_value=self.devices["/boot"]):
            self.assertIn("does not match", backend.installed(self.current)[1])

    def test_device_aliases_are_accepted(self):
        self.install("laptop-a")
        alias = self.root / "alias"
        alias.symlink_to(self.devices["/"])
        with patch.object(backend, "run", side_effect=[str(alias), self.devices["/boot"]]):
            self.assertEqual(backend.installed(self.current)[1], "")

    def candidate_commands(self, candidates):
        def commands(*args, **kwargs):
            if args[0] == "nix":
                self.assertIn("--offline", args)
                self.assertIn("--no-update-lock-file", args)
                return json.dumps(candidates)
            return self.mounts(*args, **kwargs)

        return commands

    def test_first_run_can_build_without_claiming_installed_revisions(self):
        for profile in backend.PROFILES:
            with (
                self.subTest(profile=profile),
                patch.object(
                    backend, "run", side_effect=self.candidate_commands({profile: self.devices})
                ),
                patch.object(backend, "repository", return_value={}),
                patch.object(backend, "public_pin", return_value="b" * 40),
            ):
                result = backend.status(self.root, self.current)
                self.assertTrue(result["canBuild"])
                self.assertEqual(result["profile"], profile)
                self.assertNotIn("profile", result["running"])
                self.assertNotIn("privateRevision", result["running"])
                self.assertTrue(result["setupNotice"])
                self.assertEqual(result["machineError"], "")

    def test_first_run_rejects_no_match_and_ambiguous_profiles(self):
        for candidates in ({}, dict.fromkeys(backend.PROFILES, self.devices)):
            with (
                self.subTest(candidates=candidates),
                patch.object(backend, "run", side_effect=self.candidate_commands(candidates)),
            ):
                profile, error = backend.checkout_profile(self.root)
                self.assertEqual(profile, "")
                self.assertIn("exactly one", error)

    def test_invalid_installed_metadata_never_falls_back_to_the_checkout(self):
        self.install("unknown")
        with (
            patch.object(backend, "repository", return_value={}),
            patch.object(backend, "public_pin", return_value="b" * 40),
            patch.object(backend, "checkout_profile") as fallback,
        ):
            result = backend.status(self.root, self.current)
            self.assertFalse(result["canBuild"])
            fallback.assert_not_called()

    def test_public_pin_follows_lock_graph_instead_of_node_name(self):
        repo = self.root / "system"
        repo.mkdir()
        (repo / "flake.lock").write_text(
            json.dumps(
                {
                    "root": "root",
                    "nodes": {
                        "root": {"inputs": {"desktop-input": "public_2"}},
                        "public_2": {"locked": {"rev": "b" * 40}},
                    },
                }
            )
        )
        self.assertEqual(backend.public_pin(repo), "b" * 40)

    def test_repository_reports_dirty_divergent_and_missing_upstream(self):
        repo = self.root / "system"
        repo.mkdir()
        answers = [
            str(repo),
            "a" * 40,
            "main",
            " M tracked\n?? new",
            "diff",
            "2 3",
            "abc Update",
            "b" * 40,
        ]
        with patch.object(backend, "git", side_effect=answers):
            result = backend.repository(repo)
        self.assertEqual((result["changes"], result["untracked"]), (2, 1))
        self.assertEqual((result["ahead"], result["behind"]), (2, 3))
        with patch.object(
            backend, "git", side_effect=answers[:5] + [subprocess.CalledProcessError(1, "git")]
        ):
            self.assertIn("upstreamError", backend.repository(repo))

    def test_real_git_checkout_is_read_without_changing_its_files(self):
        repo = self.root / "system"
        backend.run("git", "init", "--initial-branch=main", str(repo))
        config = repo / "config.nix"
        config.write_text("initial")
        backend.git(repo, "add", "config.nix")
        backend.git(
            repo,
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-m",
            "Initial fixture",
        )
        backend.git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        config.write_text("local edit")
        (repo / "untracked").write_text("not in the Nix source")
        result = backend.repository(repo)
        self.assertNotIn("error", result)
        self.assertEqual((result["changes"], result["untracked"]), (2, 1))
        self.assertEqual((result["ahead"], result["behind"]), (0, 0))
        self.assertEqual(config.read_text(), "local edit")

    def test_check_upstream_fetches_only_and_rejects_non_https(self):
        (self.root / "editable").mkdir()
        with (
            patch.object(backend, "git", return_value="https://example.test/repo.git"),
            patch.object(backend, "run", return_value="") as run,
        ):
            self.assertEqual(backend.check_upstream(self.root), [])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(
            run.call_args.args[3:],
            ("fetch", "--no-tags", "origin", "refs/heads/main:refs/remotes/origin/main"),
        )
        with (
            patch.object(backend, "git", return_value="ssh://example.test/repo"),
            patch.object(backend, "run") as run,
        ):
            self.assertEqual(len(backend.check_upstream(self.root)), 2)
            run.assert_not_called()

    def test_check_updates_works_without_the_optional_public_checkout(self):
        with (
            patch.object(backend, "git", return_value="https://example.test/repo.git"),
            patch.object(backend, "run", return_value="") as run,
        ):
            self.assertEqual(backend.check_upstream(self.root), [])
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[2], str(self.root / "system"))

    def test_build_uses_verified_profile_and_never_activates(self):
        for profile in backend.PROFILES:
            before = {"canBuild": True, "profile": profile, "running": {"system": "/nix/store/old"}}
            result = subprocess.CompletedProcess(
                [], 0, json.dumps([{"outputs": {"out": "/nix/store/new"}}])
            )
            with (
                self.subTest(profile=profile),
                patch.object(backend, "status", return_value=before),
                patch.object(backend.subprocess, "run", return_value=result) as process,
                patch.object(backend.Path, "is_dir", return_value=True),
                patch.object(backend, "run", return_value="old -> new"),
            ):
                preview = backend.build(self.root, self.current)
                command = process.call_args.args[0]
                self.assertEqual(
                    command[:5], ["nix", "build", "--json", "--no-link", "--no-update-lock-file"]
                )
                self.assertEqual(
                    command[-1],
                    f"{self.root}/system#nixosConfigurations.{profile}"
                    ".config.system.build.toplevel",
                )
                self.assertEqual(preview["diff"], "old -> new")
                self.assertFalse(preview["sameSystem"])

    def test_unverified_machine_cannot_build(self):
        with (
            patch.object(
                backend, "status", return_value={"canBuild": False, "machineError": "Wrong disks"}
            ),
            patch.object(backend.subprocess, "run") as process,
        ):
            with self.assertRaisesRegex(ValueError, "Wrong disks"):
                backend.build(self.root, self.current)
            process.assert_not_called()

    def test_bad_build_results_do_not_produce_a_preview(self):
        before = {
            "canBuild": True,
            "profile": "laptop-b",
            "running": {"system": "/nix/store/old"},
        }
        for output in ("[]", '[{"outputs":{"out":"/tmp/not-a-system"}}]'):
            with (
                self.subTest(output=output),
                patch.object(backend, "status", return_value=before),
                patch.object(
                    backend.subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], 0, output),
                ),
                patch.object(backend, "run") as diff,
            ):
                with self.assertRaises(ValueError):
                    backend.build(self.root, self.current)
                diff.assert_not_called()

    def test_fingerprint_detects_edits_with_the_same_status_count(self):
        repo = self.root / "system"
        answers = [str(repo), "a" * 40, "main", " M tracked"]
        with patch.object(backend, "git", side_effect=answers + ["first", "0 0", "", "b" * 40]):
            first = backend.repository(repo)
        with patch.object(backend, "git", side_effect=answers + ["second", "0 0", "", "b" * 40]):
            second = backend.repository(repo)
        self.assertEqual(first["changes"], second["changes"])
        self.assertNotEqual(first["fingerprint"], second["fingerprint"])

    def test_optional_public_checkout_does_not_block_building(self):
        with (
            patch.object(backend, "installed", return_value=({"profile": "laptop-b"}, "")),
            patch.object(
                backend,
                "repository",
                side_effect=[
                    {"name": "system"},
                    {"name": "editable", "error": "Not cloned"},
                ],
            ),
            patch.object(backend, "public_pin", return_value="b" * 40),
        ):
            self.assertTrue(backend.status(self.root, self.current)["canBuild"])

    def test_changed_checkout_invalidates_preview(self):
        before = {
            "canBuild": True,
            "profile": "laptop-b",
            "running": {"system": "/nix/store/old"},
        }
        result = subprocess.CompletedProcess([], 0, '[{"outputs":{"out":"/nix/store/new"}}]')
        with (
            patch.object(backend, "status", side_effect=[before, {**before, "changed": True}]),
            patch.object(backend.subprocess, "run", return_value=result),
            patch.object(backend.Path, "is_dir", return_value=True),
            patch.object(backend, "run", return_value=""),
        ):
            self.assertIn("changed", backend.build(self.root, self.current)["warning"])


class FlakeInputTests(unittest.TestCase):
    def test_locked_sources_and_follows_are_read_locally_without_commands_or_writes(self):
        lock = {
            "root": "root",
            "nodes": {
                "root": {
                    "inputs": {"nixpkgs": "packages", "same-packages": ["nixpkgs"], "tool": "tool"}
                },
                "packages": {
                    "original": {
                        "type": "github",
                        "owner": "NixOS",
                        "repo": "nixpkgs",
                        "ref": "nixos-unstable",
                    },
                    "locked": {"rev": "a" * 40, "lastModified": 1797465600},
                },
                "tool": {
                    "flake": False,
                    "original": {"type": "git", "url": "https://example.test/tool.git"},
                    "locked": {"rev": "b" * 40},
                },
            },
        }
        with tempfile.TemporaryDirectory() as temporary:
            repo = Path(temporary)
            path = repo / "flake.lock"
            path.write_text(json.dumps(lock))
            before = path.read_bytes()
            with patch.object(
                backend, "run", side_effect=AssertionError("Source display must stay offline")
            ):
                result = backend.flake_inputs(repo)
            self.assertEqual(path.read_bytes(), before)
        self.assertEqual(result[0]["source"], "github:NixOS/nixpkgs")
        self.assertEqual(result[0]["ref"], "nixos-unstable")
        self.assertEqual(result[0]["revision"], "a" * 40)
        self.assertEqual(result[1]["follows"], "nixpkgs")
        self.assertEqual(result[1]["revision"], result[0]["revision"])
        self.assertFalse(result[2]["flake"])

    def test_circular_and_missing_flake_inputs_fail_without_hanging(self):
        for inputs in ({"bad": ["bad"]}, {"bad": "missing"}, {"bad": []}):
            with tempfile.TemporaryDirectory() as temporary:
                repo = Path(temporary)
                (repo / "flake.lock").write_text(
                    json.dumps({"root": "root", "nodes": {"root": {"inputs": inputs}}})
                )
                with self.assertRaises((ValueError, KeyError)):
                    backend.flake_inputs(repo)


class BackendApplyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.current = Path(self.tmp.name) / "current"
        self.old = Path("/nix/store/old")
        self.target = Path("/nix/store/" + "a" * 32 + "-nixos-system-test")
        self.current.symlink_to(self.old)

    def test_only_successfully_switched_preview_is_reported_as_applied(self):
        def switch(command, **kwargs):
            self.assertEqual(
                command, [str(backend.PKEXEC), backend.APPLY_HELPER, "start", str(self.target)]
            )
            self.current.unlink()
            self.current.symlink_to(self.target)

        with (
            patch.object(Path, "is_dir", return_value=True),
            patch.object(backend, "apply_support", return_value={"canApply": True}),
            patch.object(backend.subprocess, "run", side_effect=switch),
        ):
            self.assertEqual(
                backend.apply_preview(str(self.target), self.current), str(self.target)
            )

    def test_cancelled_or_ineffective_apply_never_reports_success(self):
        for failure in (None, subprocess.CalledProcessError(126, "pkexec")):
            with (
                self.subTest(failure=failure),
                patch.object(Path, "is_dir", return_value=True),
                patch.object(backend, "apply_support", return_value={"canApply": True}),
                patch.object(backend.subprocess, "run", side_effect=failure),
            ):
                with self.assertRaises((ValueError, subprocess.CalledProcessError)):
                    backend.apply_preview(str(self.target), self.current)

    def test_in_progress_or_already_running_preview_cannot_request_authentication(self):
        for target, support in (
            (self.old, {"canApply": True}),
            (self.target, {"canApply": False, "applySupportError": "Busy"}),
        ):
            with (
                self.subTest(target=target),
                patch.object(Path, "is_dir", return_value=True),
                patch.object(backend, "apply_support", return_value=support),
                patch.object(backend.subprocess, "run") as run,
            ):
                with self.assertRaises(ValueError):
                    backend.apply_preview(str(target), self.current)
                run.assert_not_called()

    def test_service_detection_fails_closed(self):
        with patch.object(Path, "is_file", return_value=True):
            with patch.object(backend, "run", return_value="dux-nix-apply-example.service active"):
                self.assertFalse(backend.apply_support()["canApply"])
                self.assertTrue(backend.apply_support()["applyInProgress"])
            with patch.object(backend, "run", return_value=""):
                self.assertTrue(backend.apply_support()["canApply"])
            with patch.object(backend, "run", side_effect=OSError("No system bus")):
                self.assertFalse(backend.apply_support()["canApply"])


class TimelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        self.systems = {}
        for number in (1, 3, 10):
            target = self.root / f"saved-{number}"
            (target / "etc/dux-nix").mkdir(parents=True)
            self.systems[number] = target
            (self.profiles / f"system-{number}-link").symlink_to(target)
        (self.profiles / "system").symlink_to("system-3-link")
        (self.profiles / "system-ignore-link").symlink_to(self.systems[1])

    def test_numeric_order_markers_and_missing_provenance(self):
        history = backend.generations(self.profiles, self.systems[10], self.systems[1])
        self.assertEqual([entry["number"] for entry in history], [10, 3, 1])
        self.assertTrue(history[0]["running"])
        self.assertTrue(history[1]["selected"])
        self.assertTrue(history[2]["booted"])
        self.assertEqual(history[0]["previous"], 3)
        self.assertIsNone(history[2]["previous"])
        self.assertIsNone(history[0]["privateRevision"])
        self.assertIn("+00:00", history[0]["created"])

    def test_broken_targets_are_visible_but_not_comparison_baselines(self):
        (self.profiles / "system-8-link").symlink_to(self.root / "removed")
        history = backend.generations(self.profiles, self.systems[10], self.systems[1])
        self.assertFalse(history[1]["available"])
        self.assertEqual(history[0]["previous"], 3)

    def test_all_saved_generations_are_visible_for_selection(self):
        for number in range(20, 35):
            (self.profiles / f"system-{number}-link").symlink_to(self.root / f"removed-{number}")
        history = backend.generations(self.profiles, self.systems[10], self.systems[1])
        numbers = {entry["number"] for entry in history}
        self.assertEqual(numbers, {1, 3, 10, *range(20, 35)})
        self.assertTrue(
            all(not entry["deletable"] for entry in history if entry["number"] in (1, 3, 10))
        )
        self.assertTrue(all(entry["deletable"] for entry in history if entry["number"] >= 20))

    def test_recorded_revisions_are_read_from_the_saved_generation(self):
        (self.systems[3] / "etc/dux-nix/installed.json").write_text(
            json.dumps(
                {
                    "privateRevision": "a" * 40,
                    "publicRevision": "b" * 40,
                }
            )
        )
        history = backend.generations(self.profiles, self.systems[10], self.systems[1])
        self.assertEqual(history[1]["privateRevision"], "a" * 40)

    def test_deletion_uses_authentication_and_cancellation_does_not_remove_links(self):
        target = self.root / "saved-2"
        target.mkdir()
        link = self.profiles / "system-2-link"
        link.symlink_to(target)
        with (
            patch.object(backend, "PROFILES_DIR", self.profiles),
            patch.object(backend, "CURRENT", self.systems[10]),
            patch.object(backend, "BOOTED", self.systems[1]),
            patch.object(backend, "apply_support", return_value={"canApply": True}),
            patch.object(
                backend.subprocess, "run", side_effect=subprocess.CalledProcessError(126, [])
            ) as run,
        ):
            plan = backend.generation_deletion_preview([2])
            with self.assertRaises(subprocess.CalledProcessError):
                backend.delete_generations([2], plan["token"])
            self.assertEqual(
                run.call_args.args[0],
                [
                    str(backend.PKEXEC),
                    backend.APPLY_HELPER,
                    "delete-generations",
                    "[2]",
                    plan["token"],
                ],
            )
        self.assertTrue(link.is_symlink())

    def test_stale_review_or_unavailable_authentication_never_calls_helper(self):
        target = self.root / "saved-2"
        target.mkdir()
        (self.profiles / "system-2-link").symlink_to(target)
        with (
            patch.object(backend, "PROFILES_DIR", self.profiles),
            patch.object(backend, "CURRENT", self.systems[10]),
            patch.object(backend, "BOOTED", self.systems[1]),
            patch.object(
                backend,
                "apply_support",
                return_value={"canApply": False, "applySupportError": "No authentication"},
            ),
            patch.object(backend.subprocess, "run") as run,
        ):
            with self.assertRaisesRegex(ValueError, "changed"):
                backend.delete_generations([2], "0" * 64)
            with self.assertRaisesRegex(ValueError, "No authentication"):
                backend.delete_generations([2], backend.generation_deletion_preview([2])["token"])
            run.assert_not_called()

    def test_failed_deletion_cli_refreshes_status_to_expose_partial_results(self):
        stream = io.StringIO()
        with (
            patch.object(backend.sys, "argv", ["helper", "generation-delete", "[2]", "0" * 64]),
            patch.object(
                backend, "delete_generations", side_effect=subprocess.CalledProcessError(1, [])
            ),
            patch.object(backend, "status", return_value={"generations": []}),
            contextlib.redirect_stdout(stream),
        ):
            self.assertEqual(backend.main(), 1)
        result = json.loads(stream.getvalue())
        self.assertIn("may already have been removed", result["error"])
        self.assertEqual(result["status"], {"generations": []})

    def test_diff_is_read_only_and_uses_the_previous_retained_generation(self):
        for number in (20, 25):
            (self.profiles / f"system-{number}-link").symlink_to(f"/nix/store/test-{number}")
        with (
            patch.object(backend.Path, "is_dir", return_value=True),
            patch.object(backend, "run", return_value="\x1b[31;1mpackage: 1 -> 2\x1b[0m") as run,
        ):
            result = backend.generation_diff(25, self.profiles)
        self.assertEqual(result["previous"], 20)
        self.assertEqual(result["diff"], "package: 1 -> 2")
        self.assertEqual(
            run.call_args.args,
            ("nix", "store", "diff-closures", "/nix/store/test-20", "/nix/store/test-25"),
        )

    def test_invalid_missing_and_non_store_targets_cannot_be_compared(self):
        for number in ("../system", 0, 99, 1, 3):
            with self.subTest(number=number), patch.object(backend, "run") as run:
                with self.assertRaises(ValueError):
                    backend.generation_diff(number, self.profiles)
                run.assert_not_called()

    def test_history_returns_app_changes_and_keeps_raw_details_separate(self):
        for number in (20, 25):
            (self.profiles / f"system-{number}-link").symlink_to(f"/nix/store/test-{number}")
        before = {"editor": {"versions": {"1"}, "paths": {"/nix/store/old-editor"}}}
        after = {"editor": {"versions": {"2"}, "paths": {"/nix/store/new-editor"}}}
        for legacy in (False, True):
            with (
                self.subTest(legacy=legacy),
                patch.object(backend.Path, "is_dir", return_value=True),
                patch.object(backend, "closure_diff", return_value="raw system changes"),
                patch.object(
                    backend,
                    "history_catalog",
                    side_effect=FileNotFoundError() if legacy else [before, after],
                ),
                patch.object(
                    backend, "exported_applications", side_effect=[before, after]
                ) as exports,
            ):
                result = backend.generation_diff(25, self.profiles)
            self.assertEqual(
                result["applications"]["updated"], [{"name": "editor", "before": "1", "after": "2"}]
            )
            self.assertEqual(result["diff"], "raw system changes")
            self.assertEqual(bool(result["notice"]), legacy)
            self.assertEqual(exports.call_count, 2 if legacy else 0)
        with (
            patch.object(backend.Path, "is_dir", return_value=True),
            patch.object(backend, "closure_diff", return_value="raw system changes"),
            patch.object(
                backend, "history_catalog", side_effect=ValueError("Invalid application list")
            ),
            patch.object(backend, "exported_applications") as exports,
        ):
            result = backend.generation_diff(25, self.profiles)
        self.assertIsNone(result["applications"])
        self.assertIn("Invalid application list", result["applicationsError"])
        exports.assert_not_called()


if __name__ == "__main__":
    unittest.main()
