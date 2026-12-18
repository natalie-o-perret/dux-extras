# Dux NixOS dashboard

A local NixOS dashboard for application choices, update previews, generations,
storage cleanup and privacy tools. Start it with `dnix`.

## System integration

The app contains no machine names, user accounts or configuration checkout paths.
The consuming NixOS configuration must install `/etc/dux-nix/config.json` at activation:

```json
{
  "checkout": "/home/example/configuration",
  "homeManagerUser": "example",
  "profiles": { "workstation": "Example workstation" },
  "configurationDirectory": "",
  "packagesDirectory": "",
  "homeSource": "modules/home.nix",
  "editableDirectory": "modules",
  "sourceInput": null
}
```

- `checkout` is an absolute Git checkout path.
- `profiles` maps supported NixOS configuration names to human-readable labels.
  Disk validation, not the hostname, selects the matching profile.
- `homeManagerUser` selects the Home Manager user in Nix evaluations and saved profiles.
- `configurationDirectory` and `packagesDirectory` are relative directories inside
  that checkout. Empty strings select the checkout itself, which is the usual setup.
- `homeSource` is the package-list file relative to the packages checkout.
- `editableDirectory` limits package edits to that relative directory.
- `sourceInput` is only needed when the editable package source is a separate flake
  input. Set it to `null` for a single checkout.

`DUX_NIX_CONFIG` can select another settings file for testing. Missing or invalid
settings disable builds and edits rather than guessing a user, path or machine.

The system integration also supplies:

- `/etc/dux-nix/installed.json`: the selected `profile`, `machine`, `checkout`,
  source `revision`, and `devices` mapping for `/` and `/boot`.
- `/etc/dux-nix/applications.json`: application records containing `name`, `version`,
  store `path` and a `repository` ownership category. `editable` means the editable
  module set and `system` means the rest of the system configuration. These are
  categories, not names of GitHub repositories.
- An optional lazy `config.duxNix.applicationCatalogue` list with the same records,
  so package searches do not need to evaluate every package output path.

Install the privileged apply helper with the consuming system's policy and wrapper
configuration. The app does not grant itself activation or cleanup privileges.

## Application editing

The editor discovers explicit `home.packages` lists, imported package lists and
supported literal `programs.<name>.enable` settings. It uses source positions and
derivation identity rather than guessing from application names.

Imported lists keep their owning file and profile conditions. Disabling one entry
does not disable a whole feature module. A missing, stale or unsafe mapping is
shown as non-editable rather than guessed.

Changes use fresh evaluation, a shared fingerprint, a lock and an atomic save with
recovery. Symlinks, paths outside the allowed source directory, ambiguous lists,
concurrent edits and packages still required elsewhere are rejected. Saving never
builds, activates or removes conversation data.

## Updates and history

Status reads local checkout and generation metadata. Checking upstream fetches
HTTPS refs only. A published update preview builds an isolated snapshot and keeps
uncommitted local changes untouched. A local preview includes current saved edits.

Applying requires confirmation and system authentication. The privileged helper
checks the exact immutable target, both mounted disks and the activation lock
before changing the system. Closing the window does not cancel a started service.

History compares saved application exports, not every dependency in a closure.
Missing provenance is reported rather than invented. Generation dates are creation
times, not an activation audit log. Generation removal protects running, booted and
selected targets, revalidates the reviewed plan, refreshes the boot menu and does
not run garbage collection.

## Cleanup and privacy

Cleanup is opt-in. Read-only previews produce confirmation tokens tied to the
reviewed native command and resources. Stale tokens, changed paths, unsafe links,
open browser databases and conflicting operations are refused.

Browser history cleanup keeps bookmarks and account data. Supported cache cleanup
does not remove container volumes, saved generations or application settings.
Partial failures are reported instead of claiming complete success.

## Checks

Build `.#dux-nix` to run Python lint, unit tests and QML install checks at two scales.
Tests use synthetic users, profiles and source layouts. No personal system
configuration is required to build the package.
