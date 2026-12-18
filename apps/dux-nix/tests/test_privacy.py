import contextlib
import fcntl
import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("privacy", Path(__file__).parents[1] / "privacy.py")
privacy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(privacy)


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.logs = self.home / "logs"
        self.logs.mkdir()
        self.enterContext(patch.object(privacy, "LOG_DIR", self.logs))
        self.enterContext(patch.object(privacy, "LOG_OWNER", os.getuid()))
        self.enterContext(patch.object(privacy.GUARD, "LOCK_FILE", self.home / "operation.lock"))
        self.enterContext(patch.object(privacy.Path, "home", return_value=self.home))
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "HOME": str(self.home),
                    "XDG_CONFIG_HOME": str(self.home / ".config"),
                    "XDG_CACHE_HOME": str(self.home / ".cache"),
                },
            )
        )

    def native_cleaners(self):
        share = os.environ.get("DUX_NIX_BLEACHBIT_SHARE")
        if not share:
            self.skipTest("Set DUX_NIX_BLEACHBIT_SHARE to test packaged browser rules")
        self.enterContext(patch.object(privacy, "BLEACHBIT_SHARE", share))

    def chromium(self, root="chromium", profile="Default"):
        self.native_cleaners()
        directory = self.home / ".config" / root / profile
        directory.mkdir(parents=True)
        history = directory / "History"
        with contextlib.closing(sqlite3.connect(history)) as db:
            db.executescript("""
                CREATE TABLE meta (key TEXT, value INTEGER);
                INSERT INTO meta VALUES ('version', 68);
                CREATE TABLE urls (id INTEGER, url TEXT, title TEXT);
                INSERT INTO urls VALUES (1, 'https://private.example/visited', 'Private page');
                CREATE TABLE visits (id INTEGER, url INTEGER);
                INSERT INTO visits VALUES (1, 1);
                CREATE TABLE keyword_search_terms (term TEXT);
                INSERT INTO keyword_search_terms VALUES ('private search');
            """)
        for name in (
            "Login Data",
            "Cookies",
            "Bookmarks",
            "Preferences",
            "Sessions",
            "Web Data",
            "TransportSecurity",
        ):
            (directory / name).write_text("personal data to keep")
        (directory / "Bookmarks").write_text(
            json.dumps(
                {
                    "roots": {
                        "bookmark_bar": {
                            "type": "folder",
                            "children": [{"type": "url", "url": "https://bookmark.example"}],
                        }
                    }
                }
            )
        )
        (directory / "WebStorage").mkdir()
        (directory / "WebStorage/QuotaManager").write_text("keep site data metadata")
        (directory / "WebStorage/QuotaManager-journal").write_text("keep site data journal")
        return directory, history

    def test_native_chromium_rules_clear_history_but_keep_personal_data(self):
        directory, history = self.chromium()
        before = {
            str(path.relative_to(directory)): path.read_bytes()
            for path in directory.rglob("*")
            if path.is_file() and path != history
        }
        with patch.object(privacy, "browser_running", return_value=False):
            plan = privacy.browser_action("browser:chromium:history")
            self.assertNotIn("private.example", json.dumps(plan))
            with contextlib.closing(sqlite3.connect(history)) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM visits").fetchone()[0], 1)
            privacy.browser_action(plan["id"], plan["token"])
        with contextlib.closing(sqlite3.connect(history)) as db:
            for table in ("urls", "visits", "keyword_search_terms"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)  # noqa: S608 - fixed fixture table names
        self.assertEqual(
            before,
            {
                str(path.relative_to(directory)): path.read_bytes()
                for path in directory.rglob("*")
                if path.is_file() and path != history
            },
        )

    def test_helium_and_additional_profiles_are_detected_without_touching_electron(self):
        self.chromium("net.imput.helium", "Profile 3")
        electron = self.home / ".config/Signal/Default"
        electron.mkdir(parents=True)
        (electron / "History").write_text("not a browser history database")
        with patch.object(privacy, "browser_running", return_value=False):
            scan = privacy.scan()
        ids = {action["id"] for action in scan["actions"]}
        self.assertIn("browser:helium:history", ids)
        self.assertFalse(any("signal" in action.lower() for action in ids))
        self.assertEqual((electron / "History").read_text(), "not a browser history database")

    def test_native_zen_history_keeps_bookmarks_and_resets_their_visit_metadata(self):
        self.native_cleaners()
        profile = self.home / ".config/zen/example.default"
        profile.mkdir(parents=True)
        path = profile / "places.sqlite"
        with contextlib.closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE moz_places (id INTEGER, url TEXT, rev_host TEXT, title TEXT,
                    visit_count INTEGER, frecency INTEGER, last_visit_date INTEGER);
                INSERT INTO moz_places VALUES (1, 'https://visited.example', '', '', 1, 1, 1);
                INSERT INTO moz_places VALUES (2, 'https://bookmark.example', '', '', 2, 2, 2);
                CREATE TABLE moz_bookmarks (id INTEGER, fk INTEGER);
                INSERT INTO moz_bookmarks VALUES (1, 2);
                CREATE TABLE moz_historyvisits (id INTEGER);
                INSERT INTO moz_historyvisits VALUES (1);
                CREATE TABLE moz_annos (id INTEGER, place_id INTEGER, content TEXT);
                CREATE TABLE moz_inputhistory (place_id INTEGER, input TEXT);
            """)
        (profile / "logins.json").write_text("keep passwords")
        (profile / "SiteSecurityServiceState.txt").write_text("keep HSTS security state")
        with patch.object(privacy, "browser_running", return_value=False):
            plan = privacy.browser_action("browser:zen:history")
            privacy.browser_action(plan["id"], plan["token"])
        with contextlib.closing(sqlite3.connect(path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM moz_historyvisits").fetchone()[0], 0)
            self.assertEqual(
                db.execute(
                    "SELECT id, visit_count, frecency, last_visit_date FROM moz_places"
                ).fetchall(),
                [(2, 0, -1, None)],
            )
            self.assertEqual(db.execute("SELECT * FROM moz_bookmarks").fetchall(), [(1, 2)])
        self.assertEqual((profile / "logins.json").read_text(), "keep passwords")
        self.assertEqual(
            (profile / "SiteSecurityServiceState.txt").read_text(), "keep HSTS security state"
        )

    def test_running_browser_stale_token_and_unsafe_links_never_clean(self):
        directory, history = self.chromium()
        original = history.read_bytes()
        with patch.object(privacy, "browser_running", return_value=True):
            with self.assertRaisesRegex(ValueError, "Close this browser"):
                privacy.browser_action("browser:chromium:history", "invalid")
        with patch.object(privacy, "browser_running", return_value=False):
            with self.assertRaisesRegex(ValueError, "changed"):
                privacy.browser_action("browser:chromium:history", "invalid")
            plan = privacy.browser_action("browser:chromium:history")
            history.touch()
            with self.assertRaisesRegex(ValueError, "changed"):
                privacy.browser_action(plan["id"], plan["token"])
            sensitive = self.home / "sensitive-data"
            sensitive.write_text("keep this file")
            sidecar = directory / "History-wal"
            sidecar.symlink_to(sensitive)
            with self.assertRaises(ValueError):
                privacy.browser_action("browser:chromium:history")
            self.assertEqual(sensitive.read_text(), "keep this file")
            sidecar.unlink()
            history.rename(directory / "keep")
            history.symlink_to(directory / "keep")
            with self.assertRaises(ValueError):
                privacy.browser_action("browser:chromium:history")
        self.assertEqual((directory / "keep").read_bytes(), original)

    def test_native_sqlite_rules_cannot_interpret_a_quoted_profile_path_as_sql(self):
        self.chromium(profile='Profile "unsafe')
        with patch.object(privacy, "browser_running", return_value=False):
            with self.assertRaisesRegex(ValueError, "containing quotes"):
                privacy.browser_action("browser:chromium:history")

    def test_cache_rules_do_not_remove_history_or_settings(self):
        directory, history = self.chromium()
        cache = self.home / ".cache/chromium/Default/Cache"
        cache.mkdir(parents=True)
        (cache / "cached-page").write_text("cached data")
        original = history.read_bytes()
        with patch.object(privacy, "browser_running", return_value=False):
            plan = privacy.browser_action("browser:chromium:cache")
            privacy.browser_action(plan["id"], plan["token"])
        self.assertFalse((cache / "cached-page").exists())
        self.assertEqual(history.read_bytes(), original)
        self.assertEqual((directory / "Cookies").read_text(), "personal data to keep")

    def test_open_history_database_is_detected_without_relying_on_process_names(self):
        path = self.home / "History"
        path.write_text("history fixture")
        child = subprocess.Popen(  # noqa: S603 - isolated fixture process holding a test database open
            [
                privacy.sys.executable,
                "-c",
                "import sys; handle=open(sys.argv[1]); "
                "print('ready', flush=True); sys.stdin.read()",
                str(path),
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(child.stdout.readline().strip(), "ready")
            self.assertTrue(
                privacy.browser_running(
                    SimpleNamespace(running=[]), [SimpleNamespace(path=str(path))]
                )
            )
        finally:
            child.communicate(timeout=10)
        self.assertFalse(
            privacy.browser_running(SimpleNamespace(running=[]), [SimpleNamespace(path=str(path))])
        )

    def test_system_log_preview_is_read_only_and_only_clears_recognised_files(self):
        current = self.logs / "auth.log"
        current.write_text("audit history")
        current.chmod(0o640)
        rotated = self.logs / "auth.log.1.gz"
        rotated.write_bytes(b"compressed history")
        unknown = self.logs / "keep-database"
        unknown.write_text("keep")
        plan = privacy.system_plan("system-logs")
        self.assertEqual(len(plan["files"]), 2)
        self.assertEqual(current.read_text(), "audit history")
        current.write_text("audit history and newer entries")
        privacy.system_clean("system-logs", plan["token"])
        self.assertEqual(current.read_bytes(), b"")
        self.assertEqual(rotated.read_bytes(), b"")
        self.assertEqual(unknown.read_text(), "keep")
        self.assertEqual(current.stat().st_mode & 0o777, 0o640)

    def test_log_replacement_unsafe_links_and_conflicting_locks_are_protected(self):
        target = self.logs / "syslog"
        target.write_text("history")
        plan = privacy.system_plan("system-logs")
        replacement = self.logs / "replacement"
        replacement.write_text("new history")
        replacement.replace(target)
        with self.assertRaisesRegex(ValueError, "changed"):
            privacy.system_clean("system-logs", plan["token"])
        plan = privacy.system_plan("system-logs")
        with target.open() as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                privacy.system_clean("system-logs", plan["token"])
        other = self.home / "sensitive"
        other.write_text("keep")
        (self.logs / "messages").symlink_to(other)
        (self.logs / "daemon.log").hardlink_to(other)
        self.assertNotIn(str(other), json.dumps(privacy.system_plan("system-logs")["files"]))
        self.assertEqual(other.read_text(), "keep")
        self.assertEqual(target.read_text(), "new history")

    def test_journal_action_uses_only_native_rotation_and_vacuum_under_shared_lock(self):
        plan = privacy.system_plan("journals")
        with patch.object(privacy.subprocess, "run") as run:
            privacy.system_clean("journals", plan["token"])
            self.assertEqual(
                run.call_args.args[0], [privacy.JOURNALCTL, "--rotate", "--vacuum-size=1"]
            )
        with privacy.GUARD.operation_lock(), patch.object(privacy.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "already running"):
                privacy.system_clean("journals", plan["token"])
            run.assert_not_called()

    def test_partial_log_failure_is_reported_instead_of_claiming_success(self):
        for name in ("auth.log", "syslog"):
            (self.logs / name).write_text("history")
        token = privacy.system_plan("system-logs")["token"]
        truncate = os.ftruncate
        calls = []

        def partial(fd, size):
            calls.append(fd)
            if len(calls) == 2:
                raise OSError("fixture write failure")
            truncate(fd, size)

        output = io.StringIO()
        with (
            patch.object(privacy.os, "geteuid", return_value=0),
            patch.object(privacy.sys, "argv", ["privacy", "root-clean", "system-logs", token]),
            patch.object(privacy.os, "ftruncate", side_effect=partial),
            contextlib.redirect_stdout(output),
        ):
            self.assertEqual(privacy.main(), 1)
        self.assertIn(
            "Some entries may already have been cleared", json.loads(output.getvalue())["error"]
        )
        self.assertEqual((self.logs / "auth.log").read_bytes(), b"")
        self.assertEqual((self.logs / "syslog").read_text(), "history")

    def test_native_browser_database_errors_are_not_silently_reported_as_success(self):
        _, history = self.chromium()
        list(privacy.browser_cleaners())
        from bleachbit import Command

        def failed(path):
            raise sqlite3.DatabaseError("fixture schema failure")

        command = Command.Function(str(history), failed, "History")
        output = io.StringIO()
        with (
            patch.object(privacy, "browser_commands", return_value=[command]),
            patch.object(privacy, "browser_running", return_value=False),
        ):
            plan = privacy.browser_action("browser:chromium:history")
            with (
                patch.object(privacy.sys, "argv", ["privacy", "clean", plan["id"], plan["token"]]),
                contextlib.redirect_stdout(output),
            ):
                self.assertEqual(privacy.main(), 1)
        self.assertIn("fixture schema failure", json.loads(output.getvalue())["error"])

    def test_authentication_cancellation_and_unprivileged_root_actions_cannot_clean(self):
        with patch.object(
            privacy.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 126, "", "cancelled"),
        ):
            with self.assertRaisesRegex(ValueError, "cancelled"):
                privacy.privileged("journals", "reviewed-token")
        with (
            patch.object(privacy.os, "geteuid", return_value=1000),
            patch.object(privacy.sys, "argv", ["privacy", "root-clean", "journals", "token"]),
            patch.object(privacy, "system_clean") as clean,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertEqual(privacy.main(), 1)
            clean.assert_not_called()

    def test_unknown_actions_and_missing_confirmation_cannot_mutate(self):
        for action in ("browser:chromium:passwords", "browser:../../other:history", "unknown"):
            with self.assertRaises(ValueError):
                privacy.browser_action(action)
        with (
            patch.object(privacy.sys, "argv", ["privacy", "clean", "journals"]),
            contextlib.redirect_stderr(io.StringIO()),
            patch.object(privacy, "system_clean") as clean,
        ):
            with self.assertRaises(SystemExit):
                privacy.main()
            clean.assert_not_called()
