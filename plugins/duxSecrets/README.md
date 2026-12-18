# Dux Secrets

One native Dux Shell plugin with a single bar button. It opens a popout with three
tabs: **Authenticator** (the default) for local two-factor codes, **Vault** for
system keyrings and **Certificates** for local certificate stores. They use
Dux's own controls, live theme and file browser. While a provider prompt is open,
the popout releases the keyboard and stops closing on outside clicks, so the
prompt can take focus.
Inspired by secretui's collections, labels and arbitrary application attributes.

## Features

- Browse and search entry metadata across all unlocked keyrings, or one keyring,
  without loading secret values
- Create, rename, lock, unlock and explicitly delete keyrings
- Create entries and edit labels or JSON attributes independently
- Explicitly reveal or copy text and binary secrets (Auto, Base64 or hex)
- Replace secret bytes without changing the label, attributes or content type
- Reveal expires after 30 seconds, closing clears the panel's state
- Clipboard uses `wl-copy --sensitive` for up to 30 seconds. Browsers can read one
  paste twice, so every paste in that window gets the value

Secrets manages the existing `org.freedesktop.secrets` provider.
It does not manage SSH/GPG keys. General keyring metadata export/import and
repair are not included.

## Certificates

- Lists the system trust bundle, browser NSS databases (Chromium/Helium, Zen,
  Firefox, LibreWolf) and certificate files in `~/.pki`, `~/.ssl`, `~/.certs` and
  the .NET user stores. Stores are only read, never changed
- Pairs certificates with their private key when one is available (key files,
  unencrypted PKCS#12, NSS key databases)
- Exports any certificate as PEM, and certificates with a key as a `.p12`
  encrypted with your passphrase. Keys never reach the UI. Exports never overwrite
- NSS key exports use `pk12util` with the passphrase on an inherited pipe. A
  browser profile with a primary password must export from the browser instead
- Automatically discovers USB YubiKeys with an enabled smart-card interface.
  While Certificates is open, insertion/removal is checked every two seconds.
  Each key is a store, with PIV slot numbers in the list and details
- Reads PIV certificates and exports their public PEM, never their private keys.
  Matching slot-key metadata is shown when supported, otherwise key presence is
  unknown. Discovery never verifies a PIN, signs, changes a device or stops agents
- Missing Python support or an unavailable PC/SC service appears as an unreadable
  YubiKey store. No connected smart-card YubiKey simply adds no store. Busy or
  disabled PIV stores can be retried with Refresh. NFC, OATH and FIDO are not included

## Authenticator

- TOTP codes with live countdown rings, search and sensitive clipboard copying
- HOTP with an explicit next-counter button, without JavaScript number rounding
- SHA1, SHA256 and SHA512, six or eight digits, configurable TOTP periods
- Import standard `otpauth://` URIs, QR images and Google Authenticator export QRs
- Google exports split across several QRs are imported only when all parts arrive
- Text files with one `otpauth://` URI per line, imported all at once or not at all
- Drag accounts by their handle to reorder them, or focus the handle and use Up/Down
- Edit an account with its pencil button: labels, type, algorithm, digits, period or
  counter, and a write-only seed replacement. The same form holds Remove
- Explicit webcam scanning, with device selection, progress, cancellation and timeout
- Encrypted Aegis-compatible backup export and restore

Open **Authenticator > Import / Add**. In Google Authenticator, choose
**Transfer accounts > Export accounts** and select the accounts to move.
Choose your camera and show each QR from that export. Alternatively, select all
its QR images together. QR images can also contain ordinary `otpauth://` accounts.
Only local PNG, JPEG and WebP files are accepted. Nothing is sent to a server.
QR images contain your seeds, so protect any copies you save yourself.

Compare codes with Google Authenticator across several cycles before relying on
the import. Use **Backup** to save an encrypted JSON file with a passphrase of at
least 12 characters. Export never overwrites an existing file. Keep the passphrase
separately and check the backup on another device before deleting the phone's accounts.
Save to a local filesystem with hard-link support, then copy the encrypted file to
removable media if needed. Direct export to FAT filesystems is not supported.
Physical camera scanning and import into an actual Aegis phone still need validation.

Restore is under **Import / Add > Restore encrypted backup**. Only encrypted
Aegis files are accepted. Unsupported account types or parameters reject the whole
import, rather than silently dropping accounts. Imports preserve OTP fields, not
Aegis icons, groups or notes. Duplicates keep the existing account and HOTP counter.
Cloud sync, Steam codes and Google-format export are not included.
Existing accounts from version 0.2.0 stay in the same keyring item. Separating the
plugins does not migrate or reset seeds, account IDs or HOTP counters.

## Install

### Plugin browser or by hand

The Dux plugin browser copies this folder to `~/.config/dms/plugins/duxSecrets`.
You can also copy it there yourself. Then install from your distro:

- Python 3.11 or newer with the `secretstorage`, `cryptography` and `protobuf` modules
- `wl-clipboard`
- `zbar`, only to import QR images or scan with a camera
- NSS tools (`pk12util`), only to export browser keys as `.p12`
- `yubikey-manager` with its Python modules and a running PC/SC service (`pcscd`),
  only for YubiKey PIV certificates. The plugin does not enable device interfaces

If a Python module is missing, the plugin says which ones to install.

### Nix / Home Manager

The flake packages the plugin with its helpers and dependencies:

```nix
inputs.dux-extras.url = "github:natalie-o-perret/dux-extras";
inputs.dux-extras.inputs.nixpkgs.follows = "nixpkgs";
```

```nix
let
  secrets = inputs.dux-extras.packages.${pkgs.stdenv.hostPlatform.system}.dux-secrets;
in {
  programs.dank-material-shell.plugins.duxSecrets = {
    enable = true;
    src = "${secrets}/share/dms/plugins/duxSecrets";
  };
}
```

Rebuild, then add **Secrets** to the bar in Dux settings. If Dux still has an old
plugin folder cached, restart `dms.service` once.

The Nix package includes YubiKey Python support. Enable the host's smart-card
service separately if needed, for example `services.pcscd.enable = true;` on NixOS.
Physical hotplug and coexistence with other smart-card applications still need
real-device validation.

### Shortcut

With one widget on each desired niri output, the toggle command on the focused output is:

```sh
dms ipc call dux-secrets toggle
```

Use it in a niri `spawn` binding. Both panels support Tab, list arrow
keys, Ctrl+F for search and Escape to cancel or close.

## Security boundaries

- Secrets travel over private process pipes, not arguments, settings or temporary files
- Authenticator seeds live in one Secret Service item, encrypted at rest by the provider
- The authenticator loads seeds only in its backend, returning codes but never seeds
  to the view. Pasted URIs and backup passphrases clear on submission or close
- Hiding the authenticator stops its watcher and pending operations. A copied code
  stays until it expires and a Vault secret for up to 30 seconds. Both survive the
  popout closing
- Metadata is sensitive too. It is not persisted in plugin settings
- Dux 2.1.2 ignores the sensitive clipboard MIME hint in its history manager
- Other clipboard tools can ignore that hint. Screen capture and a compromised
  session are outside this plugin's protection
- Python/QML strings cannot guarantee memory zeroisation
- Unlocking is explicit and stays unlocked. Locking affects other applications too
- Stale metadata is checked before writes, but Secret Service has no atomic CAS
  for these edits. Avoid editing the same record in two managers at once
- Authenticator helpers use a private runtime lock and whole-item writes to prevent
  lost updates between plugin instances. Other keyring tools do not honour that lock
- Do not edit the `Dux Authenticator` item manually in Secrets. Deleting its
  containing keyring also deletes all OTP accounts
- OTP codes require an accurate system clock. Expired or stale watcher replies are
  not displayed. Code copies are capped at 30 seconds and shortened near rollover
- Backups use the published Aegis format: scrypt and AES-256-GCM through `cryptography`
- Provider prompts are owned by the provider, so their appearance may differ
