"""Local NixOS status, build preview and explicitly authenticated activation."""

import argparse
import configparser
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from contextlib import suppress
from datetime import datetime, timezone
from pathlib import Path


def load_configuration():
    path = Path(os.environ.get("DUX_NIX_CONFIG", "/etc/dux-nix/config.json"))
    try:
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError("Expected a configuration object")
        if not isinstance(value.get("checkout"), str) or not Path(value["checkout"]).is_absolute():
            raise ValueError("checkout must be an absolute path")
        if not isinstance(value.get("homeManagerUser"), str) or not re.fullmatch(
            r"[A-Za-z_][A-Za-z0-9_-]*", value["homeManagerUser"]
        ):
            raise ValueError("Invalid Home Manager user")
        profiles = value.get("profiles")
        if (
            not isinstance(profiles, dict)
            or not profiles
            or not all(
                isinstance(name, str)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", name)
                and isinstance(label, str)
                and label
                for name, label in profiles.items()
            )
        ):
            raise ValueError("profiles must map configuration names to display names")
        for field in (
            "configurationDirectory",
            "packagesDirectory",
            "homeSource",
            "editableDirectory",
        ):
            relative = value.get(field)
            if (
                not isinstance(relative, str)
                or Path(relative).is_absolute()
                or ".." in Path(relative).parts
            ):
                raise ValueError(f"{field} must stay inside the checkout")
        if not value["homeSource"].endswith(".nix"):
            raise ValueError("homeSource must name a Nix file")
        source_input = value.get("sourceInput")
        if source_input is not None and (
            not isinstance(source_input, str)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", source_input)
        ):
            raise ValueError("Invalid sourceInput")
        return value
    except (OSError, ValueError, TypeError) as error:
        return {
            "checkout": "/nonexistent/dux-nix",
            "homeManagerUser": "",
            "profiles": {},
            "configurationDirectory": "",
            "packagesDirectory": "",
            "homeSource": "",
            "editableDirectory": "",
            "sourceInput": None,
            "error": f"Dashboard configuration unavailable: {error}",
        }


CONFIGURATION = load_configuration()
PROFILES = CONFIGURATION["profiles"]
ROOT = Path(CONFIGURATION["checkout"])
CURRENT = Path("/run/current-system")
PROFILES_DIR = Path("/nix/var/nix/profiles")
BOOTED = Path("/run/booted-system")
PKEXEC = Path("/run/wrappers/bin/pkexec")
APPLY_HELPER = "@apply-helper@"
PACKAGE_ATTRIBUTE = r"[A-Za-z_][A-Za-z0-9_'\-]*(?:\.[A-Za-z_][A-Za-z0-9_'\-]*)*"
guard_spec = importlib.util.spec_from_file_location(
    "dux_nix_guard", Path(__file__).with_name("apply_guard.py")
)
GUARD = importlib.util.module_from_spec(guard_spec)
guard_spec.loader.exec_module(GUARD)


def run(*args, timeout=15):
    result = subprocess.run(  # noqa: S603 - internal argv only, no shell
        args,
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C.UTF-8", "NO_COLOR": "1"},
    )
    return result.stdout.strip()


def git(repo, *args):
    return run("git", "-C", str(repo), *args)


def unified_checkout(root):
    return configuration_repo(root).resolve() == package_repo(root).resolve()


def configuration_repo(root):
    return root / CONFIGURATION["configurationDirectory"]


def package_repo(root):
    return root / CONFIGURATION["packagesDirectory"]


def home_source(root):
    return CONFIGURATION["homeSource"]


def message(error):
    detail = getattr(error, "stderr", None)
    return (detail.strip() if isinstance(detail, str) and detail.strip() else str(error))[-4000:]


def repository(path):
    result = {"name": path.name, "path": str(path)}
    try:
        if Path(git(path, "rev-parse", "--show-toplevel")).resolve() != path.resolve():
            raise ValueError("Not a separate Git checkout")
        result["revision"] = git(path, "rev-parse", "HEAD")
        result["branch"] = git(path, "rev-parse", "--abbrev-ref", "HEAD")
        changes = git(path, "status", "--porcelain", "--untracked-files=normal").splitlines()
        result["changes"] = len(changes)
        result["untracked"] = sum(line.startswith("??") for line in changes)
        result["fingerprint"] = hashlib.sha256(
            git(path, "diff", "HEAD", "--binary", "--no-ext-diff", "--no-textconv").encode()
        ).hexdigest()
        try:
            ahead, behind = git(
                path, "rev-list", "--left-right", "--count", "HEAD...refs/remotes/origin/main"
            ).split()
            result.update(ahead=int(ahead), behind=int(behind))
            result["commits"] = git(
                path, "log", "-8", "--format=%h %s", "HEAD..refs/remotes/origin/main"
            ).splitlines()
            result["upstreamRevision"] = git(path, "rev-parse", "refs/remotes/origin/main")
        except subprocess.CalledProcessError:
            result["upstreamError"] = "No cached origin/main. Check upstream to fetch it."
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result["error"] = message(error)
    return result


def flake_inputs(repo):
    lock = json.loads((repo / "flake.lock").read_text())
    nodes, root = lock["nodes"], lock["root"]
    if not isinstance(nodes, dict) or not isinstance(nodes[root], dict):
        raise ValueError("Invalid flake lock graph")

    def resolve(reference, seen=frozenset()):
        marker = json.dumps(reference)
        if marker in seen:
            raise ValueError("Circular flake input reference")
        seen = seen | {marker}
        if isinstance(reference, str):
            return nodes[reference]
        if (
            not isinstance(reference, list)
            or not reference
            or not all(isinstance(p, str) for p in reference)
        ):
            raise ValueError("Invalid flake input reference")
        node = nodes[root]
        for part in reference:
            node = resolve(node["inputs"][part], seen)
        return node

    result = []
    for name, reference in sorted(nodes[root].get("inputs", {}).items()):
        node = resolve(reference)
        if not isinstance(node, dict) or not isinstance(node.get("locked"), dict):
            raise ValueError("Missing locked flake source")
        locked = node["locked"]
        original = node.get("original", locked)
        if not isinstance(original, dict):
            raise ValueError("Invalid declared flake source")
        kind = original.get("type", "")
        if kind in ("github", "gitlab", "sourcehut"):
            source = f"{kind}:{original['owner']}/{original['repo']}"
        else:
            source = original.get("url") or original.get("path") or original.get("id") or kind
        result.append(
            {
                "name": name,
                "source": source,
                "ref": original.get("ref", ""),
                "revision": locked.get("rev") or locked.get("narHash") or "Not recorded",
                "updated": datetime.fromtimestamp(locked["lastModified"], timezone.utc)
                .date()
                .isoformat()
                if type(locked.get("lastModified")) is int
                else "",
                "follows": "/".join(reference) if isinstance(reference, list) else "",
                "flake": node.get("flake", True),
            }
        )
    return result


def verify_devices(devices):
    for mount in ("/", "/boot"):
        actual = run(
            "findmnt", "--noheadings", "--raw", "--output", "SOURCE", "--mountpoint", mount
        )
        if not os.path.samefile(devices[mount], actual):
            raise ValueError(f"{mount} does not match the profile")


def installed(current):
    try:
        text = (current / "etc/dux-nix/installed.json").read_text()
    except FileNotFoundError:
        return {}, ""
    except OSError as error:
        return {}, f"Cannot read installed provenance: {message(error)}"
    try:
        value = json.loads(text)
        if not isinstance(value, dict) or value.get("profile") not in PROFILES:
            raise ValueError("Unknown installed laptop profile")
        verify_devices(value["devices"])
        return value, ""
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        return {}, f"Cannot verify this laptop: {message(error)}"


def checkout_profile(repo):
    expression = (
        'hosts: builtins.mapAttrs (_: host: { "/" = host.config.fileSystems."/".device; '
        '"/boot" = host.config.fileSystems."/boot".device; }) hosts'
    )
    try:
        candidates = json.loads(
            run(
                "nix",
                "eval",
                "--offline",
                "--json",
                "--no-update-lock-file",
                f"{repo}#nixosConfigurations",
                "--apply",
                expression,
                timeout=60,
            )
        )
        matches = []
        for profile in PROFILES:
            if profile not in candidates:
                continue
            try:
                verify_devices(candidates[profile])
                matches.append(profile)
            except (OSError, KeyError, ValueError, subprocess.SubprocessError):
                continue
        if len(matches) != 1:
            raise ValueError("Expected exactly one checkout profile matching both mounted disks")
        return matches[0], ""
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        return "", f"Cannot verify a preview profile: {message(error)}"


def public_pin(repo):
    lock = json.loads((repo / "flake.lock").read_text())
    nodes = lock["nodes"]
    node = nodes[lock["root"]]["inputs"][CONFIGURATION["sourceInput"]]
    return nodes[node]["locked"]["rev"]


def generation_paths(directory):
    return GUARD.generation_paths(directory)


def closure_diff(old, new):
    output = run("nix", "store", "diff-closures", str(old), str(new), timeout=120)
    return re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", output)


def application_catalog(system):
    entries = json.loads((Path(system) / "etc/dux-nix/applications.json").read_text())
    if not isinstance(entries, list):
        raise ValueError("Invalid application list")
    result = {name: {} for name in ("system", "editable")}
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or any(
                not isinstance(entry.get(key), str)
                for key in ("repository", "name", "version", "path")
            )
            or entry["repository"] not in result
            or not entry["name"]
            or Path(entry["path"]).parent != Path("/nix/store")
        ):
            raise ValueError("Invalid application entry")
        path = Path(entry["path"])
        if not (path / "bin").is_dir() and not any((path / "share/applications").glob("*.desktop")):
            continue
        app = result[entry["repository"]].setdefault(
            entry["name"], {"versions": set(), "paths": set()}
        )
        app["versions"].add(entry["version"])
        app["paths"].add(entry["path"])
    return result


def application_delta(before, after):
    result = {category: [] for category in ("added", "updated", "removed")}
    for name in sorted(before.keys() | after.keys(), key=str.casefold):
        previous, following = before.get(name), after.get(name)
        if previous == following:
            continue
        category = "added" if previous is None else "removed" if following is None else "updated"
        result[category].append(
            {
                "name": name,
                "before": ", ".join(sorted(previous["versions"])) if previous else "",
                "after": ", ".join(sorted(following["versions"])) if following else "",
            }
        )
    return result


def application_changes(old, new):
    if Path(old).resolve() == Path(new).resolve():
        return {repo: application_delta({}, {}) for repo in ("system", "editable")}
    before, after = application_catalog(old), application_catalog(new)
    return {repo: application_delta(before[repo], after[repo]) for repo in before}


def history_catalog(system):
    result = {}
    for group in application_catalog(system).values():
        for name, app in group.items():
            entry = result.setdefault(name, {"versions": set(), "paths": set()})
            entry["versions"].update(app["versions"])
            entry["paths"].update(app["paths"])
    return result


def exported_applications(system):
    profiles = [
        Path(system) / "sw",
        Path(system) / "etc/profiles/per-user" / CONFIGURATION["homeManagerUser"],
    ]
    if not any(profile.is_dir() for profile in profiles):
        raise ValueError("This version has no saved application files")
    result = {}
    for profile in profiles:
        for pattern in ("bin/*", "sbin/*", "share/applications/*.desktop"):
            for exported in profile.glob(pattern):
                path = exported.resolve()
                if len(path.parts) < 4 or path.parts[:3] != ("/", "nix", "store"):
                    continue
                store_path = Path(*path.parts[:4])
                _, separator, package = store_path.name.partition("-")
                if not separator:
                    continue
                # Nix splits a derivation name at the first hyphen followed by a digit.
                parsed = re.fullmatch(r"(.+?)-(?=[0-9])(.+)", package)
                name, version = parsed.groups() if parsed else (package, "")
                app = result.setdefault(name, {"versions": set(), "paths": set()})
                app["versions"].add(version)
                app["paths"].add(str(store_path))
    return result


def generations(directory=PROFILES_DIR, current=CURRENT, booted=BOOTED):
    entries = GUARD.generation_snapshot(directory, current, booted)["generations"]
    available = {entry["number"] for entry in entries if entry["available"]}
    result = []
    for entry in entries:
        number, target = entry["number"], Path(entry["system"])
        try:
            metadata = json.loads((target / "etc/dux-nix/installed.json").read_text())
            if not isinstance(metadata, dict):
                metadata = {}
        except (OSError, ValueError):
            metadata = {}
        result.append(
            {
                **entry,
                "previous": max((n for n in available if n < number), default=None),
                "privateRevision": metadata.get("privateRevision"),
                "publicRevision": metadata.get("publicRevision"),
            }
        )
    return result


def generation_deletion_preview(numbers):
    return GUARD.generation_preview(numbers, PROFILES_DIR, CURRENT, BOOTED)


def delete_generations(numbers, token):
    plan = generation_deletion_preview(numbers)
    if not isinstance(token, str) or token != plan["token"]:
        raise ValueError("Saved versions changed. Review the selection again.")
    support = apply_support()
    if not support["canApply"]:
        raise ValueError(support["applySupportError"])
    subprocess.run(  # noqa: S603 - native authentication, fixed helper, reviewed numbers only
        [str(PKEXEC), APPLY_HELPER, "delete-generations", json.dumps(plan["numbers"]), token],
        check=True,
        stdout=sys.stderr,
        stderr=sys.stderr,
    )
    if any((PROFILES_DIR / f"system-{number}-link").is_symlink() for number in plan["numbers"]):
        raise ValueError("Some selected versions were kept. Refresh History before trying again.")
    return plan["numbers"]


def generation_diff(number, directory=PROFILES_DIR):
    paths = generation_paths(directory)
    if type(number) is not int or number < 1 or number not in paths:
        raise ValueError("Choose a saved system version")
    previous = max((n for n in paths if n < number and paths[n].is_dir()), default=None)
    if previous is None:
        raise ValueError("No earlier saved version is available to compare")
    old, new = paths[previous].resolve(), paths[number].resolve()
    for path in (old, new):
        if not str(path).startswith("/nix/store/") or not path.is_dir():
            raise ValueError("The files for this system version are no longer available")
    applications, notice, error = None, "", ""
    try:
        try:
            before, after = history_catalog(old), history_catalog(new)
        except FileNotFoundError:
            before, after = exported_applications(old), exported_applications(new)
            notice = "Older system version: this list may not include every app change."
        applications = application_delta(before, after)
    except (OSError, ValueError) as failure:
        notice = "App changes aren't available for this version. Details are in Diagnostics."
        error = message(failure)
    return {
        "number": number,
        "previous": previous,
        "diff": closure_diff(old, new),
        "applications": applications,
        "notice": notice,
        "applicationsError": error,
    }


def apply_support():
    if not PKEXEC.is_file() or not Path(APPLY_HELPER).is_file():
        return {
            "canApply": False,
            "applySupportError": "Authentication or the packaged apply helper is unavailable.",
        }
    try:
        active = run(
            "systemctl",
            "list-units",
            "--no-legend",
            "--plain",
            "--state=activating,active",
            "dux-nix-apply-*.service",
            "nixos-rebuild-switch-to-configuration.service",
        )
        return {
            "canApply": not bool(active),
            "applyInProgress": bool(active),
            "applySupportError": "A system operation is already running." if active else "",
        }
    except (OSError, subprocess.SubprocessError) as error:
        return {
            "canApply": False,
            "applySupportError": "Cannot check active system updates: " + message(error),
        }


def apply_preview(target, current=CURRENT):
    system = Path(target)
    if system.parent != Path("/nix/store") or not system.is_dir():
        raise ValueError("Build a system preview before applying it")
    if system.resolve() == current.resolve():
        raise ValueError("This preview is already running")
    support = apply_support()
    if not support["canApply"]:
        raise ValueError(support["applySupportError"])
    subprocess.run(  # noqa: S603 - native authentication, fixed helper, immutable target only
        [str(PKEXEC), APPLY_HELPER, "start", str(system)],
        check=True,
        stdout=sys.stderr,
        stderr=sys.stderr,
    )
    if current.resolve() != system:
        raise ValueError(
            "Activation finished without selecting the preview. Check the command details."
        )
    return str(system)


def status(root=ROOT, current=CURRENT):
    recovery_error = ""
    try:
        recovered = recover_package_save(root)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as failure:
        recovered = False
        recovery_error = "An interrupted package save needs attention: " + message(failure)
    info, error = installed(current)
    missing_provenance = not info and not error
    paths = list(dict.fromkeys([configuration_repo(root), package_repo(root)]))
    repos = [repository(path) for path in paths]
    for repo, path in zip(repos, paths, strict=True):
        try:
            repo["inputs"] = flake_inputs(path)
        except (OSError, KeyError, TypeError, ValueError, OverflowError) as failure:
            repo["inputs"] = []
            repo["inputsError"] = "Couldn't read this flake's saved sources: " + message(failure)
    profile = info.get("profile", "")
    if missing_provenance and not repos[0].get("error"):
        profile, error = checkout_profile(configuration_repo(root))
    result = {
        "profile": profile,
        "machine": PROFILES.get(profile, "Profile not verified"),
        "machineError": error or CONFIGURATION.get("error", ""),
        "packageSaveError": recovery_error,
        "packageSaveRecovered": recovered,
        "setupNotice": (
            "Installed revisions were not recorded for this generation. "
            "Build preview uses the checkout profile verified against both mounted disks. "
            "Rebuilding with the dashboard integration enables source tracking."
            if missing_provenance
            else ""
        ),
        "running": {**info, "system": str(current.resolve())},
        "selectedSystem": str(Path("/nix/var/nix/profiles/system").resolve()),
        "bootedSystem": str(Path("/run/booted-system").resolve()),
        "repositories": repos,
        "localPublic": not unified_checkout(root) and (root / "editable/flake.nix").is_file(),
    }
    try:
        result["generations"] = generations(current=current)
    except (OSError, ValueError, RuntimeError) as error:
        result["generations"] = []
        result["timelineError"] = message(error)
    try:
        if not unified_checkout(root):
            result["publicPin"] = public_pin(configuration_repo(root))
    except (OSError, KeyError, TypeError, ValueError) as error:
        result["pinError"] = f"Cannot read private checkout's public pin: {error}"
    result["canBuild"] = not (
        result["machineError"]
        or recovery_error
        or result.get("pinError")
        or result["repositories"][0].get("error")
    )
    if recovered:
        result["setupNotice"] += " An interrupted package save was rolled back."
    result.update(apply_support())
    result["canDeleteGenerations"] = (
        bool(result.get("canApply"))
        and not result.get("timelineError")
        and current.is_dir()
        and BOOTED.is_dir()
        and (PROFILES_DIR / "system").is_dir()
    )
    return result


def check_upstream(root=ROOT):
    errors = []
    paths = list(dict.fromkeys([configuration_repo(root), package_repo(root)]))
    for repo in paths:
        if repo == package_repo(root) and not repo.exists():
            continue
        try:
            url = git(repo, "remote", "get-url", "origin")
            if not url.startswith("https://"):
                raise ValueError("Only HTTPS remotes are supported")
            run(
                "git",
                "-C",
                str(repo),
                "fetch",
                "--no-tags",
                "origin",
                "refs/heads/main:refs/remotes/origin/main",
                timeout=60,
            )
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            errors.append(f"{repo.name}: {message(error)}")
    return errors


def prepare_update(root=ROOT, current=CURRENT):
    before = status(root, current)
    if not before["canBuild"]:
        raise ValueError(before["machineError"] or before.get("pinError") or "Checkout unavailable")
    repo = configuration_repo(root)
    url = git(repo, "remote", "get-url", "origin")
    if not url.startswith("https://"):
        raise ValueError("Only HTTPS remotes are supported")
    run(
        "git",
        "-C",
        str(repo),
        "fetch",
        "--no-tags",
        "origin",
        "refs/heads/main:refs/remotes/origin/main",
        timeout=60,
    )
    revision = git(repo, "rev-parse", "refs/remotes/origin/main")
    with tempfile.TemporaryDirectory(prefix="dux-nix-update-") as temporary:
        snapshot = Path(temporary) / "configuration"
        run(
            "git",
            "clone",
            "--no-hardlinks",
            "--no-checkout",
            "--",
            str(repo),
            str(snapshot),
            timeout=60,
        )
        git(snapshot, "-c", "core.hooksPath=/dev/null", "checkout", "--detach", revision)
        # Only the published public input is refreshed, never the user's working copy.
        if not unified_checkout(root):
            run(
                "nix",
                "flake",
                "update",
                CONFIGURATION["sourceInput"],
                "--flake",
                str(snapshot),
                timeout=180,
            )
        preview = build(root, current, source=snapshot)
        preview["preparedUpdate"] = True
        preview["privateRevision"] = revision
        if not unified_checkout(root):
            preview["publicRevision"] = public_pin(snapshot)
        return preview


def local_public_flags(root):
    if unified_checkout(root):
        return ["--no-update-lock-file"]
    public = package_repo(root)
    return (
        ["--no-write-lock-file", "--override-input", CONFIGURATION["sourceInput"], f"path:{public}"]
        if (public / "flake.nix").is_file()
        else ["--no-update-lock-file"]
    )


SOURCE_FILE = r"(?:[A-Za-z0-9_-][A-Za-z0-9_.-]*/)*[A-Za-z0-9_-][A-Za-z0-9_.-]*\.nix"
MODULE_PACKAGES = """value: let
  walk = active: value:
    if (value._type or "") == "if" then walk (active && value.condition) value.content
    else if (value._type or "") == "merge" then builtins.concatMap (walk active) value.contents
    else if (value._type or "") == "override" then walk active value.content
    else if value ? home.packages then [{
      inherit active; packages = value.home.packages; content = value;
    }]
    else [];
  found = walk true (value.config or value);
in assert builtins.length found == 1; builtins.head found"""


def package_list(text):
    blocks = list(
        re.finditer(
            r"(?m)^(?P<indent> +)home\.packages = with pkgs; \[\n(?P<body>.*?)^(?P=indent)\];",
            text,
            re.DOTALL,
        )
    )
    if len(blocks) != 1:
        raise ValueError("Expected one explicit home.packages list in the public module")
    block = blocks[0]
    attributes = []
    for line in block["body"].splitlines():
        value = line.split("#", 1)[0].strip()
        if not value:
            continue
        if not re.fullmatch(PACKAGE_ATTRIBUTE, value):
            raise ValueError("This package list contains expressions and can't be changed safely.")
        attributes.append(value)
    return block, attributes


def package_source(root, source=None):
    source = source or home_source(root)
    if not isinstance(source, str) or not re.fullmatch(SOURCE_FILE, source):
        raise ValueError("Choose a tracked public package source")
    repo = package_repo(root)
    directory = Path(CONFIGURATION["editableDirectory"])
    if not Path(source).is_relative_to(directory):
        raise ValueError("Only shared desktop package sources can be edited")
    if Path(git(repo, "rev-parse", "--show-toplevel")).resolve() != repo.resolve():
        raise ValueError("The public configuration must be a separate Git checkout")
    git(repo, "ls-files", "--error-unmatch", "--", source)
    path = repo / source
    if (
        path.is_symlink()
        or not path.is_file()
        or path.resolve().relative_to(repo.resolve()).as_posix() != source
    ):
        raise ValueError("Refusing to edit a symlink or non-regular configuration file")
    text = path.read_bytes().decode("utf-8")
    block, attributes = package_list(text)
    return path, text, block, attributes


def package_state(root=ROOT):
    _, text, _, attributes = package_source(root)
    repo = package_repo(root)
    fingerprint = hashlib.sha256()
    sources = {}
    for source in sorted(git(repo, "ls-files", "--", "*.nix", "flake.lock").splitlines()):
        path = repo / source
        if not path.is_symlink() and not path.resolve().is_relative_to(repo.resolve()):
            raise ValueError("A public source resolves outside its checkout")
        data = os.readlink(path).encode() if path.is_symlink() else path.read_bytes()
        fingerprint.update(source.encode() + b"\0" + data + b"\0")
        if re.fullmatch(SOURCE_FILE, source) and not path.is_symlink():
            with suppress(ValueError, UnicodeDecodeError):
                sources[source] = package_list(data.decode("utf-8"))[1]
    return {
        "configured": sorted(set(attributes), key=str.casefold),
        "sourcePackages": sources,
        "fingerprint": fingerprint.hexdigest(),
    }


def package_eval(expression, root, *, impure=False):
    expression = expression.replace("@home-user@", json.dumps(CONFIGURATION["homeManagerUser"]))
    return json.loads(
        run(
            "nix",
            "eval",
            "--json",
            *(["--impure"] if impure else []),
            *local_public_flags(root),
            f"{configuration_repo(root)}#nixosConfigurations",
            "--apply",
            expression,
            timeout=120,
        )
    )


def package_source_key(root, profile):
    metadata = json.loads(
        run(
            "nix",
            "flake",
            "metadata",
            "--json",
            *local_public_flags(root),
            str(configuration_repo(root)),
            timeout=120,
        )
    )
    # Git status can touch path-input mtimes without changing their content hash.
    for node in metadata["locks"].get("nodes", {}).values():
        locked = node.get("locked", {})
        if locked.get("type") == "path" and "narHash" in locked:
            locked.pop("lastModified", None)
    return hashlib.sha256(
        json.dumps(
            [
                "catalogue-v2",
                CONFIGURATION,
                profile,
                metadata["path"],
                metadata["locked"],
                metadata["locks"],
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()


def package_catalogue(expression, root, profile):
    key = package_source_key(root, profile)
    cache = (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "dux-nix/package-catalogue.json"
    )
    try:
        saved = json.loads(cache.read_text())
        data = saved["data"]
        if (
            saved["key"] == key
            and isinstance(data, dict)
            and set(data) == {"configured", "catalogues"}
            and isinstance(data["configured"], list)
            and all(isinstance(name, str) for name in data["configured"])
            and isinstance(data["catalogues"], list)
            and all(
                isinstance(app, dict)
                and set(app) == {"name", "repository"}
                and isinstance(app["name"], str)
                and app["repository"] in ("editable", "system")
                for app in data["catalogues"]
            )
        ):
            return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    data = package_eval(expression, root)
    if package_source_key(root, profile) != key:
        raise ValueError("Configuration changed during search. Search again.")
    with suppress(OSError):
        cache.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=cache.parent, delete=False) as output:
            try:
                json.dump({"key": key, "data": data}, output)
                output.flush()
                os.replace(output.name, cache)
            finally:
                Path(output.name).unlink(missing_ok=True)
    return data


def package_context(profile):
    return """hosts: let
      homeUser = @home-user@;
      host = builtins.getAttr @profile@ hosts;
      lib = host.pkgs.lib;
      configuredPackages = builtins.concatMap (entry:
        entry.config.environment.systemPackages
        ++ entry.config.home-manager.users.${homeUser}.home.packages
      ) (builtins.attrValues hosts);
      configured = map lib.getName configuredPackages;
      catalogues = builtins.concatMap (entry: entry.config.duxNix.applicationCatalogue or (
        builtins.fromJSON (builtins.unsafeDiscardStringContext
          (entry.config.environment.etc."dux-nix/applications.json".text or "[]"))
      )) (builtins.attrValues hosts);
    """.replace("@profile@", json.dumps(profile)).replace(
        "@home-user@", json.dumps(CONFIGURATION["homeManagerUser"])
    )


def package_ownership(root, profile):
    return package_catalogue(
        package_context(profile) + "in { configured = lib.unique configured; catalogues = "
        "lib.unique (map (app: { inherit (app) name repository; }) catalogues); }",
        root,
        profile,
    )


def package_module_bindings(root, source_file=None):
    source_file = source_file or home_source(root)
    _, text, _, attributes = package_source(root, source_file)
    source = Path(
        json.loads(
            run(
                "nix",
                "flake",
                "metadata",
                "--json",
                "--no-write-lock-file",
                str(package_repo(root)),
            )
        )["path"]
    )
    if (source / source_file).read_text() != text or len(set(attributes)) != len(attributes):
        raise ValueError("Configuration changed. Refresh the catalogue before editing.")
    names = " ".join(json.dumps(attribute) for attribute in attributes)
    return (
        """
      moduleFile = @home@;
      module = import (builtins.toPath moduleFile);
      argumentsFor = other: (other.config.home-manager.extraSpecialArgs or {}) // {
        pkgs = other.pkgs; inherit lib; config = other.config.home-manager.users.${homeUser};
        osConfig = other.config;
      };
      moduleArguments = if builtins.isFunction module then builtins.functionArgs module else {};
      argsFor = other: let arguments = argumentsFor other;
        in lib.genAttrs (builtins.attrNames moduleArguments)
          (name: arguments.${name} or null);
      args = argsFor host;
      declaredFor = other: if builtins.isFunction module then module (argsFor other) else module;
      declared = declaredFor host;
      modulePackages = @modulePackages@;
      declaredContent = (modulePackages declared).content;
      selectionsFor = other: let chosen = (modulePackages (declaredFor other)).packages;
        in assert builtins.length chosen == @count@;
          builtins.listToAttrs (lib.zipListsWith (name: value: { inherit name value; })
            [@names@] chosen);
      selections = selectionsFor host;
      files = lib.concatMap (group: let
        entries = lib.attrByPath (lib.splitString "." group) {} declaredContent;
        describeFile = name: let
          file = entries.${name};
          position = builtins.unsafeGetAttrPos "source" file;
          textPosition = builtins.unsafeGetAttrPos "text" file;
          value = file.source or file.text or "";
          result = if (position != null && position.file == moduleFile)
            || (textPosition != null && textPosition.file == moduleFile) then {
              inherit group name;
              enablePosition = builtins.unsafeGetAttrPos "enable" file;
              roots = builtins.attrNames (builtins.getContext (toString value));
            } else null;
          attempt = builtins.tryEval (builtins.deepSeq result result);
        in if attempt.success then attempt.value else null;
      in builtins.filter (v: v != null) (map describeFile (builtins.attrNames entries)))
        [ "xdg.dataFile" "xdg.configFile" "home.file" ];
      associations = lib.concatMap (group: let
        entries = lib.attrByPath (lib.splitString "." group) {} declaredContent;
      in lib.mapAttrsToList (name: values: {
        inherit group name values;
        position = builtins.unsafeGetAttrPos name entries;
      }) (lib.filterAttrs (name: values:
        builtins.isList values && builtins.all builtins.isString values
        && builtins.unsafeGetAttrPos name entries != null
        && (builtins.unsafeGetAttrPos name entries).file == moduleFile) entries))
        [ "xdg.mimeApps.defaultApplications" "xdg.mimeApps.associations.added" ];
    """.replace("@home@", json.dumps(str(source / source_file)))
        .replace("@modulePackages@", MODULE_PACKAGES)
        .replace("@count@", str(len(attributes)))
        .replace("@names@", names)
    )


def package_selections(root, profile, source_file=None, known=()):
    source_file = source_file or home_source(root)
    # shortcut: aliases describe current choices, remember removed bindings for custom reinstall.
    values = package_eval(
        package_context(profile)
        + package_module_bindings(root, source_file)
        + """
      names = lib.unique (builtins.attrNames selections ++ @known@);
      describe = attribute: let
        p = selections.${attribute}
          or (lib.attrByPath (lib.splitString "." attribute) null host.pkgs);
        packageFor = other: (selectionsFor other).${attribute}
          or (lib.attrByPath (lib.splitString "." attribute) null other.pkgs);
      in {
        inherit attribute;
        enabled = builtins.hasAttr attribute selections;
        profiles = lib.mapAttrs (_: other: (modulePackages (declaredFor other)).active) hosts;
      } // (if !lib.isDerivation p then { unavailable = true; } else {
        name = lib.getName p;
        path = toString p;
        paths = lib.mapAttrs (_: other: toString (packageFor other)) hosts;
        derivations = lib.mapAttrs (_: other: (packageFor other).drvPath) hosts;
        inherit files associations;
        configArgument = moduleArguments ? config && moduleArguments ? pkgs;
        reason = "";
        details = {
          version = p.version or "";
          description = p.meta.description or "";
          longDescription = p.meta.longDescription or "";
          sourcePosition = p.meta.position or "";
          homepages = lib.toList (p.meta.homepage or []);
          licenses = map (license: if builtins.isString license then license
            else license.fullName or license.spdxId or license.shortName or "Unknown")
            (lib.toList (p.meta.license or []));
        };
        mainProgram = if builtins.isString (p.meta.mainProgram or null)
          then p.meta.mainProgram else "";
      });
      in map describe names
    """.replace("@known@", "[" + " ".join(json.dumps(p["attribute"]) for p in known) + "]"),
        root,
        impure=True,
    )
    result = []
    for value in values:
        if value.pop("unavailable", False):
            previous = next((p for p in known if p["attribute"] == value["attribute"]), None)
            if previous is None:
                continue
            value = previous | value
        if source_file != home_source(root):
            value["source"] = source_file
            value["sourceKey"] = source_file + "::" + value["attribute"]
        result.append(value)
    link_program_files(result, package_source(root, source_file)[1])
    return result


def imported_package_sources(root, profile):
    expression = (
        package_context(profile)
        + package_module_bindings(root)
        + """
      public = builtins.dirOf moduleFile;
      walk = other: seen: path: let
        value = import path;
        arguments = argumentsFor other;
        args = if builtins.isFunction value then lib.genAttrs
          (builtins.attrNames (builtins.functionArgs value))
          (name: arguments.${name} or null) else {};
        declared = if builtins.isFunction value then value args else value;
        imports = builtins.filter (p: builtins.isPath p
          && lib.hasPrefix (public + "/") (toString p)
          && !(builtins.elem (toString p) seen)) (declared.imports or []);
      in [ (lib.removePrefix (public + "/") (toString path)) ]
        ++ lib.concatMap (p: walk other (seen ++ [ (toString path) ]) p) imports;
      in lib.mapAttrs (_: other: lib.unique (walk other [] (builtins.toPath moduleFile))) hosts
    """
    )
    profiles = package_eval(expression, root, impure=True)
    if not isinstance(profiles, dict) or not all(
        isinstance(files, list) and all(isinstance(f, str) for f in files)
        for files in profiles.values()
    ):
        raise ValueError("Invalid public import graph")
    result = {}
    for source in sorted({source for files in profiles.values() for source in files}):
        if source == "home.nix":
            continue
        reachable = {profile: source in files for profile, files in profiles.items()}
        source = (Path(home_source(root)).parent / source).as_posix()
        try:
            package_source(root, source)
        except (ValueError, OSError, subprocess.SubprocessError):
            continue
        result[source] = reachable
    return result


def imported_package_selections(root, profile, known=()):
    result = []
    for source, reachable in imported_package_sources(root, profile).items():
        previous = [p for p in known if p["source"] == source]
        choices = package_selections(root, profile, source, previous)
        for choice in choices:
            choice["profiles"] = {
                name: active and choice["profiles"].get(name, False)
                for name, active in reachable.items()
            }
        result.extend(choices)
    return result


PROGRAM_OPTION = r"programs\.[a-zA-Z_][a-zA-Z0-9_-]*\.enable"
PROTECTED_PROGRAMS = {
    "bash",
    "zsh",
    "fish",
    "nushell",
    "git",
    "ssh",
    "gpg",
    "home-manager",
    "niri",
    "sway",
    "hyprland",
    "dank-material-shell",
    "dank-calendar",
    "dsearch",
}


def program_value_span(text, program):
    position = program["position"]
    lines = text.splitlines(keepends=True)
    if not (
        1 <= position["line"] <= len(lines)
        and 1 <= position["column"] <= len(lines[position["line"] - 1].encode("utf-8"))
    ):
        raise ValueError("The program setting moved. Refresh the catalogue.")
    # Nix reports columns in UTF-8 bytes, not Python character offsets.
    prefix = lines[position["line"] - 1].encode("utf-8")[: position["column"] - 1].decode("utf-8")
    offset = sum(map(len, lines[: position["line"] - 1])) + len(prefix)
    name = program["option"].split(".")[1]
    match = re.match(
        r"(?:(?:programs\.)?" + re.escape(name) + r"\.)?enable\s*=\s*(true|false)\s*;",
        text[offset:],
    )
    if not match or (match[1] == "true") != program["enabled"]:
        raise ValueError("Only a literal program enable setting in home.nix can be changed here")
    return offset + match.start(1), offset + match.end(1)


def program_options(root, profile, known=()):
    _, text, _, attributes = package_source(root)
    expression = (
        package_context(profile)
        + package_module_bindings(root)
        + """
      programs = declared.programs or {};
      describe = name: let
        raw = programs.${name};
        configured = host.config.home-manager.users.${homeUser}.programs.${name} or {};
        p = configured.package or null;
        position = builtins.unsafeGetAttrPos "enable" raw;
        metadata = if lib.isDerivation p then {
          name = lib.getName p;
          path = toString p;
          paths = lib.mapAttrs (_: other:
            toString other.config.home-manager.users.${homeUser}.programs.${name}.package) hosts;
          derivations = lib.mapAttrs (_: other:
            other.config.home-manager.users.${homeUser}.programs.${name}.package.drvPath) hosts;
          inherit files associations;
          configArgument = builtins.functionArgs module ? config;
          mainProgram = if builtins.isString (p.meta.mainProgram or null)
            then p.meta.mainProgram else "";
          userService = configured.systemd.enable or false;
          details = {
            version = p.version or "";
            description = p.meta.description or "";
            longDescription = p.meta.longDescription or "";
            sourcePosition = p.meta.position or "";
            homepages = lib.toList (p.meta.homepage or []);
            licenses = map (license: if builtins.isString license then license
              else license.fullName or license.spdxId or license.shortName or "Unknown")
              (lib.toList (p.meta.license or []));
          };
          removeAttributes = builtins.attrNames (lib.filterAttrs (_: chosen:
            chosen.drvPath == p.drvPath) selections);
        } else null;
        available = builtins.tryEval (builtins.deepSeq metadata metadata);
        value = if builtins.isAttrs raw && builtins.isBool (raw.enable or null)
          && position != null && position.file == moduleFile
          && builtins.all (other:
            (other.config.home-manager.users.${homeUser}.programs.${name}.enable or false)
              == raw.enable
          ) (builtins.attrValues hosts)
        then {
          option = "programs.${name}.enable";
          enabled = raw.enable;
          inherit position;
        } // (if !raw.enable then { unavailable = true; }
              else if available.success && available.value != null then available.value
              else { unavailable = true; }) else null;
        attempt = builtins.tryEval (builtins.deepSeq value value);
      in if attempt.success then attempt.value else null;
      in builtins.filter (p: p != null) (map describe (builtins.attrNames programs))
    """
    )
    values = package_eval(expression, root, impure=True)
    result = []
    for program in values:
        if program.pop("unavailable", False):
            previous_program = next((p for p in known if p["option"] == program["option"]), None)
            # shortcut: unseen disabled modules are skipped, use enabled snapshots to discover them.
            if program["enabled"] or previous_program is None:
                continue
            program = previous_program | program
            program["removeAttributes"] = [
                a for a in previous_program["removeAttributes"] if a in attributes
            ]
        if (
            not re.fullmatch(PROGRAM_OPTION, program["option"])
            or program["option"].split(".")[1] in PROTECTED_PROGRAMS
        ):
            continue
        try:
            program_value_span(text, program)
        except ValueError:
            continue
        program["reason"] = ""
        result.append(program)
    link_program_files(result, text)
    return result


def derivation_graph(roots):
    roots = sorted({p for p in roots if p.startswith("/nix/store/") and p.endswith(".drv")})
    if not roots:
        return {}
    data = json.loads(run("nix", "derivation", "show", "--recursive", *roots, timeout=120))
    data = data.get("derivations", data)
    return {
        Path(name).name: {
            Path(p).name for p in value.get("inputDrvs", value.get("inputs", {}).get("drvs", {}))
        }
        for name, value in data.items()
    }


def depends_on(graph, roots, targets):
    pending = [Path(p).name for p in roots]
    targets = {Path(p).name for p in targets}
    visited = set()
    while pending:
        name = pending.pop()
        if name in targets:
            return True
        if name not in visited:
            visited.add(name)
            pending.extend(graph.get(name, ()))
    return False


def choice_condition(choice):
    if choice.get("option"):
        return "config." + choice["option"]
    return (
        "(builtins.elem (toString (with pkgs; "
        + choice["attribute"]
        + ")) (map toString config.home.packages))"
    )


def choice_key(choice):
    return choice.get("option") or choice.get("sourceKey") or choice["attribute"]


def link_program_files(programs, text):
    files = {(f["group"], f["name"]): f for p in programs for f in p.get("files", [])}
    graph = derivation_graph(r for f in files.values() for r in f["roots"])
    targets = {Path(path).name for p in programs for path in p.get("derivations", {}).values()}
    # An app's build tools don't own its launchers.
    graph = {
        name: set() if name in targets else dependencies for name, dependencies in graph.items()
    }
    for program in programs:
        program["integrations"] = []
        program["mimeFilters"] = []
        program["reason"] = ""
    desktops = {}
    for file in files.values():
        desktop = (
            file["group"] == "xdg.dataFile"
            and file["name"].startswith("applications/")
            and file["name"].endswith(".desktop")
        )
        direct = list(file["roots"])
        if desktop:
            direct += [name for root in file["roots"] for name in graph.get(Path(root).name, ())]
        owners = [
            p
            for p in programs
            if depends_on(
                graph if desktop and p.get("option") else {},
                file["roots"] if p.get("option") else direct,
                p.get("derivations", {}).values(),
            )
        ]
        owners = [
            p
            for p in owners
            if p.get("option")
            or not any(
                p["attribute"] in owner.get("removeAttributes", [])
                for owner in owners
                if owner.get("option")
            )
        ]
        if not owners:
            continue
        choices = [
            {k: p[k] for k in ("option", "attribute", "path", "paths") if k in p} for p in owners
        ]
        condition = " && ".join(choice_condition(p) for p in owners)
        if desktop:
            desktops[file["name"].removeprefix("applications/")] = choices
        name = json.dumps(file["name"]).replace("${", r"\${")
        rule = f"  {file['group']}.{name}.enable = {condition};"
        for program in owners:
            if not program.get("configArgument") or (file["enablePosition"] and rule not in text):
                program["reason"] = (
                    "This app can't be removed safely from the current configuration."
                )
            else:
                program["integrations"].append(
                    {
                        "group": file["group"],
                        "name": file["name"],
                        "rule": rule,
                        "choices": choices,
                    }
                )
    associations = {}
    for program in programs:
        for association in program.get("associations", []):
            key = association["group"], association["name"]
            previous = associations.get(key, {})
            associations[key] = association | {
                "values": sorted(set(association["values"] + previous.get("values", [])))
            }
    for association in associations.values():
        links = [
            {"desktop": desktop, "choices": choices}
            for desktop, choices in desktops.items()
            if desktop in association["values"]
        ]
        if not links:
            continue
        conditions = [
            "(desktop != "
            + json.dumps(link["desktop"]).replace("${", r"\${")
            + " || ("
            + " && ".join(choice_condition(p) for p in link["choices"])
            + "))"
            for link in links
        ]
        entry = association | {
            "prefix": "builtins.filter (desktop: " + " && ".join(conditions) + ") ",
            "links": links,
        }
        for program in programs:
            if any(
                choice_key(program) == choice_key(choice)
                for link in links
                for choice in link["choices"]
            ):
                try:
                    mime_filter_edit(text, entry)
                except ValueError:
                    program["reason"] = (
                        "This app can't be removed safely from the current configuration."
                    )
                else:
                    program["mimeFilters"].append(entry)


def mime_filter_edit(text, entry):
    position = entry["position"]
    lines = text.splitlines(keepends=True)
    if not (
        1 <= position["line"] <= len(lines)
        and 1 <= position["column"] <= len(lines[position["line"] - 1].encode())
    ):
        raise ValueError("The app association moved. Refresh the catalogue.")
    offset = sum(map(len, lines[: position["line"] - 1])) + len(
        lines[position["line"] - 1].encode()[: position["column"] - 1].decode()
    )
    assignment = re.match(r"[^=\n]+?=\s*", text[offset:])
    if not assignment:
        raise ValueError("The app association moved. Refresh the catalogue.")
    start = offset + assignment.end()
    if text.startswith(entry["prefix"], start):
        return start, start, ""
    literal = re.match(
        r'\[(?:\s+|\#[^\n]*\n|/\*.*?\*/|"(?:\\.|[^"\\$]|\$(?!\{))*")*\]', text[start:], re.DOTALL
    )
    if not literal:
        raise ValueError("Only explicit app association lists can be changed safely.")
    return start, start, entry["prefix"]


def check_program_changes(root, profile, updated, programs, changes):
    source_key = package_source_key(root, profile)
    source = Path(
        json.loads(
            run(
                "nix",
                "flake",
                "metadata",
                "--json",
                "--no-write-lock-file",
                str(package_repo(root)),
            )
        )["path"]
    )
    expectations = [
        {
            "option": programs[option].get("option", ""),
            "enabled": enabled,
            "profiles": programs[option].get("profiles", {}),
            "path": programs[option]["path"],
            "paths": programs[option].get("paths", {}),
            "integrations": [
                {k: f[k] for k in ("group", "name", "choices")}
                for f in programs[option].get("integrations", [])
            ],
            "associations": [
                {k: f[k] for k in ("group", "name", "links")}
                for f in programs[option].get("mimeFilters", [])
            ],
        }
        for option, enabled in changes.items()
    ]
    expression = """hosts: let
      homeUser = @home-user@;
      expected = builtins.fromJSON @expected@;
      check = profile: host: builtins.all (entry: let
        hm = host.config.home-manager.users.${homeUser};
        lib = host.pkgs.lib;
        enabled = choice: if (choice.option or "") != ""
          then lib.attrByPath (lib.splitString "." choice.option) false hm
          else builtins.elem (choice.paths.${profile} or choice.path)
            (map toString hm.home.packages);
        paths = map toString (hm.home.packages ++ host.config.environment.systemPackages);
        original = entry.paths.${profile} or entry.path;
        wanted = entry.enabled && (entry.profiles.${profile} or true);
        program = lib.attrByPath (lib.init (lib.splitString "." entry.option)) {} hm;
        present = builtins.elem original paths || (entry.enabled && entry.option != ""
          && builtins.elem (toString program.package) paths);
        integrated = builtins.all (file:
          ((lib.attrByPath (lib.splitString "." file.group) {} hm).${file.name}.enable or false)
            == builtins.all enabled file.choices
        ) entry.integrations;
        associations = builtins.all (entry: let
          actual = (lib.attrByPath (lib.splitString "." entry.group) {} hm).${entry.name} or [];
        in builtins.all (link: builtins.elem link.desktop actual
          == builtins.all enabled link.choices) entry.links
        ) entry.associations;
      in (entry.option == ""
          || lib.attrByPath (lib.splitString "." entry.option) false hm == entry.enabled)
        && present == wanted
        && integrated && associations) expected;
      valid = builtins.all (profile: check profile hosts.${profile}) (builtins.attrNames hosts);
      roots = builtins.concatMap (host: let
        hm = host.config.home-manager.users.${homeUser};
        files = builtins.filter (file: file.enable) (builtins.attrValues hm.home.file);
      in builtins.concatMap (value: builtins.attrNames (builtins.getContext (toString value)))
        (hm.home.packages ++ host.config.environment.systemPackages
          ++ map (file: file.source) files)
      ) (builtins.attrValues hosts);
      in { inherit valid; roots = if valid then roots else []; }
    """.replace("@expected@", json.dumps(json.dumps(expectations)).replace("${", r"\${"))
    with tempfile.TemporaryDirectory(prefix="dux-nix-program-") as temporary:
        staged = Path(temporary) / "public"
        shutil.copytree(source, staged, copy_function=shutil.copyfile, symlinks=True)
        (staged / home_source(root)).write_text(updated)
        evaluation_repo = staged if unified_checkout(root) else configuration_repo(root)
        valid = json.loads(
            run(
                "nix",
                "eval",
                "--json",
                *(
                    ["--no-update-lock-file"]
                    if unified_checkout(root)
                    else [
                        "--no-write-lock-file",
                        "--override-input",
                        CONFIGURATION["sourceInput"],
                        f"path:{staged}",
                    ]
                ),
                f"{evaluation_repo}#nixosConfigurations",
                "--apply",
                expression.replace("@home-user@", json.dumps(CONFIGURATION["homeManagerUser"])),
                timeout=120,
            )
        )
        if valid["valid"]:
            graph = derivation_graph(valid["roots"])
            targets = [
                p
                for option, enabled in changes.items()
                if not enabled
                for p in programs[option].get("derivations", {}).values()
            ]
            if depends_on(graph, valid["roots"], targets):
                raise ValueError(
                    "Another part of the configuration still needs this app. No changes were saved."
                )
    if valid["valid"] is not True:
        raise ValueError(
            "Another configuration still controls this app, or its module can't be changed "
            "independently. No changes were saved."
        )
    if package_source_key(root, profile) != source_key:
        raise ValueError("Configuration changed during verification. No changes were saved.")


def package_candidates(
    attributes,
    root=ROOT,
    *,
    details=False,
    selected=False,
    technical=False,
    program=False,
    source_file=None,
):
    if any(not re.fullmatch(PACKAGE_ATTRIBUTE, value) for value in attributes):
        raise ValueError("Choose a package attribute, not a Nix expression")
    if program and any(not re.fullmatch(PROGRAM_OPTION, value) for value in attributes):
        raise ValueError("Choose a supported program option")
    info = status(root)
    if not info["canBuild"]:
        raise ValueError(
            info["machineError"] or info.get("pinError") or "Configuration unavailable"
        )
    names = " ".join(json.dumps(value) for value in attributes)
    expression = package_context(info["profile"])
    if selected:
        expression += package_module_bindings(root, source_file)
    expression += """describe = attribute: let
        p = @package@;
        value = if lib.isDerivation p && !(p.meta.broken or false) then {
          inherit attribute;
          version = p.version or "";
          description = p.meta.description or "";
        } // lib.optionalAttrs @identity@ {
          outputPath = toString p;
          configuredElsewhere = builtins.any (chosen:
            lib.getName chosen == lib.getName p && chosen.drvPath == p.drvPath
          ) configuredPackages;
          owners = lib.unique (map (app: app.repository)
            (builtins.filter (app: app.name == lib.getName p
              && app.path == toString p) catalogues));
        } // lib.optionalAttrs @details@ {
          longDescription = p.meta.longDescription or "";
          homepages = lib.toList (p.meta.homepage or []);
          licenses = map (license: if builtins.isString license then license
            else license.fullName or license.spdxId or license.shortName or "Unknown")
            (lib.toList (p.meta.license or []));
          sourcePosition = p.meta.position or "";
        } // lib.optionalAttrs @technical@ {
          temporaryCommand = "nix shell '${p.drvPath}^${p.outputName or "out"}'";
        } else null;
        attempt = builtins.tryEval (builtins.deepSeq value value);
      in if attempt.success then attempt.value else null;
    in builtins.filter (p: p != null) (map describe [@attributes@])"""
    expression = (
        expression.replace("@profile@", json.dumps(info["profile"]))
        .replace("@attributes@", names)
        .replace("@details@", "true" if details else "false")
        .replace("@identity@", "false" if details else "true")
        .replace("@technical@", "true" if technical else "false")
        .replace(
            "@package@",
            "selections.${attribute} or null"
            if selected
            else (
                'lib.attrByPath ((lib.init (lib.splitString "." attribute)) ++ ["package"]) '
                "null host.config.home-manager.users.${homeUser}"
            )
            if program
            else 'lib.attrByPath (lib.splitString "." attribute) null host.pkgs',
        )
    )
    return package_eval(expression, root, impure=selected)


def package_index_path():
    return (
        Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
        / "dux-nix/software-index.json"
    )


def valid_source_package(value):
    if not isinstance(value, dict):
        return False
    if not all(
        isinstance(value.get(k), str)
        for k in ("source", "sourceKey", "attribute", "name", "path", "mainProgram", "reason")
    ):
        return False
    if (
        not re.fullmatch(SOURCE_FILE, value["source"])
        or value["source"] == CONFIGURATION["homeSource"]
        or not re.fullmatch(PACKAGE_ATTRIBUTE, value["attribute"])
        or value["sourceKey"] != value["source"] + "::" + value["attribute"]
        or not isinstance(value.get("enabled"), bool)
    ):
        return False
    for key in ("paths", "derivations", "profiles"):
        entries = value.get(key)
        if not isinstance(entries, dict) or not all(
            isinstance(k, str) and isinstance(v, bool if key == "profiles" else str)
            for k, v in entries.items()
        ):
            return False
    files = value.get("files", [])
    if not isinstance(files, list) or not all(
        isinstance(f, dict)
        and f.get("group") in ("xdg.dataFile", "xdg.configFile", "home.file")
        and isinstance(f.get("name"), str)
        and isinstance(f.get("roots"), list)
        and all(isinstance(r, str) for r in f["roots"])
        and (f.get("enablePosition") is None or isinstance(f["enablePosition"], dict))
        for f in files
    ):
        return False
    associations = value.get("associations", [])
    if not isinstance(associations, list) or not all(
        isinstance(a, dict)
        and a.get("group")
        in ("xdg.mimeApps.defaultApplications", "xdg.mimeApps.associations.added")
        and isinstance(a.get("name"), str)
        and isinstance(a.get("values"), list)
        and all(isinstance(v, str) for v in a["values"])
        and isinstance(a.get("position"), dict)
        and all(
            type(a["position"].get(k)) is int and a["position"][k] > 0 for k in ("line", "column")
        )
        for a in associations
    ):
        return False
    details = value.get("details", {})
    if not isinstance(details, dict) or (
        details
        and (
            set(details)
            != {
                "version",
                "description",
                "longDescription",
                "sourcePosition",
                "homepages",
                "licenses",
            }
            or not all(
                isinstance(details.get(k), str)
                for k in ("version", "description", "longDescription", "sourcePosition")
            )
            or not all(
                isinstance(details.get(k), list) and all(isinstance(v, str) for v in details[k])
                for k in ("homepages", "licenses")
            )
        )
    ):
        return False
    return isinstance(value.get("configArgument", False), bool)


def read_package_index():
    try:
        saved = json.loads(package_index_path().read_text())
        if (
            isinstance(saved["key"], str)
            and saved.get("ownershipVersion") == 1
            and isinstance(saved.get("programs", []), list)
            and isinstance(saved.get("sourceSelections", []), list)
            and all(valid_source_package(p) for p in saved.get("sourceSelections", []))
            and all(
                isinstance(p, dict)
                and isinstance(p.get("option"), str)
                and re.fullmatch(PROGRAM_OPTION, p["option"])
                and all(
                    isinstance(p.get(k), str) for k in ("name", "path", "mainProgram", "reason")
                )
                and isinstance(p.get("enabled"), bool)
                and isinstance(p.get("userService", False), bool)
                and isinstance(p.get("paths", {}), dict)
                and isinstance(p.get("derivations", {}), dict)
                and all(
                    isinstance(k, str)
                    and isinstance(v, str)
                    and v.startswith("/nix/store/")
                    and v.endswith(".drv")
                    for k, v in p.get("derivations", {}).items()
                )
                and isinstance(p.get("configArgument", False), bool)
                and isinstance(p.get("associations", []), list)
                and all(
                    isinstance(a, dict)
                    and a.get("group")
                    in ("xdg.mimeApps.defaultApplications", "xdg.mimeApps.associations.added")
                    and isinstance(a.get("name"), str)
                    and isinstance(a.get("values"), list)
                    and all(isinstance(v, str) for v in a["values"])
                    and isinstance(a.get("position"), dict)
                    and all(
                        type(a["position"].get(k)) is int and a["position"][k] > 0
                        for k in ("line", "column")
                    )
                    for a in p.get("associations", [])
                )
                and isinstance(p.get("files", []), list)
                and all(
                    isinstance(f, dict)
                    and f.get("group") in ("xdg.dataFile", "xdg.configFile", "home.file")
                    and isinstance(f.get("name"), str)
                    and isinstance(f.get("roots"), list)
                    and all(isinstance(r, str) for r in f["roots"])
                    and (f.get("enablePosition") is None or isinstance(f["enablePosition"], dict))
                    for f in p.get("files", [])
                )
                and all(
                    isinstance(k, str) and isinstance(v, str) for k, v in p.get("paths", {}).items()
                )
                and isinstance(p.get("removeAttributes"), list)
                and all(
                    isinstance(a, str) and re.fullmatch(PACKAGE_ATTRIBUTE, a)
                    for a in p["removeAttributes"]
                )
                and isinstance(p.get("position"), dict)
                and (
                    "details" not in p
                    or (
                        isinstance(p["details"], dict)
                        and set(p["details"])
                        == {
                            "version",
                            "description",
                            "longDescription",
                            "sourcePosition",
                            "homepages",
                            "licenses",
                        }
                        and all(
                            isinstance(p["details"].get(k), str)
                            for k in ("version", "description", "longDescription", "sourcePosition")
                        )
                        and all(
                            isinstance(p["details"].get(k), list)
                            and all(isinstance(v, str) for v in p["details"][k])
                            for k in ("homepages", "licenses")
                        )
                    )
                )
                and all(
                    isinstance(p["position"].get(k), int) and p["position"][k] > 0
                    for k in ("line", "column")
                )
                for p in saved.get("programs", [])
            )
            and (
                "selections" not in saved
                or bool(re.fullmatch(r"[0-9a-f]{64}", saved.get("selectionFingerprint", "")))
            )
            and isinstance(saved.get("selections", []), list)
            and all(
                isinstance(p, dict)
                and all(isinstance(p.get(k), str) for k in ("attribute", "name", "mainProgram"))
                and re.fullmatch(PACKAGE_ATTRIBUTE, p["attribute"])
                for p in saved.get("selections", [])
            )
            and isinstance(saved["packages"], list)
            and all(
                isinstance(p, dict)
                and all(
                    isinstance(p.get(k), str)
                    for k in ("attribute", "pname", "version", "description")
                )
                and re.fullmatch(PACKAGE_ATTRIBUTE, p["attribute"])
                and isinstance(p.get("configuredElsewhere"), bool)
                and ("outputPath" not in p or isinstance(p["outputPath"], str))
                and isinstance(p.get("owners"), list)
                and all(owner in ("editable", "system") for owner in p["owners"])
                for p in saved["packages"]
            )
        ):
            return saved
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def package_index(root=ROOT):
    info = status(root)
    if not info["canBuild"]:
        raise ValueError(
            info["machineError"] or info.get("pinError") or "Configuration unavailable"
        )
    key = "software-index-v2:" + package_source_key(root, info["profile"])
    saved = read_package_index()
    if (
        saved
        and saved["key"] == key
        and "selections" in saved
        and "programs" in saved
        and saved.get("programsVersion") == 5
        and saved.get("sourcesVersion") == 1
        and all("details" in p for p in saved["programs"])
    ):
        return saved
    fingerprint = package_state(root)["fingerprint"]
    selections = package_selections(root, info["profile"])
    programs = program_options(root, info["profile"], saved.get("programs", []) if saved else [])
    link_program_files(programs + selections, package_source(root)[1])
    source_selections = (
        imported_package_selections(
            root, info["profile"], saved.get("sourceSelections", []) if saved else []
        )
        if (package_repo(root) / "flake.nix").is_file()
        else []
    )
    ownership = package_ownership(root, info["profile"])
    expression = (
        package_context(info["profile"])
        + """
      walk = prefix: packages: lib.concatMap (name: let
        value = let p = packages.${name}; in
          if lib.isDerivation p && !(p.meta.broken or false) then [{
            attribute = prefix + name;
            pname = lib.getName p;
            version = if builtins.isString (p.version or null) then p.version else "";
            description = if builtins.isString (p.meta.description or null)
              then p.meta.description else "";
          }] else if builtins.isAttrs p && (p.recurseForDerivations or false)
            then walk (prefix + name + ".") p else [];
        attempt = builtins.tryEval (builtins.deepSeq value value);
      in if attempt.success then attempt.value else []) (builtins.attrNames packages);
    in walk "" host.pkgs"""
    )
    packages = (
        saved["packages"] if saved and saved["key"] == key else package_eval(expression, root)
    )
    owners = {}
    for app in ownership["catalogues"]:
        owners.setdefault(app["name"], set()).add(app["repository"])
    configured = set(ownership["configured"])
    counts = {}
    for p in packages:
        counts[p["pname"]] = counts.get(p["pname"], 0) + 1
    collisions = {
        p["attribute"]
        for p in packages
        if counts[p["pname"]] > 1
        and p["pname"] in configured
        and re.fullmatch(PACKAGE_ATTRIBUTE, p["attribute"])
    }
    verified = (
        {p["attribute"]: p for p in package_candidates(sorted(collisions), root)}
        if collisions
        else {}
    )
    packages = [
        dict(
            p,
            configuredElsewhere=p["pname"] in configured,
            owners=sorted(owners.get(p["pname"], [])),
        )
        | verified.get(p["attribute"], {})
        for p in packages
        if re.fullmatch(PACKAGE_ATTRIBUTE, p["attribute"])
        and (p["attribute"] not in collisions or p["attribute"] in verified)
    ]
    if (
        "software-index-v2:" + package_source_key(root, info["profile"]) != key
        or package_state(root)["fingerprint"] != fingerprint
    ):
        raise ValueError("Configuration changed while refreshing the catalogue. Refresh again.")
    result = {
        "key": key,
        "ownershipVersion": 1,
        "packages": packages,
        "selections": selections,
        "programs": programs,
        "sourceSelections": source_selections,
        "sourcesVersion": 1,
        "programsVersion": 5,
        "selectionFingerprint": fingerprint,
    }
    cache = package_index_path()
    with suppress(OSError):
        cache.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=cache.parent, delete=False) as output:
            try:
                json.dump(result, output)
                output.flush()
                os.replace(output.name, cache)
            finally:
                Path(output.name).unlink(missing_ok=True)
    return result


def desktop_metadata(app):
    for path in sorted(app["paths"]):
        for desktop in sorted((Path(path) / "share/applications").glob("*.desktop")):
            try:
                parser = configparser.ConfigParser(interpolation=None, strict=False)
                parser.read_string(desktop.read_text())
                entry = parser["Desktop Entry"]
                if (
                    entry.get("Type") != "Application"
                    or not entry.get("Name", "").strip()
                    or entry.getboolean("Hidden", False)
                    or entry.getboolean("NoDisplay", False)
                ):
                    continue
                categories = set(entry.get("Categories", "").split(";"))
                category = next(
                    (
                        label
                        for key, label in (
                            ("Game", "Games"),
                            ("Development", "Development"),
                            ("Chat", "Communication"),
                            ("InstantMessaging", "Communication"),
                            ("Office", "Productivity"),
                            ("Video", "Photo & video"),
                            ("Graphics", "Photo & video"),
                            ("Audio", "Music & audio"),
                            ("AudioVideo", "Music & audio"),
                            ("Network", "Internet"),
                        )
                        if key in categories
                    ),
                    "Utilities",
                )
                result = {
                    "desktopId": desktop.name,
                    "displayName": entry["Name"],
                    "icon": entry.get("Icon", ""),
                    "category": category,
                }
                if entry.get("Comment"):
                    result["description"] = entry["Comment"]
                return result
            except (OSError, ValueError, KeyError, configparser.Error):
                continue
    return {}


def package_browser(index, root=ROOT, current=CURRENT):
    state = package_state(root)
    configured = set(state["configured"])
    featured = json.loads(Path(__file__).with_name("catalogue.json").read_text())
    installed_apps, notice = {}, ""
    try:
        try:
            installed_apps = history_catalog(current)
        except FileNotFoundError:
            installed_apps = exported_applications(current)
            notice = "Some older apps may be missing from this list."
    except (OSError, ValueError, KeyError, TypeError):
        notice = (
            "Installed app information isn't available. Configuration ownership is still shown."
        )
    desktop_apps = {name: desktop_metadata(app) for name, app in installed_apps.items()}
    packages, installed_attributes, orphans = [], {}, set()
    for p in index["packages"]:
        installed = installed_apps.get(p["pname"])
        same_app = installed and (
            p["attribute"] == p["pname"]
            or (
                p["outputPath"] in installed["paths"]
                if "outputPath" in p
                else p["attribute"] in configured or p["version"] in installed["versions"]
            )
        )
        app = {
            **p,
            **featured.get(p["attribute"], {}),
        }
        app["featured"] = p["attribute"] in featured
        app["installed"] = False
        app["installedApp"] = False
        app["installedTool"] = False
        if same_app:
            priority = (
                p["attribute"] not in configured,
                not app["featured"],
                p["attribute"] != p["pname"],
                len(p["attribute"]),
            )
            previous = installed_attributes.get(p["pname"])
            if previous is None or priority < previous[0]:
                installed_attributes[p["pname"]] = (priority, app)
        packages.append(app)
    for name in installed_apps:
        if (
            name in installed_attributes
            or not desktop_apps[name]
            or not re.fullmatch(PACKAGE_ATTRIBUTE, name)
        ):
            continue
        # shortcut: orphan apps lack derivation details, index their package set if needed.
        app = {
            "attribute": name,
            "pname": name,
            "version": "",
            "description": "",
            "configuredElsewhere": True,
            "owners": [],
            "featured": False,
            "installedApp": False,
            "installedTool": False,
        }
        packages.append(app)
        orphans.add(name)
        installed_attributes[name] = ((name not in configured, True, False, len(name)), app)
    visible_apps = {}
    selections = (
        index.get("selections", [])
        if index.get("selectionFingerprint") == state["fingerprint"]
        else []
    )
    programs = (
        index.get("programs", [])
        if index.get("selectionFingerprint") == state["fingerprint"]
        else []
    )
    state["programs"] = {p["option"]: p["enabled"] for p in programs}
    source_selections = (
        index.get("sourceSelections", [])
        if index.get("selectionFingerprint") == state["fingerprint"]
        else []
    )
    for app in packages:
        source_matches = [
            p
            for p in source_selections
            if p["name"] == app["pname"]
            and ("outputPath" not in app or app["outputPath"] in p["paths"].values())
        ]
        if len(source_matches) == 1:
            chosen = source_matches[0]
            app["editSource"] = chosen["sourceKey"]
            app["sourceFile"] = chosen["source"]
            app["sourceAttribute"] = chosen["attribute"]
            app["sourceEnabled"] = chosen["enabled"]
            app["sourceProfiles"] = chosen["profiles"]
            if chosen.get("details"):
                app["programDetails"] = chosen["details"]
            if chosen.get("reason"):
                app["removalReason"] = chosen["reason"]
        matches = [
            p
            for p in programs
            if p["name"] == app["pname"]
            and ("outputPath" not in app or app["outputPath"] == p["path"])
        ]
        if len(matches) == 1:
            program = matches[0]
            if program.get("details"):
                app["programDetails"] = program["details"]
            if program["reason"] and program["enabled"]:
                app["removalReason"] = program["reason"]
            elif program["enabled"] or not program["removeAttributes"]:
                app["editOption"] = program["option"]
                app["optionEnabled"] = program["enabled"]
                app["removeAttributes"] = program["removeAttributes"]
                app["programService"] = program.get("userService", False)
    for name, (priority, app) in installed_attributes.items():
        app["installed"] = True
        app["installedVersion"] = ", ".join(sorted(installed_apps[name]["versions"]))
        choices = [
            p
            for p in selections
            if p["attribute"] in configured and (p["name"] == name or p["mainProgram"] == name)
        ]
        if len(choices) == 1:
            app["editAttribute"] = choices[0]["attribute"]
            if choices[0].get("reason"):
                app["removalReason"] = choices[0]["reason"]
            app["owners"] = sorted(set(app["owners"]) | {"editable"})
            priority = (False, *priority[1:])
        if desktop_apps[name] or app["featured"]:
            identity = desktop_apps[name].get("desktopId", name)
            previous = visible_apps.get(identity)
            if previous is None or priority < previous[0]:
                visible_apps[identity] = (priority, app)
        elif (
            app.get("editAttribute", app["attribute"]) in configured
            or app.get("editOption")
            or app.get("editSource")
        ):
            app["installedTool"] = True
            app["category"] = "Command-line tools"
    for _, app in visible_apps.values():
        app.update(desktop_apps[app["pname"]] | featured.get(app["attribute"], {}))
        app["installedApp"] = True
    # Keep indexed variants and explicit choices, not duplicate menu-only components.
    packages = [
        app
        for app in packages
        if app["attribute"] not in orphans
        or app["installedApp"]
        or app.get("editAttribute", app["attribute"]) in configured
        or app.get("editOption")
        or app.get("editSource")
    ]
    if unified_checkout(root):
        for app in packages:
            app["configurationSources"] = (
                [app["sourceFile"]]
                if app.get("sourceFile")
                else sorted(
                    {
                        root.name
                        + (
                            "/" + CONFIGURATION["editableDirectory"] + "/"
                            if owner == "editable"
                            else " (machine configuration)"
                        )
                        for owner in app["owners"]
                    }
                )
            )
    return {"packages": packages, "state": state, "notice": notice}


def search_packages(query, root=ROOT):
    query = query.strip()
    if not 2 <= len(query) <= 80:
        raise ValueError("Search using 2 to 80 characters")
    browser = package_browser(read_package_index() or package_index(root), root)
    matches = [
        p
        for p in browser["packages"]
        if query.casefold()
        in (p["attribute"] + " " + p.get("displayName", "") + " " + p["description"]).casefold()
    ]
    matches.sort(
        key=lambda p: (p["attribute"].casefold() != query.casefold(), p["attribute"].casefold())
    )
    return dict(browser["state"], query=query, truncated=len(matches) > 40, results=matches[:40])


def change_package(action, attribute, fingerprint, root=ROOT):
    return change_packages([{"action": action, "attribute": attribute}], fingerprint, root)


def source_package_key(value):
    source, separator, attribute = value.partition("::") if isinstance(value, str) else ("", "", "")
    if (
        not separator
        or source == CONFIGURATION["homeSource"]
        or not re.fullmatch(SOURCE_FILE, source)
        or not re.fullmatch(PACKAGE_ATTRIBUTE, attribute)
    ):
        raise ValueError("Choose a package from a public imported module")
    return source, attribute


def package_save_journal(root):
    directory = package_repo(root) / ".git"
    if directory.is_file():
        directory = Path(git(package_repo(root), "rev-parse", "--absolute-git-dir"))
    return directory / "dux-nix-packages.json"


def replace_package_file(path, data, mode):
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=".dux-nix-", delete=False
        ) as output:
            temporary = Path(output.name)
            os.fchmod(output.fileno(), mode)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)
        descriptor = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def recover_package_save(root, *, locked=False):
    journal = package_save_journal(root)
    if not journal.exists():
        return False
    if not locked:
        with (journal.parent / "dux-nix-packages.lock").open("a") as guard:
            fcntl.flock(guard, fcntl.LOCK_EX)
            return recover_package_save(root, locked=True)
    data = json.loads(journal.read_text())
    entries = data.get("files") if isinstance(data, dict) else None
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or not isinstance(entries, list)
        or not entries
    ):
        raise ValueError("Invalid package-save recovery record")
    seen = set()
    for entry in entries:
        if (
            not isinstance(entry, dict)
            or not isinstance(entry.get("source"), str)
            or entry["source"] in seen
            or not all(isinstance(entry.get(k), str) for k in ("before", "after"))
            or type(entry.get("mode")) is not int
            or not 0 <= entry["mode"] <= 0o777
        ):
            raise ValueError("Invalid package-save recovery entry")
        seen.add(entry["source"])
        path, text, _, _ = package_source(root, entry["source"])
        if text not in (entry["before"], entry["after"]):
            raise ValueError(
                "A configuration file changed after the interrupted save. It wasn't overwritten."
            )
    for entry in entries:
        path = package_repo(root) / entry["source"]
        if path.read_text() == entry["after"]:
            replace_package_file(path, entry["before"].encode(), entry["mode"])
    journal.unlink()
    return True


def save_package_files(root, updates):
    entries = []
    for source, updated in sorted(updates.items()):
        path, text, _, _ = package_source(root, source)
        entries.append(
            {
                "source": source,
                "before": text,
                "after": updated,
                "mode": path.stat().st_mode & 0o777,
            }
        )
    journal = package_save_journal(root)
    replace_package_file(journal, json.dumps({"version": 1, "files": entries}).encode(), 0o600)
    try:
        for entry in entries:
            path, text, _, _ = package_source(root, entry["source"])
            if text != entry["before"]:
                raise ValueError(
                    "Configuration changed while saving. No user edits were overwritten."
                )
            replace_package_file(path, entry["after"].encode(), entry["mode"])
    except BaseException:
        recover_package_save(root, locked=True)
        raise
    journal.unlink()


def change_source_packages(changes, fingerprint, root):
    if not changes or not re.fullmatch(r"[0-9a-f]{64}", fingerprint or ""):
        raise ValueError("Refresh the package list before editing")
    source_changes, other_changes = {}, []
    seen = set()
    for change in changes:
        if (
            not isinstance(change, dict)
            or set(change) != {"action", "attribute"}
            or not isinstance(change["attribute"], str)
            or change["attribute"] in seen
        ):
            raise ValueError("Choose each package only once")
        seen.add(change["attribute"])
        if change["action"] in ("source-package-add", "source-package-remove"):
            source_package_key(change["attribute"])
            source_changes[change["attribute"]] = change["action"] == "source-package-add"
        elif change["action"] in (
            "package-add",
            "package-remove",
            "program-enable",
            "program-disable",
        ) and re.fullmatch(PACKAGE_ATTRIBUTE, change["attribute"]):
            other_changes.append(change)
        else:
            raise ValueError("Choose a supported package action")
    repo = package_repo(root)
    journal = package_save_journal(root)
    with (journal.parent / "dux-nix-packages.lock").open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if recover_package_save(root, locked=True):
            raise ValueError("An interrupted save was rolled back. Refresh the package list.")
        if package_state(root)["fingerprint"] != fingerprint:
            raise ValueError("Configuration changed. Refresh the package list before editing.")
        info = status(root)
        if not info["canBuild"]:
            raise ValueError("The current configuration can't be verified. No changes were saved.")
        key = package_source_key(root, info["profile"])
        known = (read_package_index() or {}).get("sourceSelections", [])
        selections = imported_package_selections(root, info["profile"], known)
        choices = {p["sourceKey"]: p for p in selections}
        for target, enabled in source_changes.items():
            choice = choices.get(target)
            if not choice or choice["enabled"] == enabled or choice.get("reason"):
                raise ValueError(
                    "This package choice changed. Refresh the catalogue before editing."
                )
        source = Path(
            json.loads(
                run("nix", "flake", "metadata", "--json", "--no-write-lock-file", str(repo))
            )["path"]
        )
        source_files = {source_package_key(target)[0] for target in source_changes}
        for source_file in source_files | {home_source(root)}:
            if (source / source_file).read_bytes() != (repo / source_file).read_bytes():
                raise ValueError("Configuration changed before staging. No changes were saved.")
        staged_state = None
        with tempfile.TemporaryDirectory(prefix="dux-nix-package-save-") as temporary:
            staged_root = Path(temporary)
            staged = staged_root / CONFIGURATION["packagesDirectory"]
            run(
                "git",
                "clone",
                "--no-hardlinks",
                "--no-checkout",
                "--",
                str(repo),
                str(staged),
                timeout=60,
            )
            shutil.copytree(
                source, staged, dirs_exist_ok=True, copy_function=shutil.copyfile, symlinks=True
            )
            for directory, _, _ in os.walk(staged):
                Path(directory).chmod(0o755)
            git(staged, "add", "--", ".")
            if not unified_checkout(root):
                (staged_root / CONFIGURATION["configurationDirectory"]).symlink_to(
                    configuration_repo(root), target_is_directory=True
                )
            for source_file in sorted({source_package_key(target)[0] for target in source_changes}):
                path, text, block, attributes = package_source(root, source_file)
                changes_here = {
                    source_package_key(target)[1]: enabled
                    for target, enabled in source_changes.items()
                    if source_package_key(target)[0] == source_file
                }
                removals = {attribute for attribute, enabled in changes_here.items() if not enabled}
                body = "".join(
                    line
                    for line in block["body"].splitlines(keepends=True)
                    if line.split("#", 1)[0].strip() not in removals
                )
                body += "".join(
                    block["indent"] + "  " + attribute + "\n"
                    for attribute, enabled in changes_here.items()
                    if enabled
                )
                edits = [(block.start("body"), block.end("body"), body)]
                changed = [
                    choices[target]
                    for target in source_changes
                    if source_package_key(target)[0] == source_file
                ]
                filters = {
                    (f["group"], f["name"]): f for p in changed for f in p.get("mimeFilters", [])
                }
                edits.extend(mime_filter_edit(text, f) for f in filters.values())
                rules = sorted(
                    {
                        f["rule"]
                        for p in changed
                        for f in p.get("integrations", [])
                        if f["rule"] not in text
                    }
                )
                if rules:
                    edits.append((block.end(), block.end(), "\n" + "\n".join(rules)))
                updated = text
                for start, end, value in sorted(edits, reverse=True):
                    updated = updated[:start] + value + updated[end:]
                (staged / source_file).write_text(updated)
            # Home-list and program changes use the same writer, but only inside the snapshot.
            if other_changes:
                staged_state = change_packages(
                    other_changes, package_state(staged_root)["fingerprint"], staged_root
                )
            current = imported_package_selections(staged_root, info["profile"], selections)
            current = {p["sourceKey"]: p for p in current}
            check_program_changes(
                staged_root,
                info["profile"],
                (staged / home_source(root)).read_text(),
                current,
                source_changes,
            )
            updates = {
                source_file: (staged / source_file).read_text()
                for source_file in source_files | ({home_source(root)} if other_changes else set())
                if (staged / source_file).read_bytes() != (repo / source_file).read_bytes()
            }
            if (
                package_state(root)["fingerprint"] != fingerprint
                or package_source_key(root, info["profile"]) != key
            ):
                raise ValueError(
                    "Configuration changed during verification. No changes were saved."
                )
            save_package_files(root, updates)
    result = package_state(root)
    if staged_state is not None and "programs" in staged_state:
        result["programs"] = staged_state["programs"]
    return result


def change_packages(changes, fingerprint, root=ROOT):
    if isinstance(changes, list) and any(
        isinstance(c, dict) and c.get("action") in ("source-package-add", "source-package-remove")
        for c in changes
    ):
        return change_source_packages(changes, fingerprint, root)
    if not isinstance(changes, list) or not changes:
        raise ValueError("Choose a package from the package list")
    additions, removals, program_changes = [], [], {}
    for change in changes:
        if (
            not isinstance(change, dict)
            or set(change) != {"action", "attribute"}
            or change["action"]
            not in ("package-add", "package-remove", "program-enable", "program-disable")
            or not isinstance(change["attribute"], str)
            or not re.fullmatch(PACKAGE_ATTRIBUTE, change["attribute"])
        ):
            raise ValueError("Choose a package from the package list")
        if change["action"].startswith("program-"):
            if not re.fullmatch(PROGRAM_OPTION, change["attribute"]):
                raise ValueError("Choose a supported program option")
            program_changes[change["attribute"]] = change["action"] == "program-enable"
        else:
            (additions if change["action"] == "package-add" else removals).append(
                change["attribute"]
            )
    if len(set(additions + removals + list(program_changes))) != len(changes):
        raise ValueError("Choose each package only once")
    if not re.fullmatch(r"[0-9a-f]{64}", fingerprint or ""):
        raise ValueError("Refresh the package list before editing")
    repo = package_repo(root)
    lock = Path(git(repo, "rev-parse", "--absolute-git-dir")) / "dux-nix-packages.lock"
    with lock.open("a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        if recover_package_save(root, locked=True):
            raise ValueError("An interrupted save was rolled back. Refresh the package list.")
        path, text, block, attributes = package_source(root)
        original_stat = path.stat()
        if package_state(root)["fingerprint"] != fingerprint:
            raise ValueError("Configuration changed. Refresh the package list before editing.")
        programs = {}
        choices = {}
        choice_changes = dict(program_changes)
        info = {}
        verification_key = None
        local_flake = (repo / "flake.nix").is_file()
        if program_changes or (removals and local_flake):
            info = status(root)
            if not info["canBuild"]:
                raise ValueError(
                    "The current Nix configuration can't be verified. No changes were saved."
                )
            if local_flake:
                verification_key = package_source_key(root, info["profile"])
            saved = read_package_index() or {}
            programs = {
                p["option"]: p
                for p in program_options(root, info["profile"], saved.get("programs", []))
            }
            selections = package_selections(root, info["profile"]) if local_flake else []
            if selections:
                link_program_files(list(programs.values()) + selections, text)
            choices = programs | {p["attribute"]: p for p in selections}
            for option, enabled in program_changes.items():
                program = programs.get(option)
                if (
                    not program
                    or (program["reason"] and not enabled)
                    or program["enabled"] == enabled
                ):
                    raise ValueError(
                        "This program setting can't be changed here. "
                        "Refresh the catalogue or check its integration."
                    )
                if not enabled:
                    removals = list(dict.fromkeys(removals + program["removeAttributes"]))
            for attribute in removals:
                choice = choices.get(attribute, {})
                if choice.get("reason"):
                    raise ValueError(
                        "This app can't be removed safely from the current configuration. "
                        "No changes were saved."
                    )
                if choice.get("integrations") or choice.get("mimeFilters"):
                    choice_changes[attribute] = False
        if any(attribute in attributes for attribute in additions):
            raise ValueError("This package is already in the shared list")
        if any(attributes.count(attribute) != 1 for attribute in removals):
            raise ValueError("Remove only a unique entry from the shared package list")
        if additions:
            candidates = package_candidates(additions, root)
            if len(candidates) != len(additions) or any(
                p["configuredElsewhere"] for p in candidates
            ):
                raise ValueError(
                    "Package unavailable or managed elsewhere. Its configuration was not changed."
                )
        body = "".join(
            line
            for line in block["body"].splitlines(keepends=True)
            if line.split("#", 1)[0].strip() not in removals
        ) + "".join(f"    {attribute}\n" for attribute in additions)
        edits = [(block.start("body"), block.end("body"), body)]
        for option, enabled in program_changes.items():
            start, end = program_value_span(text, programs[option])
            edits.append((start, end, "true" if enabled else "false"))
        filters = {
            (f["group"], f["name"]): f
            for option in choice_changes
            for f in choices[option].get("mimeFilters", [])
        }
        edits.extend(mime_filter_edit(text, f) for f in filters.values())
        updated = text
        for start, end, value in sorted(edits, reverse=True):
            updated = updated[:start] + value + updated[end:]
        rules = sorted(
            {
                f["rule"]
                for option in choice_changes
                for f in choices[option].get("integrations", [])
                if f["rule"] not in updated
            }
        )
        if rules:
            if not updated.rstrip().endswith("}"):
                raise ValueError("The home module can't be changed safely. No changes were saved.")
            end = updated.rfind("}")
            updated = updated[:end] + "\n" + "\n".join(rules) + "\n" + updated[end:]
        parser = shutil.which("nix-instantiate")
        if parser is None:
            raise ValueError("The Nix syntax checker is unavailable. No changes were saved.")
        subprocess.run(  # noqa: S603 - syntax check only, no evaluation or activation
            [parser, "--parse", "-"],
            input=updated,
            text=True,
            capture_output=True,
            check=True,
            timeout=15,
            cwd=path.parent,
        )
        if choice_changes:
            check_program_changes(root, info["profile"], updated, choices, choice_changes)
            if verification_key and package_source_key(root, info["profile"]) != verification_key:
                raise ValueError(
                    "Configuration changed during verification. No changes were saved."
                )
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=path.parent, prefix=".dux-nix-", delete=False
            ) as output:
                temporary = Path(output.name)
                os.fchmod(output.fileno(), original_stat.st_mode & 0o777)
                output.write(updated.encode())
                output.flush()
                os.fsync(output.fileno())
            if (
                path.is_symlink()
                or path.stat().st_ino != original_stat.st_ino
                or path.read_bytes() != text.encode()
            ):
                raise ValueError("Configuration changed while editing. No changes were saved.")
            os.replace(temporary, path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    result = package_state(root)
    if programs:
        result["programs"] = {
            p["option"]: program_changes.get(p["option"], p["enabled"]) for p in programs.values()
        }
    return result


def build(root=ROOT, current=CURRENT, source=None):
    before = status(root, current)
    if not before["canBuild"]:
        raise ValueError(
            before["machineError"]
            or before.get("pinError")
            or before["repositories"][0].get("error")
        )
    if source is not None:
        profile, error = checkout_profile(source)
        if error or profile != before["profile"]:
            raise ValueError(error or "The update does not match this laptop's disk profile")
    flags = ["--no-update-lock-file"] if source is not None else local_public_flags(root)
    source = f"{source or configuration_repo(root)}#nixosConfigurations.{before['profile']}"
    # Keep Nix's stderr live for the UI, with stdout reserved for its JSON result.
    command = [
        "nix",
        "build",
        "--json",
        "--no-link",
        *flags,
        f"{source}.config.system.build.toplevel",
    ]
    result = subprocess.run(  # noqa: S603 - verified profile, fixed Nix executable and flags
        command,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        timeout=1800,
    )
    outputs = json.loads(result.stdout)
    if not isinstance(outputs, list) or len(outputs) != 1:
        raise ValueError("Nix did not return one build result")
    target = outputs[0]["outputs"]["out"]
    if (
        not isinstance(target, str)
        or not target.startswith("/nix/store/")
        or not Path(target).is_dir()
    ):
        raise ValueError("Nix did not return a system store path")
    diff = closure_diff(before["running"]["system"], target)
    changes, changes_error = None, ""
    try:
        changes = application_changes(before["running"]["system"], target)
    except FileNotFoundError:
        # shortcut: old generations lack app lists, comparisons start after a new install.
        changes_error = (
            "This older setup has no application list. "
            "Install the new version once to enable app comparisons."
        )
    except (OSError, KeyError, TypeError, ValueError) as error:
        changes_error = "Could not compare applications: " + message(error)
    after = status(root, current)
    changed = before != after
    return {
        "system": target,
        "profile": before["profile"],
        "diff": diff,
        "applicationChanges": changes,
        "applicationChangesError": changes_error,
        "sameSystem": target == before["running"]["system"],
        "warning": "State changed during the build. Refresh and build again." if changed else "",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "action",
        choices=(
            "status",
            "check-upstream",
            "build",
            "prepare-update",
            "generation-diff",
            "generation-delete-preview",
            "generation-delete",
            "apply",
            "package-list",
            "package-index",
            "package-search",
            "package-details",
            "package-selected-details",
            "package-technical-details",
            "package-selected-technical-details",
            "package-program-details",
            "package-program-technical-details",
            "package-source-details",
            "package-source-technical-details",
            "package-save",
            "package-add",
            "package-remove",
            "program-enable",
            "program-disable",
            "source-package-add",
            "source-package-remove",
        ),
    )
    parser.add_argument("target", nargs="?")
    parser.add_argument("fingerprint", nargs="?")
    args = parser.parse_args()
    action = args.action
    if action == "generation-delete":
        if args.target is None or args.fingerprint is None:
            parser.error("generation-delete needs selected version numbers and a reviewed token")
    elif action in (
        "package-add",
        "package-remove",
        "package-save",
        "program-enable",
        "program-disable",
        "source-package-add",
        "source-package-remove",
    ):
        if args.target is None or args.fingerprint is None:
            parser.error("Package edits need an attribute and configuration fingerprint")
    elif args.fingerprint is not None:
        parser.error("Only package edits accept a fingerprint")
    if action == "generation-diff":
        if args.target is None or not args.target.isdecimal() or int(args.target) < 1:
            parser.error("generation-diff needs a positive generation number")
    elif action == "apply":
        if args.target is None:
            parser.error("apply needs the exact built system path")
    elif action == "generation-delete-preview":
        if args.target is None:
            parser.error("generation-delete-preview needs selected version numbers")
    elif action in (
        "package-search",
        "package-details",
        "package-selected-details",
        "package-technical-details",
        "package-selected-technical-details",
        "package-program-details",
        "package-program-technical-details",
        "package-source-details",
        "package-source-technical-details",
    ):
        if args.target is None:
            parser.error("package-search needs a search term")
    elif (
        action
        not in (
            "package-add",
            "package-remove",
            "package-save",
            "program-enable",
            "program-disable",
            "source-package-add",
            "source-package-remove",
            "generation-delete",
        )
        and args.target is not None
    ):
        parser.error("This action does not accept a target")
    try:
        if action == "package-index":
            saved = read_package_index()
            if saved is not None:
                print(
                    json.dumps({"packageBrowser": package_browser(saved), "refreshing": True}),
                    flush=True,
                )
            refreshed = package_index()
            result = (
                {}
                if saved
                and saved["key"] == refreshed["key"]
                and saved.get("selections") == refreshed.get("selections")
                and saved.get("programs") == refreshed.get("programs")
                and saved.get("sourceSelections") == refreshed.get("sourceSelections")
                else {"packageBrowser": package_browser(refreshed)}
            )
        elif action == "package-list":
            result = {"packageState": package_state()}
        elif action == "package-search":
            result = {"packageState": search_packages(args.target)}
        elif action in (
            "package-details",
            "package-selected-details",
            "package-technical-details",
            "package-selected-technical-details",
            "package-program-details",
            "package-program-technical-details",
            "package-source-details",
            "package-source-technical-details",
        ):
            source_file, attribute = (
                source_package_key(args.target)
                if "source-" in action
                else (home_source(ROOT), args.target)
            )
            candidates = package_candidates(
                [attribute],
                details=True,
                selected="selected" in action or "source-" in action,
                technical="technical" in action,
                program="program-" in action,
                source_file=source_file,
            )
            if not candidates:
                raise ValueError("Package details unavailable")
            if "source-" in action:
                candidates[0]["attribute"] = args.target
            result = {"packageDetails": candidates[0]}
        elif action in (
            "package-add",
            "package-remove",
            "package-save",
            "program-enable",
            "program-disable",
            "source-package-add",
            "source-package-remove",
        ):
            result = {
                "packageState": change_packages(json.loads(args.target), args.fingerprint)
                if action == "package-save"
                else change_package(action, args.target, args.fingerprint),
                "packageEdited": True,
                "status": status(),
            }
        elif action == "build":
            result = {"preview": build(), "status": status()}
        elif action == "prepare-update":
            result = {"preview": prepare_update(), "status": status()}
        elif action == "generation-diff":
            result = {"historyDiff": generation_diff(int(args.target))}
        elif action == "generation-delete-preview":
            result = {
                "generationDeletionPreview": generation_deletion_preview(json.loads(args.target))
            }
        elif action == "generation-delete":
            result = {
                "generationDeleted": delete_generations(json.loads(args.target), args.fingerprint),
                "status": status(),
            }
        elif action == "apply":
            result = {"applied": apply_preview(args.target), "status": status()}
        else:
            errors = check_upstream() if action == "check-upstream" else []
            result = {"status": status(), "errors": errors}
        print(json.dumps(result), flush=True)
        return 0
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        detail = message(error)
        if action == "apply":
            detail = (
                "Apply failed or was cancelled. Some activation steps may have run. "
                "Check the details before retrying.\n" + detail
            )
        result = {"error": detail}
        if action == "generation-delete":
            if isinstance(error, subprocess.SubprocessError):
                result["error"] = (
                    "Deletion was cancelled or didn't finish. "
                    "Some saved versions may already have been removed. See Diagnostics."
                )
            with suppress(OSError, ValueError, subprocess.SubprocessError):
                result["status"] = status()
        print(json.dumps(result), flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
