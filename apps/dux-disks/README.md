# Dux Disks

A native Quickshell partition manager using Dux's shared QML controls, live theme
and window chrome. UDisks2 handles disk access and native polkit authentication.
The interface never runs as root and never handles passwords.

Rows and disk segments have native hover/press feedback and quick selection
transitions that respect reduced motion. Unchanged scans preserve existing rows
instead of resetting their interaction state.

The layout adapts down to 360x320 logical pixels. Narrow windows stack filesystem,
size and mount details below each partition. Actions wrap, and the disk content
scrolls while window controls and safety messages stay visible.

Tiny regions on valid GPT disks are enlarged so they remain visible and selectable.
The map says when its scale is adjusted. Labels and tooltips keep the actual sizes.
Darker shading shows used space reported by mounted filesystems, including those
inside an already unlocked LUKS container. Locked, unmounted or unreadable usage
stays unknown, never empty. Filesystem usage is display-only and does not change
which disk operations are allowed. The app does not unlock encrypted volumes.

```sh
nix run path:.#dux-disks
```

Install `dux-disks` from this flake in your NixOS or Home Manager configuration.
It adds **Disks** to the launcher and the `ddisks` command.
Enable `services.udisks2.enable = true` on NixOS and use your desktop's polkit
agent. Filesystem tools must be available to the system UDisks daemon, not just
the app. Missing format tools produce an explicit error.

## Workflow

- Select a disk to see its proportional partition map and filesystem list.
- Select unallocated space, choose **New**, then enter its size in MiB.
- Select the new partition and choose **Format**: ext4, btrfs, FAT, exFAT or NTFS.
- **Delete** removes a partition. **Create GPT** initialises disks with no recognised
  partition table or filesystem signature. This does not prove a disk has no data.
- **Mount** and **Unmount** use UDisks and its normal authorisation policy.

Changes apply immediately, one operation at a time. Every destructive action
requires typing its exact device path. There is no undo. Back up your data.
Creating a partition and formatting it are separate operations. If formatting
fails, the unformatted partition remains available for retry.

The helper re-reads UDisks state and rejects outdated confirmations. Disks with
mounted filesystems, static configuration, swap, encryption, RAID, volume
management or active UDisks jobs cannot be edited. System mounts cannot be
unmounted from this app. Non-GPT tables are inspection-only. The app deliberately
does not offer resize/move, copying, recovery, encryption or partition flags.

Do not edit the same disk in another tool concurrently. UDisks has no atomic
compare-and-swap between inventory checks and authorised operations. Authentication
can take time, and another program or unplugged device can change state then.
Do not disconnect a disk while an operation is running. Closing the window is
disabled during work, but killing the process does not guarantee cancellation.

## Development

```sh
cd apps/dux-disks
python3 -m unittest discover -s tests -v
cd ../..
nix build path:.#dux-disks --no-link -L
```

The package runs backend safety tests, private D-Bus contract tests and headless
QML workflow checks at 1x and 1.5x scaling, including narrow, short and wide windows,
live dialog resizing, pointer/keyboard interaction, selection animations and reduced motion.
All mutation tests use fakes, never the host's disks.

Without Nix, provide Quickshell, Python with PyGObject, UDisks2 and DCommon.
Place `DCommon` and the existing `dux-images/ThemeBridge.qml` beside `shell.qml`,
replace `@helper@` in `DisksWindow.qml` with a launcher for `python3 -I backend.py`,
then run `quickshell -p shell.qml`.
