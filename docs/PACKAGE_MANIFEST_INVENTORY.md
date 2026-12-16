# Package Manifest Inventory

Snapshot recorded on November 21, 2026 across `dot_private/` and
`dot_local/bin/package_layers.py`.

## Counts

The repository contains 83 files whose name starts with a manifest prefix.
This total includes the generated template `Brewfile.tmpl`, the control file
`Brewfile_blacklist`, and the two upgrade-deferral lists `Brewfile_cu_skip_*`.
That leaves 79 concrete package manifests.

| Manager / family | Concrete files | Notes |
| --- | ---: | --- |
| Homebrew | 25 | macOS, Linuxbrew, compatibility, Go/npm/Cargo tools |
| APT | 12 | Debian, Ubuntu, RPi, and base/usage layers |
| DNF | 9 | Fedora, Toolbox, and base/usage layers |
| Pacman | 7 | Arch/Omarchy and usage layers |
| AUR | 6 | `Pacfile_aur_*` manifests |
| rpm-ostree | 3 | Fedora Atomic |
| Flatpak | 8 | Historical desktop bases, empty RPi, usages |
| Snap | 5 | Ubuntu and usages |
| Scoop | 4 | JSON, including historical manifest `Scoopfile.json` |
| **Total** | **79** | Excluding template and Homebrew control files |

Per-manager files have independent formats. A Linux machine can therefore select
both an `Aptfile_<host>` and a `Brewfile_<host>`; they are never merged into a
single file.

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
