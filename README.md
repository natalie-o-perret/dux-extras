# Dux plugins

Plugins for [Dux Shell](https://github.com/duxlabs-dev/dux-shell).

| Plugin | What it does |
| --- | --- |
| [Dux Secrets](duxSecrets) | Bar popout with an authenticator, your keyrings and your certificates |
| [Monitor Sigils](monitorSigils) | Rose portal on monitor focus and flames along window movement edges |

## Install

Each folder is a complete plugin. Install it from the Dux plugin browser, or copy
the folder to `~/.config/dms/plugins/`. Check the plugin's README for its
dependencies.

With Nix, the flake has a package per plugin: `dux-secrets` and `monitor-sigils`.
Each one installs its plugin under `share/dms/plugins/<id>`.

## Checks

```sh
nix develop --command ruff check duxSecrets tests
nix develop --command env PYTHONPATH=duxSecrets python -m unittest discover -s tests -v
nix build .#dux-secrets .#monitor-sigils
nix develop --command env PYTHONPATH=duxSecrets \
  DUX_SECRETS_HELPER="$PWD/result/bin/dux-secrets-helper" \
  DUX_AUTHENTICATOR_HELPER="$PWD/result/bin/dux-authenticator-helper" \
  python tests/integration.py
nix develop --command python tests/wayland_smoke.py /path/to/dms/quickshell
```

The integration test starts GNOME Keyring on a private session bus with a
temporary home. Never run mutation tests against your real provider.
The Wayland test uses a separate headless compositor and synthetic values.
KWallet, KeePassXC and graphical provider authorisation prompts still need live validation.
