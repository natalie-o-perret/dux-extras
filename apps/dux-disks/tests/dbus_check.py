"""Exercise the installed helper against a private, fake UDisks bus."""

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

from gi.repository import Gio, GLib

sys.path.insert(0, str(Path(__file__).parent))
sys.path.insert(0, str(Path(__file__).parent.parent))
import backend as b
from test_backend import CLEAR, DISK, PART, fixture, unlocked_fixture

objects = fixture()
calls = []
deny = False
signatures = {
    "Device": "ay",
    "PreferredDevice": "ay",
    "Size": "t",
    "Drive": "o",
    "DeviceNumber": "t",
    "ReadOnly": "b",
    "IdUsage": "s",
    "IdType": "s",
    "IdUUID": "s",
    "Model": "s",
    "Serial": "s",
    "Type": "s",
    "Partitions": "ao",
    "Table": "o",
    "Offset": "t",
    "MountPoints": "aay",
    "CleartextDevice": "o",
    "CryptoBackingDevice": "o",
}
connection = Gio.bus_get_sync(Gio.BusType.SESSION, None)
connection.call_sync(
    "org.freedesktop.DBus",
    "/org/freedesktop/DBus",
    "org.freedesktop.DBus",
    "RequestName",
    GLib.Variant("(su)", ("org.freedesktop.UDisks2", 0)),
    None,
    Gio.DBusCallFlags.NONE,
    1000,
    None,
)


def handle(conn, sender, path, interface, method, parameters, invocation):
    if method == "GetManagedObjects":
        data = {
            path: {
                interface: {
                    key: GLib.Variant(signatures[key], value) for key, value in props.items()
                }
                for interface, props in interfaces.items()
            }
            for path, interfaces in objects.items()
        }
        invocation.return_value(GLib.Variant("(a{oa{sa{sv}}})", (data,)))
        return
    calls.append((path, interface, method, parameters.get_type_string(), parameters.unpack()))
    if deny:
        invocation.return_dbus_error(
            "org.freedesktop.UDisks2.Error.NotAuthorized", "Test authentication cancelled"
        )
    elif method == "CanFormat":
        invocation.return_value(GLib.Variant("(bs)", (True, "")))
    elif method == "CreatePartition":
        invocation.return_value(GLib.Variant("(o)", (PART + "2",)))
    elif method == "Mount":
        invocation.return_value(GLib.Variant("(s)", ("/run/media/test/Data",)))
    else:
        invocation.return_value(GLib.Variant("()", ()))


def register(path, interface, methods):
    info = Gio.DBusNodeInfo.new_for_xml(
        f'<node><interface name="{interface}">{methods}</interface></node>'
    )
    connection.register_object(path, info.interfaces[0], handle, None, None)


register(
    b.ROOT,
    "org.freedesktop.DBus.ObjectManager",
    """
<method name="GetManagedObjects"><arg type="a{oa{sa{sv}}}" direction="out"/></method>""",
)
register(
    DISK,
    b.PREFIX + "PartitionTable",
    """
<method name="CreatePartition"><arg type="t" direction="in"/><arg type="t" direction="in"/>
<arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="a{sv}" direction="in"/>
<arg type="o" direction="out"/></method>""",
)
for path in (DISK, PART):
    register(
        path,
        b.PREFIX + "Block",
        """<method name="Format"><arg type="s" direction="in"/>
<arg type="a{sv}" direction="in"/></method>""",
    )
register(
    PART,
    b.PREFIX + "Partition",
    """<method name="Delete"><arg type="a{sv}" direction="in"/></method>""",
)
register(
    PART,
    b.PREFIX + "Filesystem",
    """
<method name="Mount"><arg type="a{sv}" direction="in"/><arg type="s" direction="out"/></method>
<method name="Unmount"><arg type="a{sv}" direction="in"/></method>""",
)
register(
    b.ROOT + "/Manager",
    b.PREFIX + "Manager",
    """
<method name="CanFormat"><arg type="s" direction="in"/><arg type="b" direction="out"/>
<arg type="s" direction="out"/></method>""",
)
loop = GLib.MainLoop()
thread = threading.Thread(target=loop.run, daemon=True)
thread.start()
helper = str(Path(sys.argv[1]) / "bin/dux-disks-helper")


def run(request, success=True):
    result = subprocess.run(
        [helper],
        input=json.dumps(request) + "\n",
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
        env={**os.environ, "DBUS_SYSTEM_BUS_ADDRESS": os.environ["DBUS_SESSION_BUS_ADDRESS"]},
    )
    response = json.loads(result.stdout)
    assert response["ok"] == success and result.returncode == (0 if success else 1), result
    return response


try:
    state = run({"action": "scan"})
    expected = b.inventory(objects)
    expected["disks"][0]["rows"][0].update(
        contentFilesystem="ext4", usage=None, usageStatus="unmounted"
    )
    assert state == expected
    base = {"token": state["token"], "disk": DISK, "target": PART, "confirm": "/dev/sdz1"}
    free = state["disks"][0]["rows"][-1]
    run({**base, "action": "create", "target": free["id"], "confirm": "/dev/sdz", "sizeMiB": 8})
    assert calls[-1] == (
        DISK,
        b.PREFIX + "PartitionTable",
        "CreatePartition",
        "(ttssa{sv})",
        (21 * b.MIB, 8 * b.MIB, b.LINUX_DATA, "", {}),
    ), calls
    run({**base, "action": "format", "filesystem": "ext4", "label": "Data"})
    assert calls[-1][-1] == ("ext4", {"label": "Data", "take-ownership": True}), calls
    run({**base, "action": "mount"})
    assert calls[-1][2:4] == ("Mount", "(a{sv})"), calls
    objects[PART][b.PREFIX + "Filesystem"]["MountPoints"] = [list(b"/run/media/test/Data\0")]
    base["token"] = run({"action": "scan"})["token"]
    run({**base, "action": "unmount"})
    objects[PART][b.PREFIX + "Filesystem"]["MountPoints"] = []
    base["token"] = run({"action": "scan"})["token"]
    deny = True
    result = run({**base, "action": "delete"}, success=False)
    assert "Test authentication cancelled" in result["error"]
    deny = False
    run({**base, "action": "delete"})
    assert calls[-1][2:4] == ("Delete", "(a{sv})"), calls
    del objects[PART]
    del objects[DISK][b.PREFIX + "PartitionTable"]
    base["token"] = run({"action": "scan"})["token"]
    run({**base, "action": "initialise", "confirm": "/dev/sdz"})
    assert calls[-1][-1] == ("gpt", {}), calls
    objects.clear()
    objects.update(unlocked_fixture())
    state = run({"action": "scan"})
    row = state["disks"][0]["rows"][0]
    assert row["filesystem"] == "crypto_LUKS" and row["contentFilesystem"] == "ext4", row
    assert row["usage"] is None and row["usageStatus"] == "unavailable", row
    count = len(calls)
    run({**base, "token": state["token"], "action": "delete"}, success=False)
    assert len(calls) == count
    objects[PART][b.PREFIX + "Encrypted"]["CleartextDevice"] = "/"
    del objects[CLEAR]
    row = run({"action": "scan"})["disks"][0]["rows"][0]
    assert row["usage"] is None and row["usageStatus"] == "locked", row
    print(
        "Private D-Bus checks passed: scan, create, format, mount, unmount, delete, GPT "
        "and authorisation failure, plus locked/unlocked encrypted inventory"
    )
finally:
    loop.quit()
    thread.join(timeout=2)
