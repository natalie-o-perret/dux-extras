"""Reviewed browser traces, native journal vacuuming and recognised system logs."""

import argparse
import contextlib
import fcntl
import glob
import hashlib
import importlib.util
import io
import json
import os
import re
import sqlite3
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree as ET

BLEACHBIT_SHARE = "@bleachbit-share@"
HELPER = "@privacy-helper@"
PKEXEC = "/run/wrappers/bin/pkexec"
JOURNALCTL = "@journalctl@"
LOG_DIR = Path("/var/log")
LOG_OWNER = 0
guard_spec = importlib.util.spec_from_file_location(
    "privacy_guard", Path(__file__).with_name("apply_guard.py")
)
GUARD = importlib.util.module_from_spec(guard_spec)
guard_spec.loader.exec_module(GUARD)
LOG_NAMES = re.compile(
    r"(?:auth\.log|syslog|messages|kern\.log|daemon\.log|debug|boot\.log|dmesg|"
    r"wtmp|btmp|lastlog|faillog|tallylog|lastlog\.migrated|Xorg\.[0-9]+\.log|"
    r"[A-Za-z0-9_-]+\.log)(?:[.-][0-9][0-9A-Za-z_.-]*)?(?:\.(?:gz|xz|zst|bz2|old))?"
)
LOG_FOLDERS = {"gdm", "lightdm", "private", "nginx", "apache2", "httpd", "cups", "audit"}
BROWSER_WARNING = (
    "Close this browser and keep it closed until clearing finishes. Clears only local "
    "history or caches. Bookmarks, passwords, cookies/logins, autofill, security settings, "
    "site data and saved tabs are kept. "
    "Downloaded files, synced/remote history and external backups are kept. "
    "This is not secure erasure."
)
LOG_WARNING = (
    "Permanently removes troubleshooting and audit history for all users. "
    "Includes records written before confirmation. New logs will be created. "
    "Remote logs, external backups and unknown files are kept. This is not secure erasure."
)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def safe_file(path, root, owner):
    path = Path(path)
    if path == root or not path.is_relative_to(root) or path.resolve() != path:
        raise ValueError("Linked or out-of-scope privacy targets are not supported")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != owner or info.st_nlink != 1:
        raise ValueError("Privacy targets must be regular owned files without hard links")
    return [info.st_dev, info.st_ino, info.st_mode, info.st_uid], info


def system_plan(action):
    if action == "journals":
        command = [JOURNALCTL, "--rotate", "--vacuum-size=1"]
        return {
            "id": action,
            "title": "System and user journals",
            "warning": LOG_WARNING
            + " Rotates active journals and vacuums archived journals in the default namespace. "
            "New active journals and other namespaces remain.",
            "command": command,
            "summary": "Administrator access is required. No journal contents are displayed.",
            "token": digest([action, command, Path("/proc/sys/kernel/random/boot_id").read_text()]),
        }
    if action != "system-logs":
        raise ValueError("Choose a supported system privacy action")
    paths = []
    warnings = []
    for folder in [LOG_DIR, *(LOG_DIR / name for name in sorted(LOG_FOLDERS))]:
        if not folder.exists():
            continue
        if folder.resolve() != folder or folder.stat().st_uid != LOG_OWNER:
            warnings.append(f"Skipped linked or non-root log directory: {folder}")
            continue
        for path in sorted(folder.iterdir()):
            if not LOG_NAMES.fullmatch(path.name):
                continue
            try:
                identity, info = safe_file(path, LOG_DIR, LOG_OWNER)
            except (OSError, ValueError):
                warnings.append(f"Skipped unsafe log target: {path}")
                continue
            paths.append({"path": str(path), "identity": identity, "bytes": info.st_size})
    return {
        "id": action,
        "title": "Recognised system log files",
        "warning": LOG_WARNING
        + " Empties recognised files in place, including rotated copies. File ownership and "
        "permissions are kept. Unknown files and the journal directory are not traversed.",
        "summary": f"{len(paths)} recognised log files. " + " ".join(warnings),
        "files": paths,
        "bytes": sum(item["bytes"] for item in paths),
        "token": digest([[item["path"], item["identity"]] for item in paths]),
    }


def system_clean(action, token):
    with GUARD.operation_lock():
        reviewed = system_plan(action)
        if not token or token != reviewed["token"]:
            raise ValueError("Log targets changed. Review them again.")
        if action == "journals":
            subprocess.run(  # noqa: S603 - fixed native journal operation
                reviewed["command"], check=True, capture_output=True, text=True, timeout=180
            )
        else:
            with contextlib.ExitStack() as stack:
                handles = []
                for entry in reviewed["files"]:
                    path = Path(entry["path"])
                    handle = stack.enter_context(
                        os.fdopen(os.open(path, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "wb")
                    )
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    info = os.fstat(handle.fileno())
                    if [info.st_dev, info.st_ino, info.st_mode, info.st_uid] != entry[
                        "identity"
                    ] or info.st_nlink != 1:
                        raise ValueError("Log files changed. Nothing further was cleared.")
                    handles.append(handle)
                for handle in handles:
                    os.ftruncate(handle.fileno(), 0)
                    os.fsync(handle.fileno())
    return {
        "cleaned": action,
        "output": "Reviewed log history cleared. New logs can be written immediately. "
        "This is not secure erasure.",
    }


def browser_cleaners():
    sys.path.insert(0, BLEACHBIT_SHARE)
    import bleachbit  # noqa: PLC0415 - immutable packaged cleaner library, never local plugins

    with (
        tempfile.TemporaryDirectory(prefix="dux-privacy-") as temporary,
        contextlib.redirect_stdout(io.StringIO()),
    ):
        bleachbit.options_dir = temporary
        bleachbit.options_file = str(Path(temporary) / "bleachbit.ini")
        from bleachbit import CleanerML  # noqa: PLC0415
        from bleachbit.Options import options  # noqa: PLC0415

        options.cancel_pending_flush()
        options.close()

        definitions = sorted((Path(BLEACHBIT_SHARE) / "bleachbit/cleaners").glob("*.xml"))
        roots = []
        for path in definitions:
            root = ET.parse(path).getroot()  # noqa: S314 - immutable packaged cleaner definitions
            if (root.findtext("description") or "").strip().lower() == "web browser":
                roots.append(root)
        chromium = next(root for root in roots if root.get("id") == "chromium")
        helium = ET.fromstring(  # noqa: S314 - packaged XML only
            ET.tostring(chromium).decode().replace("chromium", "net.imput.helium")
        )
        helium.set("id", "helium")
        helium.find("label").text = "Helium"
        for running in helium.findall("running"):
            if running.get("type") == "exe":
                running.text = "helium"
        roots.append(helium)
        for root in roots:
            cache_option = root.find("option[@id='cache']")
            if cache_option is not None:
                for value in root.findall("var[@name='base']/value"):
                    if value.text and value.text.startswith("$XDG_CONFIG_HOME/"):
                        ET.SubElement(
                            cache_option,
                            "action",
                            {
                                "command": "delete",
                                "search": "walk.files",
                                "path": value.text.replace(
                                    "$XDG_CONFIG_HOME/", "$XDG_CACHE_HOME/", 1
                                ),
                            },
                        )
            if root.get("id") == "zen":
                ET.SubElement(root, "running", {"type": "exe", "same_user": "true"}).text = "zen"
                ET.SubElement(
                    root, "running", {"type": "exe", "same_user": "true"}
                ).text = "zen-bin"
            for entry in list(root.findall("running")):
                if entry.get("type") == "exe" and entry.text and not entry.text.endswith(".exe"):
                    ET.SubElement(root, "running", entry.attrib).text = (
                        "." + entry.text + "-wrapped"
                    )
            if root.get("id") == "zen":
                for var in root.findall("var"):
                    ET.SubElement(
                        var,
                        "value",
                        {
                            "os": "linux",
                            **({"search": "glob"} if var.get("name") == "profile" else {}),
                        },
                    ).text = "$XDG_CONFIG_HOME/zen" + ("/*" if var.get("name") == "profile" else "")
            for var in root.findall("var"):
                if var.get("name") == "profile":
                    for value in list(var):
                        if value.text and value.text.endswith("/Default"):
                            ET.SubElement(var, "value", {**value.attrib, "search": "glob"}).text = (
                                value.text[:-7] + "Profile *"
                            )
            cleaner = CleanerML.CleanerML(io.BytesIO(ET.tostring(root))).get_cleaner()
            if cleaner.get_name() and cleaner.is_usable():
                yield cleaner


def browser_commands(cleaner, kind):
    from bleachbit import Command  # noqa: PLC0415

    options = {key for key, _ in cleaner.get_options()}
    wanted = {"cache"} if kind == "cache" else {"history", "url_history"}
    commands = []
    for key in sorted(wanted & options):
        for command in cleaner.get_commands(key):
            name = Path(command.path or "").name
            if (
                isinstance(command, Command.Json)
                or "cookies" in name.lower()
                or name.startswith(
                    (
                        "SiteSecurityServiceState",
                        "TransportSecurity",
                        "QuotaManager",
                        "Preferences",
                        "Login Data",
                        "Web Data",
                        "formhistory",
                    )
                )
            ):
                continue
            commands.append(command)
    return list({str(command): command for command in commands}.values())


def browser_plan(cleaner, kind):
    from bleachbit import Command  # noqa: PLC0415

    home = Path.home()
    commands = browser_commands(cleaner, kind)
    records = []
    files = set()
    for command in commands:
        path = Path(command.path) if command.path else None
        if path is None:
            raise ValueError("This browser action is not file-scoped")
        if (
            path is not None
            and path.is_dir()
            and path.resolve() == path
            and path.is_relative_to(home)
            and path != home
            and path.stat().st_uid == os.getuid()
        ):
            info = path.stat()
            identity = [info.st_dev, info.st_ino, info.st_mode, info.st_uid]
        else:
            identity, info = safe_file(path, home, os.getuid())
        records.append([str(command), identity, info.st_size, info.st_mtime_ns])
        files.add(str(path))
        if isinstance(command, Command.Function):
            # shortcut: reject quotes until upstream binds SQLite paths safely.
            if '"' in str(path):
                raise ValueError("Database cleaner paths containing quotes are not supported")
            for suffix in ("-wal", "-shm", "-journal"):
                sidecar = Path(str(path) + suffix)
                if sidecar.exists() or sidecar.is_symlink():
                    identity, info = safe_file(sidecar, home, os.getuid())
                    records.append([str(sidecar), identity, info.st_size, info.st_mtime_ns])
    title = cleaner.get_name() + (" cache" if kind == "cache" else " browsing history")
    value = {
        "id": f"browser:{cleaner.get_id()}:{kind}",
        "title": title,
        "warning": BROWSER_WARNING,
        "summary": f"{len(files)} local targets. Browsing URLs and form values aren't displayed.",
        "files": sorted(files)[:30],
        "available": bool(records),
        "token": digest(records),
    }
    return value, commands


def browser_running(cleaner, commands):
    executables = [(name, same_user) for kind, name, same_user in cleaner.running if kind == "exe"]
    for kind, path, _ in cleaner.running:
        if kind == "pathname" and any(
            os.path.exists(item) for item in glob.glob(os.path.expanduser(os.path.expandvars(path)))
        ):
            return True
    databases = set()
    for command in commands:
        if command.path and (
            str(command.path).endswith(".sqlite") or Path(command.path).name == "History"
        ):
            info = Path(command.path).stat()
            databases.add((info.st_dev, info.st_ino))
    for process in Path("/proc").glob("[0-9]*"):
        try:
            if process.name == str(os.getpid()):
                continue
            same_user = process.stat().st_uid == os.getuid()
            names = set()
            with contextlib.suppress(OSError):
                names.add((process / "exe").readlink().name.removesuffix(" (deleted)"))
            with contextlib.suppress(OSError):
                names.add((process / "comm").read_text().strip())
            if any(
                name in names and (same_user or not only_user) for name, only_user in executables
            ):
                return True
            if not same_user:
                continue
            for descriptor in (process / "fd").iterdir():
                with contextlib.suppress(OSError):
                    info = descriptor.stat()
                    if (info.st_dev, info.st_ino) in databases:
                        return True
        except (OSError, PermissionError):
            continue
    return False


def browser_action(action, token=None):
    match = re.fullmatch(r"browser:([a-z0-9_]+):(history|cache)", action)
    if not match:
        raise ValueError("Choose a detected browser privacy action")
    for cleaner in browser_cleaners():
        if cleaner.get_id() != match[1]:
            continue
        plan, commands = browser_plan(cleaner, match[2])
        if browser_running(cleaner, commands):
            raise ValueError("Close this browser before reviewing or clearing its traces")
        if token is None:
            return plan
        if not token or token != plan["token"]:
            raise ValueError("Browser files changed. Review the action again.")
        from bleachbit import Command  # noqa: PLC0415

        # Native SQLite cleaners must propagate errors, not silently report partial success.
        for command in commands:
            if isinstance(command, Command.Function):
                command.func(command.path)
            else:
                list(command.execute(True))
        return {
            "cleaned": action,
            "output": "Reviewed local browser traces cleared. Bookmarks, passwords, "
            "cookies/logins, saved tabs and downloaded files were kept.",
        }
    raise ValueError("This browser cleaner is unavailable")


def scan():
    actions = [
        {
            "id": action,
            "title": title,
            "warning": LOG_WARNING
            + " Administrator access is required to review and clear these logs.",
            "available": Path(PKEXEC).is_file() and Path(HELPER).is_file(),
        }
        for action, title in (
            ("journals", "System and user journals"),
            ("system-logs", "Recognised system log files"),
        )
    ]
    warnings = [
        "Browser detection uses the packaged browser cleaners, plus Helium and NixOS Zen. "
        "Custom or unknown profiles may be omitted. Settings, saved tabs, site data and "
        "remote/synced copies remain. Other journal namespaces, unknown logs, shell "
        "history and AI conversations aren't cleared."
    ]
    for cleaner in browser_cleaners():
        for kind in ("history", "cache"):
            try:
                plan, commands = browser_plan(cleaner, kind)
                if plan["available"]:
                    running = browser_running(cleaner, commands)
                    actions.append(
                        {
                            "id": plan["id"],
                            "title": plan["title"],
                            "available": not running,
                            "warning": ("Close this browser first. " if running else "")
                            + plan["summary"]
                            + " "
                            + BROWSER_WARNING,
                        }
                    )
            except (OSError, ValueError) as error:
                warnings.append(cleaner.get_name() + ": " + str(error))
    return {"actions": actions, "warnings": warnings}


def privileged(action, token=None):
    command = [PKEXEC, HELPER, "root-clean" if token is not None else "root-preview", action]
    if token is not None:
        command.append(token)
    result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=240)  # noqa: S603 - fixed helper and allowlisted actions
    if not result.stdout.strip():
        raise ValueError("Administrator authentication was cancelled or the privacy helper failed")
    value = json.loads(result.stdout)
    if value.get("error"):
        raise ValueError(value["error"])
    if result.returncode:
        raise ValueError("The privileged privacy helper failed. Nothing further was cleared.")
    return value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "operation", choices=("scan", "preview", "clean", "root-preview", "root-clean")
    )
    parser.add_argument("action", nargs="?")
    parser.add_argument("token", nargs="?")
    args = parser.parse_args()
    if (
        (args.operation == "scan" and (args.action or args.token))
        or (args.operation != "scan" and not args.action)
        or (args.operation.endswith("clean") and not args.token)
        or (not args.operation.endswith("clean") and args.token)
    ):
        parser.error("Use scan, preview ACTION, or clean ACTION TOKEN")
    try:
        if args.operation.startswith("root-"):
            if os.geteuid() != 0:
                raise PermissionError("Administrator authentication is required")
            value = (
                system_clean(args.action, args.token)
                if args.operation == "root-clean"
                else system_plan(args.action)
            )
        elif args.operation == "scan":
            value = scan()
        elif args.action in ("journals", "system-logs"):
            value = privileged(args.action, args.token if args.operation == "clean" else None)
        else:
            value = browser_action(args.action, args.token if args.operation == "clean" else None)
        print(json.dumps(value), flush=True)
        return 0
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        sqlite3.Error,
        subprocess.SubprocessError,
    ) as error:
        print(
            json.dumps(
                {
                    "error": str(error)
                    + (
                        " Some entries may already have been cleared. Review again before retrying."
                        if args.operation.endswith("clean")
                        else ""
                    )
                }
            ),
            flush=True,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
