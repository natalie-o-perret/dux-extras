"""One request per process. Only UDisks performs privileged operations."""

import hashlib
import json
import shutil
import sys

PREFIX = "org.freedesktop.UDisks2."
ROOT = "/org/freedesktop/UDisks2"
MIB = 1024 * 1024
FILESYSTEMS = ("ext4", "btrfs", "vfat", "exfat", "ntfs")
LINUX_DATA = "0fc63daf-8483-4772-8e79-3d69d8477de4"


def props(interfaces, name):
    return interfaces.get(PREFIX + name, {})


def text(value):
    return bytes(value).rstrip(b"\0").decode("utf-8", errors="replace")


def safe_unmount(mounts):
    return bool(mounts) and all(
        path.startswith(("/run/media/", "/media/", "/mnt/")) for path in mounts
    )


def inventory(objects):
    disks = []
    jobs = set()
    for interfaces in objects.values():
        jobs.update(props(interfaces, "Job").get("Objects", []))
    for path, interfaces in sorted(objects.items()):
        block = props(interfaces, "Block")
        if (
            not block
            or props(interfaces, "Partition")
            or block.get("Size", 0) <= 0
            or block.get("Drive", "/") == "/"
            or block.get("HintIgnore")
            or block.get("CryptoBackingDevice", "/") != "/"
        ):
            continue
        drive = props(objects.get(block["Drive"], {}), "Drive")
        table = props(interfaces, "PartitionTable")
        rows = []
        related = {path}
        reason = ""
        for child_path, child_interfaces in sorted(objects.items()):
            child = props(child_interfaces, "Block")
            partition = props(child_interfaces, "Partition")
            if child_path != path and not (
                partition.get("Table") == path or child.get("Drive") == block["Drive"]
            ):
                continue
            related.add(child_path)
            mounts = [text(m) for m in props(child_interfaces, "Filesystem").get("MountPoints", [])]
            if mounts:
                reason = "Unmount every filesystem on this disk before editing partitions."
            if child.get("ReadOnly") or child.get("Configuration"):
                reason = "This disk is read-only or referenced by system configuration."
            if (
                child.get("CryptoBackingDevice", "/") != "/"
                or child.get("MDRaid", "/") != "/"
                or child.get("MDRaidMember", "/") != "/"
                or child.get("IdUsage", "") not in ("", "filesystem")
                or child.get("IdType") == "swap"
                or partition.get("IsContainer")
                or partition.get("IsContained")
            ):
                reason = "Encrypted, swap, RAID and volume-managed disks are inspection-only."
            row = {
                "id": child_path,
                "device": text(child.get("PreferredDevice", child.get("Device", []))),
                "size": partition.get("Size", child.get("Size", 0)),
                "offset": partition.get("Offset", 0),
                "free": False,
                "filesystem": child.get("IdType", ""),
                "label": child.get("IdLabel", ""),
                "uuid": child.get("IdUUID", ""),
                "mounts": mounts,
                "mountable": PREFIX + "Filesystem" in child_interfaces,
                "canUnmount": safe_unmount(mounts) and not child.get("Configuration"),
            }
            if (child_path == path and not table) or partition.get("Table") == path:
                rows.append(row)
        if related & jobs:
            reason = "UDisks is already working on this disk."
        if table and table.get("Type") != "gpt":
            reason = "Only GPT partition tables can be edited in this version."
        valid_layout = all(
            part in related and props(objects.get(part, {}), "Block")
            for part in table.get("Partitions", [])
        )
        if not valid_layout:
            reason = "The partition inventory is incomplete. Refresh before editing."
        rows.sort(key=lambda row: row["offset"])
        end = 0
        for row in rows:
            if (
                row["offset"] < end
                or row["size"] <= 0
                or row["offset"] + row["size"] > block["Size"]
            ):
                reason = "The partition layout is invalid or overlapping. Inspection only."
                valid_layout = False
            end = row["offset"] + row["size"]
        if table.get("Type") == "gpt" and valid_layout:
            cursor = MIB
            free_rows = []
            for row in rows + [{"offset": max(0, block["Size"] - MIB), "size": MIB}]:
                end = row["offset"] // MIB * MIB
                if end - cursor >= MIB:
                    free_rows.append(
                        {
                            "id": f"{path}:free:{cursor}",
                            "device": text(block["Device"]),
                            "offset": cursor,
                            "size": end - cursor,
                            "free": True,
                            "filesystem": "",
                            "label": "Unallocated",
                            "uuid": "",
                            "mounts": [],
                            "mountable": False,
                            "canUnmount": False,
                        }
                    )
                cursor = max(cursor, ((row["offset"] + row["size"] + MIB - 1) // MIB) * MIB)
            rows = sorted(rows + free_rows, key=lambda row: row["offset"])
        # A blank, unpartitioned disk is the only target for initialising GPT.
        blank = (
            not table and len(related) == 1 and not block.get("IdUsage") and not block.get("IdType")
        )
        disks.append(
            {
                "id": path,
                "device": text(block["PreferredDevice"]),
                "size": block["Size"],
                "model": " ".join(
                    filter(None, [drive.get("Vendor", ""), drive.get("Model", "")])
                ).strip(),
                "serial": drive.get("Serial", ""),
                "table": table.get("Type", "none"),
                "reason": reason,
                "blank": blank,
                "layoutValid": valid_layout,
                "rows": rows,
            }
        )
    token = hashlib.sha256(json.dumps(objects, sort_keys=True, default=list).encode()).hexdigest()
    return {"ok": True, "token": token, "disks": disks}


def filesystem_usage(objects, path):
    interfaces = objects[path]
    encrypted = props(interfaces, "Encrypted")
    result = {"contentFilesystem": "", "usage": None, "usageStatus": "unmounted"}
    if encrypted:
        cleartext = encrypted.get("CleartextDevice", "/")
        if cleartext == "/":
            return {**result, "usageStatus": "locked"}
        interfaces = objects.get(cleartext, {})
        if props(interfaces, "Block").get("CryptoBackingDevice") != path:
            return {**result, "usageStatus": "unavailable"}
    result["contentFilesystem"] = props(interfaces, "Block").get("IdType", "")
    if PREFIX + "Filesystem" not in interfaces:
        return {**result, "usageStatus": "unavailable"}
    mounts = props(interfaces, "Filesystem").get("MountPoints", [])
    for mount in mounts:
        result["usageStatus"] = "unavailable"
        try:
            usage = shutil.disk_usage(text(mount))
        except OSError:
            continue
        if (
            usage.total > 0
            and 0 <= usage.used <= usage.total
            and 0 <= usage.free <= usage.total - usage.used
        ):
            result.update(
                usage={"total": usage.total, "used": usage.used, "free": usage.free},
                usageStatus="available",
            )
            break
    return result


def perform(bus, request):
    objects = bus.objects()
    state = inventory(objects)
    action = request.get("action")
    if action == "scan":
        # Usage is display-only, never part of a destructive operation's precondition.
        for disk in state["disks"]:
            for row in disk["rows"]:
                if not row["free"]:
                    row.update(filesystem_usage(objects, row["id"]))
        return state
    if action not in ("create", "delete", "format", "initialise", "mount", "unmount"):
        raise ValueError("Unknown operation.")
    if request.get("token") != state["token"]:
        raise ValueError("The disks changed. Refresh and review the operation again.")
    disk = next((d for d in state["disks"] if d["id"] == request.get("disk")), None)
    if not disk:
        raise ValueError("The selected disk is no longer available.")
    row = next((r for r in disk["rows"] if r["id"] == request.get("target")), None)
    if action in ("mount", "unmount"):
        if not row or not row["mountable"] or (action == "mount" and row["mounts"]):
            raise ValueError("The selected filesystem cannot be mounted.")
        if action == "unmount" and not row["canUnmount"]:
            raise ValueError("System mounts cannot be unmounted here.")
        bus.call(
            row["id"], "Filesystem", "Mount" if action == "mount" else "Unmount", "(a{sv})", ({},)
        )
    else:
        if disk["reason"]:
            raise ValueError(disk["reason"])
        expected = (
            disk["device"] if action in ("create", "initialise") else (row or {}).get("device")
        )
        if not expected or request.get("confirm") != expected:
            raise ValueError("Type the exact device path to confirm this destructive operation.")
        if action == "initialise":
            if not disk["blank"]:
                raise ValueError("Only blank disks can be initialised here.")
            bus.call(disk["id"], "Block", "Format", "(sa{sv})", ("gpt", {}))
        elif action == "create":
            size = request.get("sizeMiB")
            if (
                not row
                or not row["free"]
                or type(size) is not int
                or not 1 <= size <= row["size"] // MIB
            ):
                raise ValueError("Choose a whole number of MiB within the selected free space.")
            bus.call(
                disk["id"],
                "PartitionTable",
                "CreatePartition",
                "(ttssa{sv})",
                (row["offset"], size * MIB, LINUX_DATA, "", {}),
            )
        else:
            if not row or row["free"]:
                raise ValueError("Select a partition first.")
            if action == "delete":
                if disk["table"] != "gpt" or row["id"] == disk["id"]:
                    raise ValueError("Only GPT partitions can be deleted here.")
                bus.call(row["id"], "Partition", "Delete", "(a{sv})", ({},))
            else:
                filesystem, label = request.get("filesystem"), request.get("label", "")
                if filesystem not in FILESYSTEMS or not isinstance(label, str):
                    raise ValueError("Choose a supported filesystem and label.")
                limit = {"ext4": 16, "btrfs": 255, "vfat": 11, "exfat": 15, "ntfs": 32}[filesystem]
                if len(label.encode("utf-8")) > limit or any(ord(c) < 32 for c in label):
                    raise ValueError(
                        f"The label must be at most {limit} UTF-8 bytes with no control characters."
                    )
                if filesystem == "vfat" and any(c in label for c in '*?.,;:/\\|+=<>[]"'):
                    raise ValueError("The FAT label contains an unsupported character.")
                available, tool = bus.call(
                    ROOT + "/Manager", "Manager", "CanFormat", "(s)", (filesystem,)
                )
                if not available:
                    raise ValueError(f"Formatting {filesystem} needs the system tool: {tool}")
                options = {"label": label}
                if filesystem in ("ext4", "btrfs"):
                    options["take-ownership"] = True
                bus.call(row["id"], "Block", "Format", "(sa{sv})", (filesystem, options))
    return {"ok": True, "message": "Operation completed. Refreshing disks."}


class UDisks:
    def __init__(self):
        from gi.repository import Gio, GLib

        self.Gio, self.GLib = Gio, GLib
        self.connection = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

    def call(self, path, interface, method, signature, args):
        options = {}
        if signature.endswith("a{sv})"):
            options = {
                key: self.GLib.Variant("b" if isinstance(value, bool) else "s", value)
                for key, value in args[-1].items()
            }
            args = (*args[:-1], options)
        result = self.connection.call_sync(
            "org.freedesktop.UDisks2",
            path,
            PREFIX + interface,
            method,
            self.GLib.Variant(signature, args),
            None,
            self.Gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION,
            2147483647,
            None,
        )
        return result.unpack()

    def objects(self):
        result = self.connection.call_sync(
            "org.freedesktop.UDisks2",
            ROOT,
            "org.freedesktop.DBus.ObjectManager",
            "GetManagedObjects",
            None,
            None,
            self.Gio.DBusCallFlags.NONE,
            10000,
            None,
        )
        return result.unpack()[0]


def main():
    from gi.repository import GLib

    try:
        request = json.loads(sys.stdin.readline(65537))
        if not isinstance(request, dict):
            raise TypeError("Expected a JSON request object.")
        result = perform(UDisks(), request)
    except (ValueError, TypeError, OSError, GLib.Error) as error:
        print(json.dumps({"ok": False, "error": str(error)}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
