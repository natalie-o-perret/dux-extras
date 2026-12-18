import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_backend import backend


class ApplicationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = Path(self.tmp.name) / "old"
        self.new = Path(self.tmp.name) / "new"

    def catalog(self, system, entries):
        path = system / "etc/dux-nix/applications.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(entries))

    def app(self, name, version, repository="editable", build="a"):
        return {
            "repository": repository,
            "name": name,
            "version": version,
            "path": f"/nix/store/{build}-{name}-{version}",
        }

    def test_added_updated_removed_are_grouped_without_dependencies_or_duplicates(self):
        old = [
            self.app("spotify", "1"),
            self.app("editor", "1"),
            self.app("cli", "1", "system"),
        ]
        new = [
            self.app("pi", "2"),
            self.app("editor", "2"),
            self.app("library", "3"),
            self.app("cli", "2", "system"),
        ]
        self.catalog(self.old, old + [old[1]])
        self.catalog(self.new, new + [new[1]])
        executables = {entry["path"] + "/bin" for entry in old + new if entry["name"] != "library"}
        with patch.object(Path, "is_dir", lambda path: str(path) in executables):
            result = backend.application_changes(self.old, self.new)
        self.assertEqual(
            result,
            {
                "system": {
                    "added": [],
                    "updated": [{"name": "cli", "before": "1", "after": "2"}],
                    "removed": [],
                },
                "editable": {
                    "added": [{"name": "pi", "before": "", "after": "2"}],
                    "updated": [{"name": "editor", "before": "1", "after": "2"}],
                    "removed": [{"name": "spotify", "before": "1", "after": ""}],
                },
            },
        )

    def test_rebuilds_are_not_hidden_and_unchanged_apps_stay_out(self):
        self.catalog(self.old, [self.app("editor", "1"), self.app("same", "1")])
        self.catalog(self.new, [self.app("editor", "1", build="b"), self.app("same", "1")])
        with patch.object(Path, "is_dir", return_value=True):
            changes = backend.application_changes(self.old, self.new)["editable"]
        self.assertEqual(changes["updated"], [{"name": "editor", "before": "1", "after": "1"}])
        self.assertEqual(changes["added"], [])
        self.assertEqual(changes["removed"], [])

    def test_desktop_only_applications_are_included(self):
        self.catalog(self.old, [])
        self.catalog(self.new, [self.app("desktop", "1")])
        with (
            patch.object(Path, "is_dir", return_value=False),
            patch.object(Path, "glob", return_value=iter([Path("desktop.desktop")])),
        ):
            changes = backend.application_changes(self.old, self.new)
        self.assertEqual(changes["editable"]["added"][0]["name"], "desktop")

    def test_missing_catalog_never_claims_there_are_no_changes(self):
        with self.assertRaises(FileNotFoundError):
            backend.application_changes(self.old, self.new)

    def test_exactly_the_same_system_has_no_application_changes(self):
        changes = backend.application_changes(self.old, self.old)
        self.assertTrue(all(not apps for group in changes.values() for apps in group.values()))

    def test_invalid_catalogs_fail_instead_of_guessing_ownership(self):
        for entries in (
            {},
            [None],
            [{"name": "missing fields"}],
            [self.app("app", "1", "unknown")],
            [{**self.app("app", "1"), "path": str(Path(self.tmp.name) / "app")}],
            [{**self.app("app", "1"), "version": None}],
        ):
            with self.subTest(entries=entries):
                self.catalog(self.old, entries)
                with self.assertRaises(ValueError):
                    backend.application_catalog(self.old)

    def test_history_does_not_invent_installations_when_ownership_changes(self):
        self.catalog(self.old, [self.app("editor", "1")])
        self.catalog(self.new, [self.app("editor", "1", "system")])
        with patch.object(Path, "is_dir", return_value=True):
            result = backend.application_delta(
                backend.history_catalog(self.old), backend.history_catalog(self.new)
            )
        self.assertEqual(result, {"added": [], "updated": [], "removed": []})

    def test_older_history_uses_saved_menu_and_command_exports_not_the_full_closure(self):
        system = self.old / "sw"
        home = self.old / "etc/profiles/per-user/fixture_user"
        for directory in (system / "bin", home / "bin", system / "share/applications"):
            directory.mkdir(parents=True)
        (system / "bin/editor").symlink_to("/nix/store/a-editor-1.2/bin/editor")
        (home / "bin/editor-alias").symlink_to("/nix/store/a-editor-1.2/bin/editor")
        (home / "bin/helper").symlink_to("/nix/store/b-tool-with-hyphens-3.1/bin/helper")
        (system / "share/applications/gui.desktop").symlink_to(
            "/nix/store/c-gui-2/share/applications/gui.desktop"
        )
        (home / "bin/outside").symlink_to("/outside/the/store")
        apps = backend.exported_applications(self.old)
        self.assertEqual(set(apps), {"editor", "tool-with-hyphens", "gui"})
        self.assertEqual(apps["editor"]["versions"], {"1.2"})
        self.assertEqual(apps["editor"]["paths"], {"/nix/store/a-editor-1.2"})
        self.assertEqual(apps["tool-with-hyphens"]["versions"], {"3.1"})

    def test_missing_older_profiles_are_not_reported_as_empty_app_lists(self):
        with self.assertRaisesRegex(ValueError, "no saved application files"):
            backend.exported_applications(self.old)


if __name__ == "__main__":
    unittest.main()
