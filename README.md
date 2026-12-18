# Dux extras

Plugins and apps for [Dux Shell](https://github.com/duxlabs-dev/dux-shell).

## Plugins

| Plugin | What it does |
| --- | --- |
| [Dux Secrets](plugins/duxSecrets) | Bar popout with an authenticator, your keyrings and your certificates |
| [Dux Animations](plugins/duxAnimations) | Rose portal on monitor focus and flames along window movement edges |
| [Dux Tailscale](plugins/duxTailscale) | Connection status, searchable devices and SSH in your terminal |

Each plugin folder is complete. Install it from the Dux plugin browser, or copy
the folder to `~/.config/dms/plugins/`. Check the plugin's README for its
dependencies.

## Apps

| App | What it does |
| --- | --- |
| [Images](apps/dux-images) | Image viewer and editor: adjustments, crop, export and confirmed trash. Originals are never overwritten |
| [Disks](apps/dux-disks) | Native partition manager with a disk map, GPT partitions, formatting and mounting |
| [NixOS](apps/dux-nix) | System profile, application choices, checkout status and build preview. Deployment settings come from the consuming NixOS configuration |

## Nix

The flake has a package per plugin and app: `dux-secrets`, `dux-animations`, `dux-tailscale`,
`dux-images`, `dux-disks` and `dux-nix`. Plugins install under `share/dms/plugins/<id>`.

```nix
inputs.dux-extras.url = "github:natalie-o-perret/dux-extras";
```

## Checks

GitHub Actions checks Nix formatting, flake evaluation and all six package builds
on pull requests and pushes to `main`. Package builds run their own lint and tests.

```sh
nix develop --command ruff check plugins/duxSecrets tests
nix develop --command env PYTHONPATH=plugins/duxSecrets python -m unittest discover -s tests -v
nix build .#dux-secrets .#dux-animations .#dux-tailscale .#dux-images .#dux-disks .#dux-nix
nix develop --command env PYTHONPATH=plugins/duxSecrets \
  DUX_SECRETS_HELPER="$PWD/result/bin/dux-secrets-helper" \
  DUX_AUTHENTICATOR_HELPER="$PWD/result/bin/dux-authenticator-helper" \
  python tests/integration.py
nix develop --command python tests/wayland_smoke.py /path/to/dms/quickshell
```

`tests/` covers Dux Secrets. Images runs its own checks during `nix build .#dux-images`.
Tailscale runs its model and operator-grant checks during `nix build .#dux-tailscale`.
Disks runs backend, private D-Bus and headless QML checks during `nix build .#dux-disks`.
The integration test starts GNOME Keyring on a private session bus with a
temporary home. Never run mutation tests against your real provider.
The Wayland test uses a separate headless compositor and synthetic values.
KWallet, KeePassXC and graphical provider authorisation prompts still need live validation.
