# Dux Tailscale

A Dux Shell bar widget and manager for Tailscale.

- Connection state in the bar and a control centre toggle
- Search devices by hostname, MagicDNS name, address, operating system or owner
- Virtualised device lists with recycled rows for large tailnets
- SSH in the default terminal through a device's terminal button or Ctrl+Enter
- Address copying, exit nodes, routes, DNS, account switching and Taildrop

## Requirements

Dux Shell 2.0 or later, the `tailscale` CLI and a running `tailscaled` daemon.
SSH actions also need OpenSSH and `xdg-terminal-exec`, with a default terminal
configured. Changing Tailscale settings requires operator privileges.

## SSH

The hostname is preferred so existing SSH `Host` rules still match. MagicDNS
and the Tailscale IP are fallbacks. SSH uses the user's normal configuration,
remote username, keys and host-key checks. No remote username is hardcoded.

The selected device is checked against the latest snapshot before launch.
Offline, removed, self and Mullvad devices cannot launch SSH. No connection is
started automatically and command arguments never pass through a shell.

Plain Enter copies the selected address. Ctrl+Enter opens SSH. Up and Down
select a result, and Escape clears the search.

## Nix

Build with `nix build .#dux-tailscale`. The package installs under
`share/dms/plugins/duxTailscale` and pins the terminal launcher and SSH executable.
Enable that directory through the Dux Home Manager plugin configuration.

For a preview without installation, leave Dux Shell running and run from the
repository root:

```sh
nix develop --command python plugins/duxTailscale/preview.py
```

The preview uses the live local daemon. Its controls are functional. Escape or
the close button exits. If Dux is not running, set `DMS_QML_ROOT` to its installed
QML directory.

## Tests

```sh
nix build .#dux-tailscale
nix develop --command python plugins/duxTailscale/tests/test_browser.py /path/to/installed/dms
```

The browser test runs the real components on a private headless compositor with
2,100 synthetic peers and a fake terminal. It checks row reuse, search, mouse
and keyboard actions, stale-device guards and preview opening and closing at
1x and 1.5x scale. No real host is contacted.

## Licence

Adapted from [Dankscale](https://github.com/dwright134/dms-dankscale) v0.6.0.
The upstream MIT licence is preserved in [LICENSE](LICENSE).
