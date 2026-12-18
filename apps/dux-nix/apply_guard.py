"""Authenticated NixOS activation and saved-version deletion with native disk checks."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

EXECUTOR = "@executor@"
REBUILD = "/run/current-system/sw/bin/nixos-rebuild"
LOCK_FILE = Path("/run/dux-nix-apply.lock")
PROFILES_DIR = Path("/nix/var/nix/profiles")
CURRENT = Path("/run/current-system")
BOOTED = Path("/run/booted-system")
NIX_ENV = "@nix-env@"


def generation_paths(directory):
    return {
        int(path.name[7:-5]): path
        for path in directory.glob("system-*-link")
        if re.fullmatch(r"system-[1-9][0-9]*-link", path.name) and path.is_symlink()
    }


def generation_snapshot(directory=PROFILES_DIR, current=CURRENT, booted=BOOTED):
    selected = directory / "system"
    running, startup, next_boot = current.resolve(), booted.resolve(), selected.resolve()
    entries = []
    for number, path in sorted(generation_paths(directory).items(), reverse=True):
        info = path.lstat()
        target = path.resolve()
        reasons = []
        if target == running:
            reasons.append("Current system")
        if target == startup:
            reasons.append("Used at last startup")
        if target == next_boot:
            reasons.append("Selected for next boot")
        entries.append(
            {
                "number": number,
                "created": datetime.fromtimestamp(info.st_mtime, timezone.utc).isoformat(),
                "system": str(target),
                "running": target == running,
                "booted": target == startup,
                "selected": target == next_boot,
                "available": path.is_dir(),
                "deletable": not reasons,
                "protectionReason": ", ".join(reasons),
                "identity": [info.st_ino, info.st_mtime_ns],
            }
        )
    return {
        "running": str(running),
        "booted": str(startup),
        "selected": str(next_boot),
        "generations": entries,
    }


def generation_preview(numbers, directory=PROFILES_DIR, current=CURRENT, booted=BOOTED):
    if (
        not isinstance(numbers, list)
        or not numbers
        or any(type(n) is not int or n < 1 for n in numbers)
        or len(set(numbers)) != len(numbers)
    ):
        raise ValueError("Choose each saved system version only once")
    if not current.is_dir() or not booted.is_dir() or not (directory / "system").is_dir():
        raise ValueError("The current, startup and next-boot versions couldn't all be verified")
    snapshot = generation_snapshot(directory, current, booted)
    entries = {entry["number"]: entry for entry in snapshot["generations"]}
    numbers = sorted(numbers)
    if any(n not in entries for n in numbers):
        raise ValueError("Saved versions changed. Refresh History and choose them again.")
    if any(not entries[n]["deletable"] for n in numbers):
        raise ValueError("The current, startup and next-boot versions cannot be deleted")
    token = hashlib.sha256(json.dumps([numbers, snapshot], sort_keys=True).encode()).hexdigest()
    return {"numbers": numbers, "token": token, "entries": [entries[n] for n in numbers]}


def output(*args):
    return subprocess.run(  # noqa: S603 - fixed tools on the packaged PATH, no shell
        args,
        check=True,
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout.strip()


def check_disks(fstab):
    for mount in ("/", "/boot"):
        expected = output(
            "findmnt",
            "--fstab",
            "--tab-file",
            str(fstab),
            "--evaluate",
            "--noheadings",
            "--raw",
            "--output",
            "SOURCE",
            "--mountpoint",
            mount,
        )
        actual = output(
            "findmnt",
            "--noheadings",
            "--raw",
            "--output",
            "SOURCE",
            "--mountpoint",
            mount,
        )
        try:
            matches = bool(expected) and "\n" not in expected and os.path.samefile(expected, actual)
        except OSError:
            matches = False
        if not matches:
            raise ValueError(f"Refusing activation: {mount} does not match the built system")


def validate_target(target):
    if not re.fullmatch(r"/nix/store/[a-z0-9]{32}-nixos-system-[^/\s]+", target):
        raise ValueError("Choose the immutable system path returned by Build preview")
    system = Path(target)
    if system.resolve(strict=True) != system or not system.is_dir():
        raise ValueError("The preview path must be a canonical Nix store directory")
    if (
        not (system / "bin/switch-to-configuration").is_file()
        or not (system / "nixos-version").is_file()
    ):
        raise ValueError("The preview is not a NixOS system")
    fstab = (system / "etc/fstab").resolve(strict=True)
    if not str(fstab).startswith("/nix/store/"):
        raise ValueError("The built filesystem settings must be immutable")
    check_disks(fstab)
    return system


@contextmanager
def operation_lock():
    flags = os.O_CREAT | os.O_RDWR | os.O_CLOEXEC | os.O_NOFOLLOW
    with os.fdopen(os.open(LOCK_FILE, flags, 0o600), "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Another dashboard system operation is already running") from error
        yield


def execute(target):
    with operation_lock():
        system = validate_target(target)
        subprocess.run(  # noqa: S603 - fixed local operation on the verified immutable system
            [REBUILD, "switch", "--no-reexec", "--store-path", str(system)],
            check=True,
            env={**os.environ, "NIXOS_NO_CHECK": ""},
        )


def validate_generation_request(target, token):
    if not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token):
        raise ValueError("Review the saved versions before deleting them")
    preview = generation_preview(json.loads(target), PROFILES_DIR, CURRENT, BOOTED)
    if preview["token"] != token:
        raise ValueError("Saved versions or boot choices changed. Review the selection again.")
    return preview


def execute_generation_deletion(target, token):
    with operation_lock():
        active = output(
            "systemctl",
            "list-units",
            "--no-legend",
            "--plain",
            "--state=activating,active",
            "nixos-rebuild-switch-to-configuration.service",
        )
        if active:
            raise ValueError("Another system update is running. Nothing was deleted.")
        validate_generation_request(target, token)
        validate_target(str(CURRENT.resolve()))
        validate_target(str((PROFILES_DIR / "system").resolve()))
        preview = validate_generation_request(target, token)
        subprocess.run(  # noqa: S603 - fixed profile and verified positive generation numbers
            [
                NIX_ENV,
                "--profile",
                str(PROFILES_DIR / "system"),
                "--delete-generations",
                *map(str, preview["numbers"]),
            ],
            check=True,
        )
        try:
            selected = validate_target(str((PROFILES_DIR / "system").resolve()))
            subprocess.run(  # noqa: S603 - native boot-menu refresh, no runtime activation
                [str(selected / "bin/switch-to-configuration"), "boot"],
                check=True,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise ValueError(
                "Saved versions were deleted, but the boot menu couldn't be refreshed. "
                "No garbage collection was run. See Diagnostics before cleaning the Nix store."
            ) from error
        if any((PROFILES_DIR / f"system-{n}-link").is_symlink() for n in preview["numbers"]):
            raise ValueError(
                "Some selected versions were kept. Refresh History before trying again."
            )


def start(target, delete_token=None):
    if delete_token is None:
        validate_target(target)
    else:
        validate_generation_request(target, delete_token)
    unit = "dux-nix-apply-" + uuid.uuid4().hex + ".service"
    command = [
        "systemd-run",
        "--quiet",
        "--wait",
        "--collect",
        "--service-type=exec",
        "--unit=" + unit,
        "--description=Dux NixOS "
        + ("activation" if delete_token is None else "saved-version deletion"),
        "--property=StandardOutput=journal",
        "--property=StandardError=journal",
        "--",
        EXECUTOR,
        "execute" if delete_token is None else "execute-delete-generations",
        target,
    ]
    if delete_token is not None:
        command.append(delete_token)
    result = subprocess.run(  # noqa: S603 - root-owned service, immutable executable and target
        command,
        check=False,
        stdout=sys.stderr,
        stderr=sys.stderr,
    )
    try:
        logs = output("journalctl", "--unit", unit, "--no-pager", "--output=cat", "--lines=150")
        if logs:
            print(logs, file=sys.stderr, flush=True)
    except (OSError, subprocess.SubprocessError):
        print("Could not read the system operation journal", file=sys.stderr, flush=True)
    if result.returncode:
        raise ValueError(f"System operation did not complete successfully. Journal unit: {unit}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action", choices=("start", "execute", "delete-generations", "execute-delete-generations")
    )
    parser.add_argument("target")
    parser.add_argument("token", nargs="?")
    args = parser.parse_args()
    try:
        if os.geteuid() != 0:
            raise PermissionError("System authentication is required")
        if args.action in ("delete-generations", "execute-delete-generations"):
            if args.token is None:
                raise ValueError("Review and confirm the saved versions before deletion")
            if args.action == "delete-generations":
                start(args.target, args.token)
            else:
                execute_generation_deletion(args.target, args.token)
        elif args.token is not None:
            raise ValueError("Activation does not accept a deletion token")
        elif args.action == "start":
            start(args.target)
        else:
            execute(args.target)
        return 0
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
