"""Read-only disk breakdown and explicitly confirmed native cache cleanup."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from backend import message, run

TEMP = Path("/tmp")  # noqa: S108 - read-only inspection, never a cleanup target
ACTIONS = {
    "go-cache": (
        "Go build cache",
        "go",
        "Removes compiled Go cache entries, not source files or downloaded modules. "
        "The next builds will be slower. Stop Go builds first.",
    ),
    "npm-cache": (
        "npm cache",
        "npm",
        "Removes npm's download cache, not projects or node_modules. "
        "Packages will need downloading again. Stop npm operations first.",
    ),
    "nix-gc": (
        "Unreferenced Nix paths",
        "nix",
        "Collects paths without GC roots. Saved generations are kept. "
        "Unrooted build previews may need rebuilding. No generation is deleted.",
    ),
    "podman-images": (
        "Unused local Podman images",
        "podman",
        "Permanently removes all currently unused local images, including locally built images. "
        "They may need rebuilding or downloading again. Containers and volumes are kept.",
    ),
    "earthly-cache": (
        "Local Earthly build cache",
        "podman",
        "Prunes unused cache in the reviewed local Earthly/BuildKit builder. "
        "Builds may need rebuilding or downloading again. Stop builds first. "
        "The builder, containers, Podman images, volumes, Earthfiles and settings are kept. "
        "No reset, remote builder or automatic builder startup is used.",
    ),
}
EARTHLY_IMAGE = re.compile(
    r"(?:(?:docker\.io/)?(?:earthly|earthbuild)/buildkitd(?:[:@].+)?|"
    r"ghcr\.io/(?:earthly|earthbuild)/(?:buildkitd(?:[:@].+)?|"
    r"(?:earthly|earthbuild):buildkitd-[A-Za-z0-9_.-]+))"
)
EARTHLY_INSPECT = (
    "{{ $tcp := false }}{{ $tls := false }}{{ range .Config.Env }}"
    '{{ if eq . "BUILDKIT_TCP_TRANSPORT_ENABLED=true" }}{{ $tcp = true }}{{ end }}'
    '{{ if eq . "BUILDKIT_TLS_ENABLED=true" }}{{ $tls = true }}{{ end }}{{ end }}'
    '{"id":{{json .ID}},"name":{{json .Name}},"image":{{json .ImageName}},'
    '"imageId":{{json .Image}},"started":{{json .State.StartedAt}},'
    '"running":{{json .State.Running}},"network":{{json .HostConfig.NetworkMode}},'
    '"marker":{{json (index .Config.Labels "dev.earthly.settingshash")}},'
    '"mounts":{{json .Mounts}},"tcp":{{$tcp}},"tls":{{$tls}}}'
)
PRIVACY_WARNING = (
    "Clears the desktop recent-files list, not the files themselves. "
    "Close apps first, since running apps can write entries back. "
    "Browser data, shell history and AI conversations are untouched. This is not secure erasure."
)
PRIVACY_HELPER = "@privacy-helper@"


def privacy_request(operation, action=None, token=None):
    if (
        operation != "scan"
        and action not in ("journals", "system-logs")
        and not re.fullmatch(r"browser:[a-z0-9_]+:(history|cache)", action or "")
    ):
        raise ValueError("Choose a supported privacy action")
    command = [PRIVACY_HELPER, operation]
    if action is not None:
        command.append(action)
    if token is not None:
        command.append(token)
    result = subprocess.run(command, check=False, capture_output=True, text=True, timeout=300)  # noqa: S603 - fixed packaged privacy helper
    value = json.loads(result.stdout)
    if value.get("error"):
        raise ValueError(value["error"])
    if result.returncode:
        raise ValueError("The privacy helper failed. Nothing further was cleared.")
    return value


def measure(paths, depth):
    """Keep partial du results, but never present an incomplete size as exact."""
    try:
        output = run(
            "du",
            "--null",
            "--one-file-system",
            "--block-size=1",
            f"--max-depth={depth}",
            "--",
            *map(str, paths),
            timeout=240,
        )
        warning = ""
    except subprocess.CalledProcessError as error:
        output, warning = error.stdout or "", message(error)
    except (OSError, subprocess.SubprocessError) as error:
        return {}, message(error)
    sizes = {}
    for record in output.split("\0"):
        if record:
            size, path = record.split("\t", 1)
            sizes[path] = int(size)
    return sizes, warning


def folder_tree(sizes, roots, home):
    labels = {
        str(home): "Home",
        str(home / ".cache"): "Caches",
        str(home / ".cache/go-build"): "Go build cache",
        str(home / ".npm"): "npm cache",
        str(home / ".m2"): "Maven local repository",
        str(home / ".local/share/containers"): "Container storage",
        str(home / ".local/share/opencode"): "OpenCode data and history",
        str(home / ".cache/opencode"): "OpenCode cache",
        str(home / ".claude"): "Claude Code data and history",
        str(home / ".earthly"): "Earthly settings (not its build cache)",
        str(TEMP): "Temporary files",
        str(TEMP / "opencode"): "OpenCode temporary work",
        str(TEMP / f"claude-{os.getuid()}"): "Claude Code temporary work",
        "/nix/store": "Nix store",
        "/var": "System data (readable folders only)",
    }
    nodes = {
        path: {
            "path": path,
            "label": labels.get(path, Path(path).name),
            "bytes": size,
            "children": [],
        }
        for path, size in sizes.items()
    }
    for path, node in nodes.items():
        parent = nodes.get(str(Path(path).parent))
        if parent is not None:
            parent["children"].append(node)
    # Sort after linking: du emits children before their parent.
    for node in nodes.values():
        node["children"].sort(key=lambda child: child["bytes"], reverse=True)
        node["hiddenChildren"] = max(0, len(node["children"]) - 20)
        node["children"] = node["children"][:20]
    return sorted(
        (nodes[str(path)] for path in roots if str(path) in nodes),
        key=lambda node: node["bytes"],
        reverse=True,
    )


def podman_usage():
    if not shutil.which("podman"):
        return {"error": "Podman is not available on PATH."}
    try:
        rows = json.loads(
            run("podman", "--remote=false", "system", "df", "--format", "json", timeout=60)
        )
        if not isinstance(rows, list):
            raise ValueError("Podman did not return a storage usage list")
        return {
            "rows": [
                {
                    "label": row["Type"],
                    "bytes": row["RawSize"],
                    "reclaimable": row["RawReclaimable"],
                }
                for row in rows
            ]
        }
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        return {"error": message(error)}


def earthly_builders():
    podman = shutil.which("podman")
    if not podman:
        raise ValueError(
            "Podman is unavailable. Only this account's local Podman builders are supported."
        )
    identifiers = run(
        podman,
        "--remote=false",
        "ps",
        "--no-trunc",
        "--filter",
        "label=dev.earthly.settingshash",
        "--format",
        "{{.ID}}",
        timeout=30,
    )
    builders = []
    for identifier in identifiers.splitlines():
        if not re.fullmatch(r"[a-f0-9]{64}", identifier):
            raise ValueError("Podman returned an invalid local builder identity")
        builder = json.loads(
            run(
                podman,
                "--remote=false",
                "inspect",
                "--format",
                EARTHLY_INSPECT,
                identifier,
                timeout=30,
            )
        )
        if not isinstance(builder, dict) or any(
            type(builder.get(key)) is not bool for key in ("running", "tcp", "tls")
        ):
            raise ValueError("Podman returned invalid local builder metadata")
        if not isinstance(builder.get("mounts"), list) or any(
            not isinstance(mount, dict) or not isinstance(mount.get("Destination"), str)
            for mount in builder["mounts"]
        ):
            raise ValueError("Podman returned invalid local builder mounts")
        if any(
            not isinstance(builder.get(key), str)
            for key in ("id", "name", "image", "imageId", "started", "network")
        ):
            raise ValueError("Podman returned invalid local builder identity")
        if (
            builder.get("id") != identifier
            or builder.get("running") is not True
            or not EARTHLY_IMAGE.fullmatch(builder.get("image", ""))
            or not re.fullmatch(r"[a-f0-9]{1,16}", builder.get("marker") or "")
        ):
            continue
        if builder.get("tcp"):
            if builder.get("network") not in ("bridge", "slirp4netns", "pasta"):
                continue
        elif any(
            socket == mount["Destination"]
            or socket.startswith(mount["Destination"].rstrip("/") + "/")
            for mount in builder.get("mounts", [])
            for socket in ("/run/buildkit/buildkitd.sock", "/var/run/buildkit/buildkitd.sock")
        ):
            continue
        builders.append(builder)
    return builders


def earthly_command(podman, builder):
    command = [
        podman,
        "--remote=false",
        "exec",
        "--env",
        "HTTP_PROXY=",
        "--env",
        "HTTPS_PROXY=",
        "--env",
        "ALL_PROXY=",
        "--env",
        "NO_PROXY=*",
        builder["id"],
        "/usr/bin/buildctl",
        "--addr",
        "tcp://127.0.0.1:8372" if builder["tcp"] else "unix:///run/buildkit/buildkitd.sock",
    ]
    if builder["tcp"] and builder["tls"]:
        command.extend(
            [
                "--tlscacert",
                "/etc/ca.pem",
                "--tlscert",
                "/etc/cert.pem",
                "--tlskey",
                "/etc/key.pem",
                "--tlsservername",
                "127.0.0.1",
            ]
        )
    return command


def earthly_plan(action):
    builders = earthly_builders()
    if action != "earthly-cache":
        identifier = action.removeprefix("earthly-cache:")
        builders = [builder for builder in builders if builder["id"] == identifier]
    if len(builders) != 1:
        raise ValueError("The local Earthly builder changed or is not running. Scan Cleanup again.")
    builder = builders[0]
    command = earthly_command(shutil.which("podman"), builder)
    run(*command, "debug", "info", timeout=30)
    value = {
        "id": action,
        "title": "Earthly build cache (" + builder["name"].lstrip("/") + ")",
        "warning": ACTIONS["earthly-cache"][2],
        "command": command + ["prune", "--all"],
        "cachePath": "",
        "bytes": None,
        "builder": builder,
        "summary": "Local Podman builder: "
        + builder["name"].lstrip("/")
        + "\nContainer: "
        + builder["id"]
        + "\nOnly unused BuildKit cache is pruned. Recoverable space is not estimated.",
    }
    value["token"] = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    return value


def scan(home=None):
    home = Path.home() if home is None else home
    roots = [home, TEMP, Path("/var"), Path("/nix/store")]
    with ThreadPoolExecutor(max_workers=4) as executor:
        folders = executor.submit(measure, roots[:3], 3)
        store = executor.submit(measure, roots[3:], 0)
        containers = executor.submit(podman_usage)
        builders = executor.submit(earthly_builders)
        sizes, warning = folders.result()
        store_sizes, store_warning = store.result()
        sizes.update(store_sizes)
        disk = shutil.disk_usage("/")
        try:
            earthly = builders.result()
            earthly_error = (
                "No verified running Earthly builder found in this account's local Podman store. "
                "Start your local builder and scan again. Stopped, root-owned, custom-image "
                "and remote builders aren't cleaned here."
            )
        except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
            earthly, earthly_error = (
                [],
                "Could not inspect local Earthly builders: " + message(error),
            )
        actions = [
            {"id": key, "title": title, "warning": text, "available": bool(shutil.which(tool))}
            for key, (title, tool, text) in ACTIONS.items()
            if key != "earthly-cache"
        ]
        for builder in earthly:
            actions.append(
                {
                    "id": "earthly-cache:" + builder["id"],
                    "title": "Earthly build cache (" + builder["name"].lstrip("/") + ")",
                    "warning": ACTIONS["earthly-cache"][2],
                    "available": True,
                }
            )
        if not earthly:
            actions.append(
                {
                    "id": "earthly-cache",
                    "title": ACTIONS["earthly-cache"][0],
                    "warning": ACTIONS["earthly-cache"][2],
                    "available": False,
                    "unavailableReason": earthly_error,
                }
            )
        return {
            "scannedAt": datetime.now(timezone.utc).isoformat(),
            "disk": {"total": disk.total, "used": disk.used, "free": disk.free},
            "folders": folder_tree(sizes, roots, home),
            "warnings": [text for text in (warning, store_warning) if text],
            "podman": containers.result(),
            "actions": actions,
        }


def cache_path(path, home):
    if not path.is_absolute() or path == home or not path.is_relative_to(home):
        raise ValueError("Only a dedicated cache directory inside your home can be cleaned")
    if path.resolve() != path:
        raise ValueError("Cache cleanup is disabled for symlinked paths")
    return str(path)


def recent_files(token=None):
    home = Path.home()
    path = Path(os.environ.get("XDG_DATA_HOME", str(home / ".local/share"))) / "recently-used.xbel"
    cache_path(path, home)
    flags = (os.O_RDWR if token is not None else os.O_RDONLY) | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "r+b" if token is not None else "rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError(
                "Recent files must be a regular, privately owned file without hard links"
            )
        data = handle.read(16 * 1024 * 1024 + 1)
        if len(data) > 16 * 1024 * 1024 or b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise ValueError(
                "The recent-files list is too large or contains unsupported XML declarations"
            )
        text = data.decode("utf-8")
        if "\0" in text:
            raise ValueError("The recent-files list must use UTF-8 XML")
        root = ElementTree.fromstring(text)  # noqa: S314 - bounded UTF-8, DTDs and entities rejected above
        if root.tag != "xbel":
            raise ValueError("The recent-files list is not an XBEL document")
        value = {
            "id": "recent-files",
            "title": "Desktop recent files",
            "warning": PRIVACY_WARNING,
            "cachePath": str(path),
            "entries": len(root.findall("bookmark")),
            "bytes": len(data),
            "snapshot": [
                info.st_dev,
                info.st_ino,
                info.st_mtime_ns,
                hashlib.sha256(data).hexdigest(),
            ],
        }
        value["token"] = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
        if token is not None:
            if not token or token != value["token"]:
                raise ValueError("Recent files changed. Review and confirm the action again.")
            handle.seek(0)
            handle.write(b'<?xml version="1.0" encoding="UTF-8"?>\n<xbel version="1.0"/>\n')
            handle.truncate()
            handle.flush()
            os.fsync(handle.fileno())
        return value


def privacy_scan():
    try:
        preview = recent_files()
        available = preview["entries"] > 0
        summary = f"{preview['entries']} recent file entries. File names aren't displayed."
    except FileNotFoundError:
        available, summary = False, "No desktop recent-files list found."
    except (OSError, ValueError, ElementTree.ParseError) as error:
        available, summary = False, message(error)
    result = {
        "actions": [
            {
                "id": "recent-files",
                "title": "Desktop recent files",
                "available": available,
                "warning": summary + " " + PRIVACY_WARNING,
            }
        ]
    }
    try:
        extra = privacy_request("scan")
        result["actions"].extend(extra["actions"])
        result["warnings"] = extra.get("warnings", [])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result["warnings"] = ["Browser and log discovery failed: " + message(error)]
    return result


def plan(action):
    if action == "earthly-cache" or re.fullmatch(r"earthly-cache:[a-f0-9]{64}", action):
        return earthly_plan(action)
    if action == "recent-files":
        return recent_files()
    if action not in ACTIONS:
        return privacy_request("preview", action)
    title, tool, warning = ACTIONS[action]
    executable = shutil.which(tool)
    if not executable:
        raise ValueError(f"{tool} is not available on PATH")
    home = Path.home()
    cache = ""
    if action == "go-cache":
        path = Path(run(executable, "env", "GOCACHE"))
        expected = Path(os.environ.get("XDG_CACHE_HOME", str(home / ".cache"))) / "go-build"
        if path != expected:
            raise ValueError(
                "The configured Go cache differs from the standard cache. Review it manually."
            )
        cache = cache_path(path, home)
        command = [executable, "clean", "-cache"]
    elif action == "npm-cache":
        path = cache_path(home / ".npm", home)
        cache = path
        command = [executable, "cache", "clean", "--force", "--cache", path]
    elif action == "nix-gc":
        command = [executable, "--store", "daemon", "store", "gc"]
    else:
        command = [executable, "--remote=false", "image", "prune", "--all", "--force"]
    sizes, warning = measure([Path(cache)], 0) if cache and Path(cache).is_dir() else ({}, "")
    value = {
        "id": action,
        "title": title,
        "warning": warning,
        "command": command,
        "cachePath": cache,
        "bytes": sizes.get(cache) if not warning else None,
    }
    value["token"] = hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    return value


def clean(action, token):
    if action == "recent-files":
        if not token:
            raise ValueError("Review and confirm the action again.")
        recent_files(token)
        return {
            "cleaned": action,
            "output": "Desktop recent-files list cleared. Personal files were not removed.",
        }
    if action not in ACTIONS and not re.fullmatch(r"earthly-cache:[a-f0-9]{64}", action):
        return privacy_request("clean", action, token)
    confirmed = plan(action)
    if not token or token != confirmed["token"]:
        raise ValueError("Cleanup details changed. Review and confirm the action again.")
    result = subprocess.run(  # noqa: S603 - fixed native command, revalidated confirmation
        confirmed["command"],
        check=True,
        capture_output=True,
        text=True,
        timeout=1800,
        env={**os.environ, "LC_ALL": "C.UTF-8", "NO_COLOR": "1"},
    )
    return {"cleaned": action, "output": (result.stdout + result.stderr).strip()[-16000:]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("scan", "privacy-scan", "preview", "clean"))
    parser.add_argument("target", nargs="?")
    parser.add_argument("token", nargs="?")
    args = parser.parse_args()
    if (
        args.action in ("scan", "privacy-scan")
        and (args.target or args.token)
        or args.action not in ("scan", "privacy-scan")
        and not args.target
        or args.action != "clean"
        and args.token
        or args.action == "clean"
        and not args.token
    ):
        parser.error("Use scan, preview TARGET, or clean TARGET TOKEN")
    try:
        if args.action == "privacy-scan":
            result = {"storage": privacy_scan()}
        elif args.action == "scan":
            result = {"storage": scan()}
        elif args.action == "preview":
            result = {"plan": plan(args.target)}
        else:
            result = clean(args.target, args.token)
        print(json.dumps(result), flush=True)
        return 0
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        ElementTree.ParseError,
        subprocess.SubprocessError,
    ) as error:
        prefix = (
            "Cleanup failed. Some entries may already have been removed. "
            if args.action == "clean"
            else ""
        )
        print(json.dumps({"error": prefix + message(error)}), flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
