# Package Manifest Inventory

Snapshot recorded on December 17, 2026 across `dot_private/` and
`dot_local/bin/package_layers.py`, classified by
`scripts/package_rollout.py classify_manifests` against the machine registry.

## Counts

`dot_private/` holds 125 package files (manifests and control files) in 5 classes:

| Class | Files | Meaning |
| --- | ---: | --- |
| `layer` | 55 | base / usage layer of the catalog, kept even without a user |
| `machine` | 39 | host overlay read by a registered machine |
| `legacy` | 26 | named only by `legacy` catalog keys; in the allowlist |
| `control` | 5 | `Brewfile.tmpl`, `Brewfile_blacklist`, `Brewfile_cu_skip_*`, `PackageExcludes_*.json` |
| `orphan` | 0 | read by nobody; refused by the CI guard |

## Guard CI

`scripts/test_package_manifest_usage.py` (step "Package manifests are all read" of
`validate.yml`) fails on any `orphan` or `legacy` file missing from
`dot_private/package-manifest-allowlist.json`, on a stale or undated allowlist
entry, on a registered host with `package_profile` `legacy`, and on leaks in the
published rollout documents. To keep a manifest nobody reads, add it to the
allowlist with a reason (10-200 characters, no URL, no `@`) and a `decided` date.

## Historical Snapshot (November 21, 2026)

The sections below describe the model as first inventoried (83 files); counts in
them are historical.

## Layers Declared in the Catalog

`dot_private/package-layers.json` is the catalog read by chezmoi templates and
by the Python engine. It defines 14 technical profiles:

`mac-personal`, `mac-pro`, `ubuntu-desktop`, `ubuntu-server`, `debian-server`, `debian`, `rpi`,
`fedora-desktop`, `fedora-server`, `toolbox`, `fedora-atomic`, `arch-desktop`,
`arch-server`, `omarchy`, `windows` (plus `alpine`, `arch-container`, and
`freebsd` added alongside them).

Configured managers are Homebrew, APT, DNF, Pacman, AUR, rpm-ostree, Flatpak,
Snap, and Scoop (plus `apk` and `pkg`). For layered profiles, resolution is:

```text
base manifests for the technical profile
+ manifests for the chosen usage (base, personal, professional, server)
+ hostname manifest(s) for each relevant manager
- machine-specific exclusions
```

Machine manifests are optional. The catalog looks them up by manager and short
hostname: `Brewfile_<host>`, `Aptfile_<host>`, `Dnffile_<host>`,
`Pacfile_<host>`, `Pacfile_aur_<host>`, `Rpmfile_<host>`,
`Flatpakfile_<host>`, `Snapfile_<host>`, and `Scoopfile_<host>.json`.

At snapshot time, 21 manifests matched this machine convention:

- Homebrew (15): `Brewfile_Jerome-Soyers-Mac-Mini-M6`,
  `Brewfile_Jerome-Soyers-Mac-mini-M4`,
  `Brewfile_<host>`,
  `Brewfile_<host>`, `Brewfile_<host>`,
  `Brewfile_JeromeSacMiniM6`, `Brewfile_JeromeSrsMiniM6`, `Brewfile_Mac`,
  `Brewfile_MacBookPro`, `Brewfile_MacMiniIntel`, `Brewfile_<host>`,
  `Brewfile_<host>`, `Brewfile_jsoyer-macOS`, `Brewfile_<host>`,
  `Brewfile_synapse`.
- APT (4): `Aptfile_<host>`, `Aptfile_<host>`, `Aptfile_<host>`,
  `Aptfile_<host>`.
- DNF (2): `Dnffile_<host>`, `Dnffile_synapse`.
- Other managers currently had no machine overlay named with this convention.

The presence of a machine manifest does not prove it is used by the host whose
name appears to match. Old aliases (`Mac`, `MacBookPro`, `MacMiniIntel`),
hostname changes, and currently active hosts must be reconciled with each
machine's data before merging, renaming, or deleting.

## Compatibility and Model Gaps

- An absent `package_profile` still selects `legacy`. Historical lists
  (`Brewfile_personal`, `Brewfile_pro`, old distro lists, and `Scoopfile.json`)
  remain active for unregistered machines or those explicitly kept on `legacy`.
- `legacy_brew_host_prefixes` gives `omv-*` hosts dedicated
  Linuxbrew files (`Brewfile_brew_only`, `Brewfile_rpi`); `legacy_brew_flags.pi_minimal`
  (chezmoi data flag `pi_minimal`) selects the same files for a flagged Pi host instead of plain
  `Brewfile_<hostname>`.
- The `Brewfile.tmpl` template assembles a Homebrew selection for `brew bundle`.
  Installers and wrappers also have out-of-manifest sources: Linux install
  scripts, mise, `install_*` flags, Go/npm/Cargo tools, and Mac App Store apps.
  A manifest editor must not claim to represent those installations until they
  are modeled.
- `Brewfile_blacklist` and `Brewfile_cu_skip_*` are control files, not install
  lists. The tool must identify them as such.
- `Flatpakfile_rpi` is empty; GUI apps on a Pi must be declared in the host's
  Flatpak manifest. Server vs. desktop classification does not follow
  automatically from `machine_profile = rpi`.
- The catalog accepts `rpi/debian` as an alias for `rpi`.
- No BSD profile is defined in the catalog yet; the editor only exposes profiles
  that actually resolve and therefore does not offer BSD yet.

## Implications for the Editor

1. Do not mass-rename or move manifests in v1. `legacy` profiles are a real
   compatibility dependency.
2. The editor works per machine and manager; it can display a merged view, but
   writes a change to a single targeted manifest.
3. For an inherited package, local add/remove uses the wrappers or the
   exclusions file; do not arbitrarily copy shared layers into the machine file.
4. Machine creation must not invent a hostname or assume two historical files
   refer to the same machine. It previews new filenames and warns on collisions.
5. The view must separate installable manifests from control lists and mark
   extra installations coming from scripts or mise as out of manifest scope.

## Existing Tool Capabilities

`package-plan` and `package_layers.py` already resolve selections, show
declarations with their source files, add/remove via wrappers, manage
exclusions, explicitly promote packages, and migrate a machine in preview mode
by default. `package-plan create` records a machine's profile and usage in
`package-machines.json`; `package-plan tui` lets you select a machine, edit its
base/usage/machine layers, and add or remove packages after previewing the diff
and confirming. The tool sits on top of the existing manifests. BSD and
out-of-manifest installation sources remain either to be integrated or explicitly
marked out of scope.
