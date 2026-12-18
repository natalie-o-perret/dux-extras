import contextlib
import fcntl
import importlib.util
import io
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "apply_guard", Path(__file__).parents[1] / "apply_guard.py"
)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
TARGET = "/nix/store/" + "a" * 32 + "-nixos-system-test"


class ApplyGuardTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.lock = self.root / "apply.lock"
        lock = patch.object(guard, "LOCK_FILE", self.lock)
        lock.start()
        self.addCleanup(lock.stop)
        self.devices = [self.root / name for name in ("root", "boot", "other")]
        for path in self.devices:
            path.touch()

    def test_device_aliases_pass_and_wrong_boot_disk_is_rejected(self):
        root, boot, other = self.devices
        alias = self.root / "alias"
        alias.symlink_to(root)
        with patch.object(guard, "output", side_effect=map(str, [alias, root, boot, boot])):
            guard.check_disks(self.root / "fstab")
        with patch.object(guard, "output", side_effect=map(str, [root, root, other, boot])):
            with self.assertRaisesRegex(ValueError, "/boot"):
                guard.check_disks(self.root / "fstab")

    def test_ambiguous_fstab_entries_are_rejected(self):
        with patch.object(guard, "output", side_effect=["/dev/one\n/dev/two", "/dev/one"]):
            with self.assertRaises(ValueError):
                guard.check_disks(self.root / "fstab")

    def test_missing_devices_are_reported_as_a_guard_refusal(self):
        with patch.object(
            guard, "output", side_effect=[str(self.root / "missing"), str(self.devices[0])]
        ):
            with self.assertRaisesRegex(ValueError, "Refusing activation: /"):
                guard.check_disks(self.root / "fstab")

    def test_only_canonical_nixos_store_paths_are_accepted(self):
        for target in (
            str(self.root / "system"),
            TARGET + "/../other",
            "--flake",
            "/nix/store/result",
        ):
            with self.subTest(target=target), patch.object(guard, "check_disks") as check:
                with self.assertRaises(ValueError):
                    guard.validate_target(target)
                check.assert_not_called()
        with patch.object(Path, "resolve", return_value=Path("/nix/store/other")):
            with self.assertRaisesRegex(ValueError, "canonical"):
                guard.validate_target(TARGET)

    def test_valid_target_uses_its_own_immutable_fstab(self):
        with (
            patch.object(Path, "resolve", autospec=True, side_effect=lambda path, **kw: path),
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "is_file", return_value=True),
            patch.object(guard, "check_disks") as check,
        ):
            self.assertEqual(guard.validate_target(TARGET), Path(TARGET))
            check.assert_called_once_with(Path(TARGET) / "etc/fstab")

    def test_mutable_filesystem_settings_are_rejected(self):
        def resolve(path, **kwargs):
            return Path("/etc/fstab") if path.name == "fstab" else path

        with (
            patch.object(Path, "resolve", autospec=True, side_effect=resolve),
            patch.object(Path, "is_dir", return_value=True),
            patch.object(Path, "is_file", return_value=True),
            patch.object(guard, "check_disks") as check,
        ):
            with self.assertRaisesRegex(ValueError, "immutable"):
                guard.validate_target(TARGET)
            check.assert_not_called()

    def test_disk_guard_failure_precedes_every_profile_mutation(self):
        with (
            patch.object(guard, "validate_target", side_effect=ValueError("Wrong disks")),
            patch.object(guard.subprocess, "run") as run,
        ):
            with self.assertRaisesRegex(ValueError, "Wrong disks"):
                guard.execute(TARGET)
            run.assert_not_called()

    def test_execute_uses_only_the_built_path_and_keeps_native_checks(self):
        with (
            patch.object(guard, "validate_target", return_value=Path(TARGET)),
            patch.object(guard.subprocess, "run") as run,
        ):
            guard.execute(TARGET)
        self.assertEqual(
            run.call_args.args[0], [guard.REBUILD, "switch", "--no-reexec", "--store-path", TARGET]
        )
        self.assertEqual(run.call_args.kwargs["env"]["NIXOS_NO_CHECK"], "")

    def test_concurrent_activation_cannot_reach_the_guard_or_rebuild(self):
        with self.lock.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with (
                patch.object(guard, "validate_target") as validate,
                patch.object(guard.subprocess, "run") as run,
            ):
                with self.assertRaisesRegex(ValueError, "already running"):
                    guard.execute(TARGET)
                validate.assert_not_called()
                run.assert_not_called()

    def test_lock_symlinks_are_not_followed(self):
        sensitive = self.root / "untouched"
        sensitive.write_text("keep")
        self.lock.symlink_to(sensitive)
        with self.assertRaises(OSError):
            guard.execute(TARGET)
        self.assertEqual(sensitive.read_text(), "keep")

    def test_service_is_independent_of_ui_pipes_and_rechecks_after_authentication(self):
        with (
            patch.object(guard, "validate_target") as validate,
            patch.object(guard, "output", return_value="Activation log"),
            patch.object(
                guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
            ) as run,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            guard.start(TARGET)
        validate.assert_called_once_with(TARGET)
        command = run.call_args.args[0]
        self.assertIn("--wait", command)
        self.assertIn("--property=StandardOutput=journal", command)
        self.assertIn("--property=StandardError=journal", command)
        self.assertNotIn("--pipe", command)
        self.assertEqual(command[-3:], [guard.EXECUTOR, "execute", TARGET])

    def test_failed_service_is_not_reported_as_success(self):
        logs = io.StringIO()
        with (
            patch.object(guard, "validate_target"),
            patch.object(guard, "output", return_value="Guard refused activation"),
            patch.object(guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 1)),
            contextlib.redirect_stderr(logs),
        ):
            with self.assertRaisesRegex(ValueError, "did not complete"):
                guard.start(TARGET)
        self.assertIn("Guard refused activation", logs.getvalue())

    def test_direct_unprivileged_invocations_cannot_start_a_service(self):
        with (
            patch.object(guard.os, "geteuid", return_value=1000),
            patch.object(guard.sys, "argv", ["apply", "start", TARGET]),
            patch.object(guard, "start") as start,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(guard.main(), 1)
            start.assert_not_called()


class GenerationDeletionTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.profiles = self.root / "profiles"
        self.profiles.mkdir()
        self.systems = {}
        for number in range(1, 6):
            target = self.root / f"saved-{number}"
            target.mkdir()
            self.systems[number] = target
            (self.profiles / f"system-{number}-link").symlink_to(target)
        self.current = self.root / "current"
        self.booted = self.root / "booted"
        self.current.symlink_to(self.systems[5])
        self.booted.symlink_to(self.systems[4])
        (self.profiles / "system").symlink_to("system-3-link")
        for name, value in (
            ("PROFILES_DIR", self.profiles),
            ("CURRENT", self.current),
            ("BOOTED", self.booted),
            ("LOCK_FILE", self.root / "operation.lock"),
        ):
            patcher = patch.object(guard, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def preview(self, numbers=None):
        return guard.generation_preview(
            numbers if numbers is not None else [2, 1], self.profiles, self.current, self.booted
        )

    def test_preview_is_read_only_and_returns_dates_and_sorted_numbers(self):
        before = {path.name: path.readlink() for path in self.profiles.iterdir()}
        with patch.object(guard.subprocess, "run") as run:
            plan = self.preview()
        self.assertEqual(plan["numbers"], [1, 2])
        self.assertEqual(len(plan["token"]), 64)
        self.assertTrue(all(entry["created"] and entry["deletable"] for entry in plan["entries"]))
        self.assertEqual(before, {path.name: path.readlink() for path in self.profiles.iterdir()})
        run.assert_not_called()

    def test_invalid_missing_and_duplicate_choices_are_rejected(self):
        for numbers in (None, {}, [], [0], [-1], [True], ["1"], [1.0], [[1]], [1, 1], [99]):
            with self.subTest(numbers=numbers), self.assertRaises(ValueError):
                guard.generation_preview(numbers, self.profiles, self.current, self.booted)

    def test_running_booted_selected_and_their_aliases_are_protected(self):
        for number in (3, 4, 5):
            (self.profiles / f"system-{number + 10}-link").symlink_to(self.systems[number])
        for number in (3, 4, 5, 13, 14, 15):
            with (
                self.subTest(number=number),
                self.assertRaisesRegex(ValueError, "cannot be deleted"),
            ):
                self.preview([number])

    def test_unverifiable_boot_state_blocks_deletion(self):
        self.booted.unlink()
        with self.assertRaisesRegex(ValueError, "couldn't all be verified"):
            self.preview()

    def test_missing_store_paths_can_be_removed_without_becoming_a_baseline(self):
        (self.profiles / "system-9-link").symlink_to(self.root / "missing")
        self.assertFalse(self.preview([9])["entries"][0]["available"])

    def test_changed_boot_choice_target_or_link_identity_invalidates_review(self):
        plan = self.preview()
        selected = self.profiles / "system"
        selected.unlink()
        selected.symlink_to("system-4-link")
        with self.assertRaisesRegex(ValueError, "changed"):
            guard.validate_generation_request("[1, 2]", plan["token"])
        plan = self.preview()
        link = self.profiles / "system-2-link"
        link.rename(self.profiles / "saved-link")
        link.symlink_to(self.systems[2])
        with self.assertRaisesRegex(ValueError, "changed"):
            guard.validate_generation_request("[1, 2]", plan["token"])
        plan = self.preview()
        link.unlink()
        link.symlink_to(self.systems[1])
        with self.assertRaisesRegex(ValueError, "changed"):
            guard.validate_generation_request("[1, 2]", plan["token"])

    def test_stale_review_and_disk_mismatch_precede_native_deletion(self):
        plan = self.preview()
        for token, failure in (("0" * 64, None), (plan["token"], ValueError("Wrong disks"))):
            with (
                patch.object(guard, "output", return_value=""),
                patch.object(guard, "validate_target", side_effect=failure),
                patch.object(guard.subprocess, "run") as run,
            ):
                with self.assertRaises(ValueError):
                    guard.execute_generation_deletion("[1, 2]", token)
                run.assert_not_called()

    def test_review_is_rechecked_after_disk_validation(self):
        plan = self.preview()
        with (
            patch.object(guard, "output", return_value=""),
            patch.object(
                guard,
                "validate_target",
                side_effect=lambda target: (self.profiles / "system-1-link").unlink(
                    missing_ok=True
                ),
            ),
            patch.object(guard.subprocess, "run") as run,
        ):
            with self.assertRaisesRegex(ValueError, "changed"):
                guard.execute_generation_deletion("[1, 2]", plan["token"])
            run.assert_not_called()

    def test_native_deletion_refreshes_selected_boot_menu_without_switch_or_gc(self):
        plan = self.preview()

        def native(command, **kwargs):
            if command[0] == guard.NIX_ENV:
                for number in plan["numbers"]:
                    (self.profiles / f"system-{number}-link").unlink()

        with (
            patch.object(guard, "output", return_value=""),
            patch.object(guard, "validate_target", side_effect=Path) as validate,
            patch.object(guard.subprocess, "run", side_effect=native) as run,
        ):
            guard.execute_generation_deletion("[2, 1]", plan["token"])
        self.assertEqual(
            [call.args[0] for call in run.call_args_list],
            [
                [
                    guard.NIX_ENV,
                    "--profile",
                    str(self.profiles / "system"),
                    "--delete-generations",
                    "1",
                    "2",
                ],
                [str(self.systems[3] / "bin/switch-to-configuration"), "boot"],
            ],
        )
        self.assertEqual(
            [call.args[0] for call in validate.call_args_list],
            [str(self.systems[5]), str(self.systems[3]), str(self.systems[3])],
        )
        self.assertEqual((self.profiles / "system").readlink(), Path("system-3-link"))
        self.assertTrue(self.current.is_dir() and self.booted.is_dir())

    def test_boot_refresh_failure_reports_partial_success_and_no_gc(self):
        plan = self.preview()

        def native(command, **kwargs):
            if command[0] == guard.NIX_ENV:
                (self.profiles / "system-1-link").unlink()
                (self.profiles / "system-2-link").unlink()
            else:
                raise subprocess.CalledProcessError(1, command)

        with (
            patch.object(guard, "output", return_value=""),
            patch.object(guard, "validate_target", side_effect=Path),
            patch.object(guard.subprocess, "run", side_effect=native) as run,
        ):
            with self.assertRaisesRegex(
                ValueError, "deleted, but the boot menu.*No garbage collection"
            ):
                guard.execute_generation_deletion("[1, 2]", plan["token"])
        self.assertEqual(run.call_count, 2)
        self.assertFalse((self.profiles / "system-1-link").is_symlink())

    def test_native_failure_is_not_reported_as_success(self):
        plan = self.preview()
        with (
            patch.object(guard, "output", return_value=""),
            patch.object(guard, "validate_target", side_effect=Path),
            patch.object(
                guard.subprocess, "run", side_effect=subprocess.CalledProcessError(1, [])
            ) as run,
        ):
            with self.assertRaises(subprocess.CalledProcessError):
                guard.execute_generation_deletion("[1, 2]", plan["token"])
        run.assert_called_once()

    def test_an_active_rebuild_or_dashboard_operation_blocks_deletion(self):
        plan = self.preview()
        with (
            patch.object(guard, "output", return_value="rebuild.service"),
            patch.object(guard.subprocess, "run") as run,
        ):
            with self.assertRaisesRegex(ValueError, "Nothing was deleted"):
                guard.execute_generation_deletion("[1, 2]", plan["token"])
            run.assert_not_called()
        with guard.operation_lock(), patch.object(guard.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "already running"):
                guard.execute_generation_deletion("[1, 2]", plan["token"])
            run.assert_not_called()

    def test_service_keeps_review_arguments_and_survives_ui_exit(self):
        plan = self.preview()
        with (
            patch.object(guard, "output", return_value="Deletion log"),
            patch.object(
                guard.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)
            ) as run,
            contextlib.redirect_stderr(io.StringIO()),
        ):
            guard.start("[1, 2]", plan["token"])
        command = run.call_args.args[0]
        self.assertEqual(
            command[-4:], [guard.EXECUTOR, "execute-delete-generations", "[1, 2]", plan["token"]]
        )
        self.assertIn("--property=StandardOutput=journal", command)
        self.assertNotIn("--pipe", command)

    def test_privileged_cli_rejects_missing_or_malformed_review_without_mutating(self):
        for arguments in (
            ["delete-generations", "[1]"],
            ["execute-delete-generations", "[1]", "invalid"],
            ["execute-delete-generations", "{", "0" * 64],
        ):
            with (
                patch.object(guard.os, "geteuid", return_value=0),
                patch.object(guard.sys, "argv", ["apply", *arguments]),
                patch.object(guard, "output", return_value=""),
                patch.object(guard.subprocess, "run") as run,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(guard.main(), 1)
                run.assert_not_called()
