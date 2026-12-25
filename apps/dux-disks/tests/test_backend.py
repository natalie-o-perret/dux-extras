import copy
import unittest
from types import SimpleNamespace
from unittest import mock

import backend as b

DISK = b.ROOT + "/block_devices/sdz"
PART = DISK + "1"
DRIVE = b.ROOT + "/drives/test"
CLEAR = b.ROOT + "/block_devices/dm_0"


def block(device, size, **kwargs):
    return {
        "Device": list((device + "\0").encode()),
        "PreferredDevice": list((device + "\0").encode()),
        "Size": size,
        "Drive": DRIVE,
        "DeviceNumber": 123,
        "ReadOnly": False,
        "IdUsage": "",
        "IdType": "",
        "IdUUID": "",
        **kwargs,
    }


def fixture():
    return {
        DRIVE: {b.PREFIX + "Drive": {"Model": "Test disk", "Serial": "test-123"}},
        DISK: {
            b.PREFIX + "Block": block("/dev/sdz", 100 * b.MIB),
            b.PREFIX + "PartitionTable": {"Type": "gpt", "Partitions": [PART]},
        },
        PART: {
            b.PREFIX + "Block": block(
                "/dev/sdz1", 20 * b.MIB, IdUsage="filesystem", IdType="ext4", IdUUID="original"
            ),
            b.PREFIX + "Partition": {"Table": DISK, "Offset": b.MIB, "Size": 20 * b.MIB},
            b.PREFIX + "Filesystem": {"MountPoints": []},
        },
    }


def unlocked_fixture():
    objects = fixture()
    objects[PART][b.PREFIX + "Block"].update(IdUsage="crypto", IdType="crypto_LUKS")
    del objects[PART][b.PREFIX + "Filesystem"]
    objects[PART][b.PREFIX + "Encrypted"] = {"CleartextDevice": CLEAR}
    objects[CLEAR] = {
        b.PREFIX + "Block": block(
            "/dev/dm-0",
            20 * b.MIB,
            Drive="/",
            CryptoBackingDevice=PART,
            IdUsage="filesystem",
            IdType="ext4",
        ),
        b.PREFIX + "Filesystem": {"MountPoints": [list(b"/run/media/test/Data\0")]},
    }
    return objects


class FakeBus:
    def __init__(self):
        self.data = fixture()
        self.calls = []
        self.available = True

    def objects(self):
        return self.data

    def call(self, *args):
        self.calls.append(args)
        if args[2] == "CanFormat":
            return self.available, "mkfs.test"
        return ()


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.bus = FakeBus()

    def request(self, action, **kwargs):
        state = b.inventory(self.bus.data)
        return {
            "action": action,
            "token": state["token"],
            "disk": DISK,
            "target": PART,
            "confirm": "/dev/sdz1",
            **kwargs,
        }

    def change_block(self, **kwargs):
        self.bus.data[PART][b.PREFIX + "Block"].update(kwargs)

    def reject(self, request):
        with self.assertRaises(ValueError):
            b.perform(self.bus, request)
        self.assertFalse(any(c[2] != "CanFormat" for c in self.bus.calls))

    def test_inventory_and_aligned_free_space(self):
        disk = b.perform(self.bus, {"action": "scan"})["disks"][0]
        self.assertEqual(disk["device"], "/dev/sdz")
        self.assertEqual(disk["reason"], "")
        self.assertEqual(
            [(r["offset"] // b.MIB, r["size"] // b.MIB) for r in disk["rows"]], [(1, 20), (21, 78)]
        )
        self.assertFalse(self.bus.calls)

    def test_free_space_rounds_inward_and_skips_tiny_gaps(self):
        self.bus.data[PART][b.PREFIX + "Partition"]["Size"] += 1
        free = b.inventory(self.bus.data)["disks"][0]["rows"][-1]
        self.assertEqual(free["offset"], 22 * b.MIB)
        self.assertEqual(free["size"], 77 * b.MIB)

    def test_usage_refresh_does_not_change_confirmation_token(self):
        self.bus.data[PART][b.PREFIX + "Filesystem"]["MountPoints"] = [list(b"/test/data\0")]
        with mock.patch.object(b.shutil, "disk_usage") as usage:
            usage.return_value = SimpleNamespace(total=100, used=40, free=60)
            first = b.perform(self.bus, {"action": "scan"})
            usage.return_value = SimpleNamespace(total=100, used=50, free=50)
            second = b.perform(self.bus, {"action": "scan"})
        self.assertEqual(first["token"], second["token"])
        self.assertEqual(first["disks"][0]["rows"][0]["usage"]["used"], 40)
        self.assertEqual(second["disks"][0]["rows"][0]["usage"]["used"], 50)
        self.assertFalse(self.bus.calls)

    def test_only_mounted_filesystems_are_probed(self):
        for filesystem in (True, False):
            with self.subTest(filesystem=filesystem):
                self.bus.data = fixture()
                if not filesystem:
                    del self.bus.data[PART][b.PREFIX + "Filesystem"]
                with mock.patch.object(b.shutil, "disk_usage") as usage:
                    row = b.perform(self.bus, {"action": "scan"})["disks"][0]["rows"][0]
                usage.assert_not_called()
                self.assertIsNone(row["usage"])
                self.assertEqual(row["usageStatus"], "unmounted" if filesystem else "unavailable")

    def test_unlocked_usage_keeps_encrypted_volume_protected(self):
        self.bus.data = unlocked_fixture()
        with mock.patch.object(
            b.shutil, "disk_usage", return_value=SimpleNamespace(total=100, used=40, free=60)
        ) as usage:
            state = b.perform(self.bus, {"action": "scan"})
        usage.assert_called_once_with("/run/media/test/Data")
        self.assertEqual(len(state["disks"]), 1)
        row = state["disks"][0]["rows"][0]
        self.assertEqual(row["filesystem"], "crypto_LUKS")
        self.assertEqual(row["contentFilesystem"], "ext4")
        self.assertEqual(row["usageStatus"], "available")
        self.assertEqual(row["usage"], {"total": 100, "used": 40, "free": 60})
        self.assertFalse(row["mountable"] or row["canUnmount"])
        for action in ("create", "delete", "format", "initialise", "mount", "unmount"):
            self.reject(self.request(action))

    def test_locked_or_invalid_cleartext_never_reports_free_space(self):
        for cleartext in ("/", "/missing", CLEAR):
            with self.subTest(cleartext=cleartext):
                self.bus.data = unlocked_fixture()
                self.bus.data[PART][b.PREFIX + "Encrypted"]["CleartextDevice"] = cleartext
                self.bus.data[CLEAR][b.PREFIX + "Block"]["CryptoBackingDevice"] = "/wrong"
                with mock.patch.object(b.shutil, "disk_usage") as usage:
                    row = b.perform(self.bus, {"action": "scan"})["disks"][0]["rows"][0]
                usage.assert_not_called()
                self.assertIsNone(row["usage"])
                self.assertEqual(
                    row["usageStatus"], "locked" if cleartext == "/" else "unavailable"
                )

    def test_usage_retries_mounts_and_handles_inaccessible_filesystems(self):
        self.bus.data[PART][b.PREFIX + "Filesystem"]["MountPoints"] = [
            list(b"/test/first\0"),
            list(b"/test/second\0"),
        ]
        for result, available in (
            (OSError("gone"), False),
            (SimpleNamespace(total=0, used=0, free=0), False),
            (SimpleNamespace(total=100, used=-1, free=50), False),
            (SimpleNamespace(total=100, used=80, free=50), False),
            (SimpleNamespace(total=100, used=40, free=60), True),
            (SimpleNamespace(total=100, used=40, free=50), True),
        ):
            with self.subTest(result=result), mock.patch.object(
                b.shutil, "disk_usage", side_effect=[PermissionError("denied"), result]
            ) as usage:
                row = b.perform(self.bus, {"action": "scan"})["disks"][0]["rows"][0]
                self.assertEqual(
                    usage.call_args_list, [mock.call("/test/first"), mock.call("/test/second")]
                )
                self.assertEqual(row["usageStatus"], "available" if available else "unavailable")
                if available:
                    self.assertEqual(row["usage"]["used"], 40)
                else:
                    self.assertIsNone(row["usage"])

    def test_create_exact_wire_arguments(self):
        free = b.inventory(self.bus.data)["disks"][0]["rows"][-1]
        b.perform(
            self.bus, self.request("create", target=free["id"], confirm="/dev/sdz", sizeMiB=78)
        )
        self.assertEqual(
            self.bus.calls,
            [
                (
                    DISK,
                    "PartitionTable",
                    "CreatePartition",
                    "(ttssa{sv})",
                    (21 * b.MIB, 78 * b.MIB, b.LINUX_DATA, "", {}),
                )
            ],
        )

    def test_create_invalid_sizes_and_targets(self):
        free = b.inventory(self.bus.data)["disks"][0]["rows"][-1]
        for size in (0, -1, 79, 1.5, True, "1", None):
            with self.subTest(size=size):
                self.reject(
                    self.request("create", target=free["id"], confirm="/dev/sdz", sizeMiB=size)
                )
        self.reject(self.request("create", confirm="/dev/sdz", sizeMiB=1))

    def test_delete_exact_wire_arguments(self):
        b.perform(self.bus, self.request("delete"))
        self.assertEqual(self.bus.calls, [(PART, "Partition", "Delete", "(a{sv})", ({},))])

    def test_confirmation_and_stale_identity(self):
        self.reject(self.request("delete", confirm="/dev/sdz"))
        for mutation in (
            lambda: self.change_block(IdUUID="replacement"),
            lambda: self.change_block(DeviceNumber=999),
            lambda: self.bus.data[DRIVE][b.PREFIX + "Drive"].update(Serial="replacement"),
            lambda: self.bus.data.pop(PART),
        ):
            self.bus = FakeBus()
            request = self.request("delete")
            mutation()
            self.reject(request)

    def test_fail_closed_for_unsupported_or_in_use_disks(self):
        changes = [
            (b.PREFIX + "Block", "ReadOnly", True),
            (b.PREFIX + "Block", "Configuration", [("fstab", {})]),
            (b.PREFIX + "Block", "IdUsage", "crypto"),
            (b.PREFIX + "Block", "IdUsage", "raid"),
            (b.PREFIX + "Block", "IdUsage", "other"),
            (b.PREFIX + "Block", "IdType", "swap"),
            (b.PREFIX + "Block", "MDRaidMember", "/raid"),
            (b.PREFIX + "Block", "CryptoBackingDevice", "/encrypted"),
            (b.PREFIX + "Filesystem", "MountPoints", [list(b"/\0")]),
            (b.PREFIX + "Partition", "IsContainer", True),
            (b.PREFIX + "Partition", "IsContained", True),
        ]
        for interface, key, value in changes:
            with self.subTest(key=key, value=value):
                self.bus = FakeBus()
                self.bus.data[PART][interface][key] = value
                for action in ("create", "delete", "format", "initialise"):
                    self.reject(self.request(action))

    def test_mounted_sibling_blocks_editing_unmounted_partition(self):
        self.bus.data[PART + "2"] = copy.deepcopy(self.bus.data[PART])
        self.bus.data[PART + "2"][b.PREFIX + "Filesystem"]["MountPoints"] = [list(b"/mnt/data\0")]
        self.reject(self.request("delete"))

    def test_busy_and_incomplete_tables(self):
        self.bus.data["/job"] = {b.PREFIX + "Job": {"Objects": [PART]}}
        self.reject(self.request("delete"))
        del self.bus.data["/job"]
        self.bus.data[DISK][b.PREFIX + "PartitionTable"]["Partitions"].append("/missing")
        self.reject(self.request("delete"))

    def test_dos_table_is_inspection_only(self):
        self.bus.data[DISK][b.PREFIX + "PartitionTable"]["Type"] = "dos"
        self.reject(self.request("delete"))

    def test_invalid_layout_is_inspection_only(self):
        for offset, size in ((-1, b.MIB), (b.MIB, 0), (99 * b.MIB, 2 * b.MIB)):
            self.bus = FakeBus()
            self.bus.data[PART][b.PREFIX + "Partition"].update(Offset=offset, Size=size)
            self.reject(self.request("delete"))
        self.bus = FakeBus()
        self.bus.data[PART + "2"] = copy.deepcopy(self.bus.data[PART])
        self.reject(self.request("delete"))

    def test_initialise_only_blank_disks(self):
        self.reject(self.request("initialise", confirm="/dev/sdz"))
        del self.bus.data[PART]
        del self.bus.data[DISK][b.PREFIX + "PartitionTable"]
        b.perform(self.bus, self.request("initialise", confirm="/dev/sdz"))
        self.assertEqual(self.bus.calls, [(DISK, "Block", "Format", "(sa{sv})", ("gpt", {}))])

    def test_existing_raw_filesystem_is_not_blank(self):
        del self.bus.data[PART]
        del self.bus.data[DISK][b.PREFIX + "PartitionTable"]
        self.bus.data[DISK][b.PREFIX + "Block"].update(IdUsage="filesystem", IdType="ext4")
        self.reject(self.request("initialise", confirm="/dev/sdz"))

    def test_format_checks_tools_and_exact_options(self):
        b.perform(self.bus, self.request("format", filesystem="ext4", label="Data"))
        self.assertEqual(
            self.bus.calls[-1],
            (
                PART,
                "Block",
                "Format",
                "(sa{sv})",
                ("ext4", {"label": "Data", "take-ownership": True}),
            ),
        )
        self.bus.calls.clear()
        self.bus.available = False
        self.reject(self.request("format", filesystem="exfat"))

    def test_invalid_filesystem_and_labels(self):
        for filesystem, label in (
            ("gpt", ""),
            ("ext4", "x" * 17),
            ("vfat", "bad/name"),
            ("ext4", "a\0b"),
            ("ext4", "\u00fc" * 9),
            ("ntfs", []),
        ):
            with self.subTest(filesystem=filesystem, label=label):
                self.reject(self.request("format", filesystem=filesystem, label=label))

    def test_mount_and_unmount_and_system_mount_protection(self):
        b.perform(self.bus, self.request("mount"))
        self.assertEqual(self.bus.calls.pop(), (PART, "Filesystem", "Mount", "(a{sv})", ({},)))
        for mount in ("/", "/boot", "/home", "/nix", "/mnt", "/run/mediaevil/data"):
            self.bus.data[PART][b.PREFIX + "Filesystem"]["MountPoints"] = [list(mount.encode())]
            self.reject(self.request("unmount"))
        self.bus.data[PART][b.PREFIX + "Filesystem"]["MountPoints"] = [
            list(b"/run/media/test/Data\0")
        ]
        b.perform(self.bus, self.request("unmount"))
        self.assertEqual(self.bus.calls.pop(), (PART, "Filesystem", "Unmount", "(a{sv})", ({},)))

    def test_configured_filesystems_cannot_be_unmounted(self):
        self.change_block(Configuration=[("fstab", {})])
        for mount in ("/mnt/data", "/media/Data", "/run/media/test/Data"):
            with self.subTest(mount=mount):
                self.bus.data[PART][b.PREFIX + "Filesystem"]["MountPoints"] = [
                    list((mount + "\0").encode())
                ]
                self.reject(self.request("unmount"))
                row = b.inventory(self.bus.data)["disks"][0]["rows"][0]
                self.assertFalse(row["canUnmount"])

    def test_missing_targets_and_unknown_actions(self):
        self.reject(self.request("delete", target="/missing"))
        self.reject(self.request("delete", disk="/missing"))
        self.reject(self.request("run-shell"))

    def test_udisks_errors_are_not_swallowed(self):
        def fail(*args):
            raise RuntimeError("Not authorised")

        self.bus.call = fail
        with self.assertRaisesRegex(RuntimeError, "Not authorised"):
            b.perform(self.bus, self.request("delete"))


if __name__ == "__main__":
    unittest.main()
