# Chezmoi Scripts Pipeline

This directory contains the automated setup and maintenance scripts that run during `chezmoi apply` and `chezmoi update`. Scripts are organized into numbered stages that execute in sequence, each handling a specific phase of system configuration.

## Pipeline Stages

### 01-setup (First-time system setup)

Runs once on first apply to establish base system prerequisites per operating system.

| Script | Trigger | OS | Purpose |
|--------|---------|-----|---------|
| `run_once_setup-macos.sh` | Once | macOS | Install Xcode Command Line Tools and Homebrew |
| `run_once_setup-linux.sh` | Once | Linux | Configure locale, enable repos (COPR/APT/DNF/AUR), install Tailscale |

**Key behaviors:**
- **macOS**: Detects Xcode CLI tools, downloads if needed, accepts T&Cs, installs Homebrew
- **Linux**:
  - Generates en_US.UTF-8 locale on Raspberry Pi / Debian / Ubuntu / Arch
  - Enables third-party repos:
    - Ubuntu Desktop: Brave, Chrome, Signal, Zed
    - Fedora: COPR repos (eza, starship, vivid, nushell)
    - Arch: Automatic AUR access via pacman
  - Installs Tailscale on all profiles except toolbox

---

### 02-install (Package and tool installation)

Handles manifests-based package installation and CLI tool setup, runs on manifest changes.

| Script | Trigger | OS/Profiles | Purpose |
|--------|---------|-----|---------|
| `run_onchange_02-untap-blacklisted-taps.sh` | Blacklist hash change | Homebrew hosts | Untap leftover `Brewfile_blacklist` taps so Homebrew 6 does not abort `brew update` on stale cask DSL (sidneys/homebrew). |
| `run_onchange_03-brew-bundle.sh` | Brewfile hash change | macOS, Linuxbrew | `brew bundle` from the profile Brewfile + hostname overlay. Drops formulae Homebrew cannot serve (Tier 3 / no bottle) via `brewfile-filter-bottled`, and classifies errors via `brew-bundle-classify.py` (`upstream-removed` prunes/retries and does not block apply). Already-installed copies are kept. |
| `run_onchange_04-install-linux-packages.sh` | Manifest change | All Linux | Install packages from Aptfile/Dnffile/Pacfile manifests, GitHub CLI, 1Password CLI, uv |
| `run_onchange_04-install-windows-packages.ps1` | Manifest change | Windows | Install packages from Scoop manifests |
| `run_once_01-install-1password.sh` | Once | macOS, Linux | Install 1Password CLI via official repos |
| `run_once_01-install-1password.ps1` | Once | Windows | Install 1Password CLI via Scoop |
| `run_once_02-install-linuxbrew.sh` | Once | Linux (all profiles except OMV hosts and `pi_minimal = true` machines; x86_64/arm64 only, needs sudo) | Install Linuxbrew by default (RPi/servers/debian too; servers/debian get only `Brewfile_minimal` = `mise`, RPi keeps its existing set). 32-bit Pis skip it and get a standalone mise |
| `run_onchange_05-install-linux-flatpak.sh` | Manifest change | Linux Desktop | Install Flatpak and Flatpak apps from `Flatpakfile_*` |
| `run_onchange_05-install-toolboxes.sh` | Script/profile change | Fedora Atomic (host) | Create and configure Fedora toolbox containers |
| `run_once_05-install-pi-apps.sh` | Once | Raspberry Pi (GUI) | Install Pi-Apps manager and GUI applications (Brave, Signal, Obsidian, etc.) |
| `run_once_06-install-claude-plugins.sh` | Once | Desktop profiles | Install Claude Code plugins (octo@nyldn-plugins, LSP plugins) if `install_ocx` enabled |
| `run_once_06-install-opencode-tools.sh` | Once | Desktop profiles | Install OpenCode CLI tools (ocx, oh-my-openagent) if `install_ocx` enabled |
| `run_once_install-claude-plugins-from-list.sh` | Once | Desktop profiles | Install additional Claude Code plugins from list |
| `run_once_after_14-install-herdr.sh` | Once | Unix | Install herdr multiplexer (`--no-service` on Linux) |
| `run_onchange_after_15-install-docker.{sh,ps1}` | Config change | `install_docker = true` | Install Docker / Podman / Colima / Docker Desktop |

### Per-machine data flags

Some behaviour is opt-in per machine through plain booleans under `[data]` in the
local chezmoi config (`~/.config/chezmoi/chezmoi.toml`, rendered from
`.chezmoi.toml.tmpl`). `.chezmoi.toml.tmpl` re-emits `fleet_controller`,
`media_automation` and `pi_minimal` from the existing config on every `chezmoi init`
(default `false` when absent), so a value set by hand in the generated file under
`[data]` survives re-initialisation. Editing only the generated file is safe; there is
no prompt for these flags.

| Flag | Effect when `true` |
|------|--------------------|
| `media_automation` | Deploys `bin/` media_automation scripts (`.chezmoiignore.tmpl`); set it on the two NAS machines only |
| `pi_minimal` | No Linuxbrew (`run_once_02-install-linuxbrew.sh`) and, on the legacy package profile, `Brewfile_brew_only` + `Brewfile_rpi` (`legacy_brew_flags` in `dot_private/package-layers.json`); for a Pi that keeps the minimal set (the `omv-` prefix keeps doing the same by name) |

To set one: add `media_automation = true` (or `pi_minimal = true`) under `[data]` in
`~/.config/chezmoi/chezmoi.toml`, then check with `chezmoi data | grep media_automation`
and run `chezmoi apply`.

Order for `pi_minimal`: (1) set the flag on the Pi, (2) merge the change that reads it,
(3) only then clean up. Without the flag the Linuxbrew script is eligible to run on that Pi
(it is `run_once`, so any change of its rendered content reruns it).

On a flagged host the mise tooling script is unchanged and brew-agnostic: with no brew it
installs the checksum-verified standalone `~/.local/bin/mise` (never compiled); a brew
mise, when present, wins and the standalone copy is removed.

Cleanup of an unwanted Linuxbrew prefix on a flagged host (a Pi has limited disk; the
mise bottle alone is about 300 MB), after the flag is set and the change applied:

```bash
sudo rm -r /home/linuxbrew/.linuxbrew       # the Linuxbrew prefix, nothing else
rm -r ~/.cache/linuxbrew ~/.cache/mise      # cached shell init for brew / mise
# reinstall the standalone mise (run_onchange does not rerun by itself):
chezmoi execute-template < "$(chezmoi source-path)/.chezmoiscripts/03-configure/run_onchange_after_install-mise-tools.sh.tmpl" | bash
```

Retired one-time cleanup/migration scripts (`run_once_07-*` through `run_once_15-*`, `run_once_migrate-aictx-config`) and `dot_private/packages.yaml` have been removed after completing fleet-wide rollout.

**Manifest system:**
All packages are declared in `dot_private/` manifest files:
- **Ubuntu/Debian**: `Aptfile_ubuntu_server`, `Aptfile_ubuntu_desktop`, `Aptfile_debian`, `Aptfile_rpi`, plus `_gui` variants
- **Fedora**: `Dnffile_fedora_server`, `Dnffile_fedora_desktop`, plus `_gui` variant
- **Arch/OmArchy**: `Pacfile_arch_desktop`, `Pacfile_arch_server`, `Pacfile_aur_desktop`, `Pacfile_aur_gui`, `Pacfile_omarchy`
- **Fedora Atomic**: `Rpmfile_fedora_atomic`

The scripts detect manifest changes via SHA256 checksums embedded in templates — when a manifest changes, the script automatically reruns.

**CLI tools installation logic:**
- **1Password CLI**: Installed via official apt/dnf/scoop repos (not from manifests)
- **GitHub CLI (gh)**: Installed via official apt keyring (not in standard repos)
- **uv (Python installer)**: Installed via `curl | sh` (provides `uvx` for Python-based MCP servers)
- **Starship (prompt)**: Installed via official `sh` script when not in package repos
- **eza (ls replacement)**: Installed via `cargo install` when not in package repos (Ubuntu Server, some others)

**GUI detection:**
The `_has_gui()` function detects display servers:
```bash
command -v Xorg &>/dev/null ||
command -v Xwayland &>/dev/null ||
command -v gnome-shell &>/dev/null ||
command -v plasmashell &>/dev/null ||
command -v hyprctl &>/dev/null ||
command -v sway &>/dev/null ||
command -v startx &>/dev/null
```

GUI-specific scripts (Pi-Apps, Flatpak, plugins) should be scoped to desktop
profiles or explicit package layers. Raspberry Pi base intentionally has no
Flatpak desktop apps. Existing apps are not automatically uninstalled; declare
ones to keep in the machine's `Flatpakfile_<hostname>` before removing them.

**install_ocx toggle:**
Defined in `.chezmoi.toml.tmpl` (line 51), this boolean prompt appears on first apply for desktop profiles (mac-personal, fedora-desktop, toolbox, ubuntu-desktop, arch-desktop, omarchy). When enabled, it triggers:
- `run_once_install-claude-plugins.sh` — Install Claude Code plugins
- `run_once_install-opencode-tools.sh` — Install OpenCode extensions

---

### 03-configure (Configuration and dynamic setup)

Runs once or on manifest changes to configure services, generate configs, and sync external resources.

| Script | Trigger | OS | Purpose |
|--------|---------|-----|---------|
| `run_once_configure-gpg.sh` | Once | macOS, Linux | Configure GPG key trust settings |
| `run_once_configure-atuin.sh` | Once | All | Configure Atuin history server and sync |
| `run_once_configure-linux.sh` | Once | Linux Desktop | Install and configure desktop-specific tools (BTRFS snapshots, hypervisor, etc.) |
| `run_onchange_generate-ssh-config.sh` | Manifest change | macOS, Linux | Generate SSH config from template, read keys from 1Password |
| `run_onchange_configure-mail.sh` | Manifest change | macOS, Linux | Configure isync (mbsync), msmtp, neomutt using 1Password integration |
| `run_after_install-fleet-agent.sh.tmpl` | Every apply (silent fast path when done) | Linux with sudo | Install the fleet-updates agent and the masters' forced-command SSH keys (see below) |
| `run_onchange_after_install-fleet-console-keys.sh.tmpl` | Key list or lib change | Linux, masters only (runtime hostname check) | Add the console public keys of `dot_local/share/fleet/console-keys` to `~/.ssh/authorized_keys` (additive, `from=` Tailscale ranges, no forced command); see FLEET.md "Console keys" |
| `run_always_install-sudoers-sysup.sh.tmpl` | Every apply | Linux | Install `/etc/sudoers.d/sysup` (exact `sysup` commands + `systemctl reboot` used by the fleet agent); validated with `visudo -cf`, retried every apply |
| `run_onchange_after_install-mise-tools.sh.tmpl` | Config change (hash of `dot_config/mise/config.toml.tmpl`) | All Linux and macOS | `mise install`. Global languages (node, python, go, rust, ruby, java) only on `mac-pro` and Intel Macs; personal Apple Silicon Macs (Homebrew) and Linux desktops (dnf/pacman/apt) get an empty `[tools]`, as do Debian / RPi, which receive mise itself only (no languages; standalone sha256-verified binary for `uname -m` when mise is absent), and the script runs `mise prune --yes` (non-fatal) to drop leftover toolchains |
| `run_once_before_backup-aictx.sh` | Once before | Non-Windows (`install_aictx = true`) | Back up existing pre-external `~/.aictx` once to `~/.aictx.pre-external.<date>` before extracting the archive external |
| `run_onchange_build-aictx.sh` | Source change | Non-Windows, non-base (`install_aictx = true`) | Build `tools/aictx` release binary and shell completions when `tools/aictx` sources change |
| `run_after_sync-aictx.sh` | Every apply | Non-Windows (`install_aictx = true`) | Sync `~/.claude/settings.json` into `~/.aictx/` cache populated from `jsoyer/aictx` |

**Key functionality:**

**Fleet agent (`run_after_install-fleet-agent.sh.tmpl`):**
- **Gating**: renders only on Linux when `.chezmoitemplates/can-sudo` is true; otherwise the script is empty
- **Installs**: `/usr/local/libexec/fleet-agent` (`root:root 0755`, content embedded from `dot_local/share/fleet/agent/fleet-agent.sh`, SELinux label restored), then `loginctl enable-linger` for the user (detached updates survive the SSH session)
- **Keys**: if `secret-read` (and `python3`) is available, reads `op://Infra/Fleet/public-key-<master>` for each fleet master and writes one `restrict,command="/usr/local/libexec/fleet-agent" ssh-ed25519 ... fleet-master-<master>` line each into `~/.ssh/authorized_keys` (atomic write, symlink target preserved). A master removed from the script loses its line; an unreadable key keeps the existing line
- **Reruns**: `run_after_` (every apply, after the targets, so the secret-read config is already written), self-healing. Fast path first, with no sudo and no secret read: if the installed agent is `root:root 0755` and identical to the embedded copy, and `authorized_keys` already has the forced-command line of every master (and none for a removed master), it exits silently. Otherwise it retries only what is missing
- **Deferral**: if sudo needs a password and there is no terminal, `secret-read`/`python3` is missing or a key cannot be read (each `secret-read` call is bounded by `timeout 20`), it prints one short line on stderr and exits 0 (never fails or blocks `chezmoi apply`/`update`/autoupdate). The next apply retries; no state to reset
- **Not covered**: OMV and PiKVM use `fleet bootstrap`. See [FLEET.md](FLEET.md)

**AICTX Cache + Symlink Sync:**
- **Source**: `~/.aictx/` pulled opt-in (`install_aictx = true`, non-Windows) as a pinned release tarball from [`jsoyer/aictx`](https://github.com/jsoyer/aictx) via `.chezmoiexternal.toml.tmpl`
- **Consumers**: .claude, .qwen, .vibe, .codex, .opencode, .gemini (linked via `aictx apply`)
- **Mechanism**: Before the first archive extraction, `run_once_before_backup-aictx.sh` copies any existing `~/.aictx` to `~/.aictx.pre-external.<date>`; `run_after_sync-aictx.sh` syncs `settings.json` and reports cache readiness
- **Opt-out default**: `install_aictx` defaults to `false` everywhere, so hosts that have not opted in keep any existing `~/.aictx` untouched (ignored via `.chezmoiignore.tmpl`)

**SSH Config Generation:**
- Triggered on script/template change by `run_onchange_generate-ssh-config.sh` during `chezmoi apply`, and also checked on every `sysup` and `chezmoi-autoupdate` (phase B2.5) run via `dotfiles-generated-config ssh --if-changed` so 1Password `Infra/SSH Hosts` / `Private/.ssh/config` edits propagate without requiring a chezmoi template change
- Linux preserves `~/.ssh/config` and adds the validated managed fragment under `config.d/`
- macOS validates and installs the SSH document from 1Password; skips when 1Password is unavailable
- Shell secrets are read once from 1Password and published as a validated pair; failed reads preserve prior files
- Existing generated files are backed up privately before replacement; see [recovery guide](GENERATED_CONFIG.md)

**Mail Configuration:**
- Integrates with 1Password CLI for password retrieval
- Configures mbsync, msmtp, neomutt for IMAP/SMTP

---

### 04-update (Periodic update tasks)

Runs on manifest changes or when triggered by chezmoi update flow.

| Script | Trigger | OS | Purpose |
|--------|---------|-----|---------|
| `run_onchange_update-homebrew.sh` | Script/filter/wrapper hash change | macOS | Upgrade via `breww`: bottles, then source builds for all remaining outdated formulae; casks (`--greedy` on mac-personal). Remaining outdated packages and failed steps exit non-zero: the guard turns that into one warning and a retry at the next apply (never a blocked apply). |
| `run_onchange_update-linux.sh` | Package manifest change | Linux (non-atomic) | Run `apt update && apt upgrade` or `dnf upgrade` or `pacman -Syu` |
| `run_onchange_update-appstore.sh` | Once | macOS | Enable automatic app updates via Mac App Store CLI |
| `run_onchange_update-windows.ps1` | Scoop manifest change | Windows | Run `scoop update` and upgrade installed packages |

---

### 05-maintenance (Always-running maintenance)

Runs every apply to maintain system health.

| Script | Trigger | OS | Purpose |
|--------|---------|-----|---------|
| `run_always_maintenance-container.sh` | Always | Fedora Atomic + Toolbox | Enable auto-updates, manage container resources, cleanup old images |

---

### 99-retry (Retry failed scripts, runs last)

| Script | Trigger | OS | Purpose |
|--------|---------|-----|---------|
| `run_after_retry-failed-scripts.sh` | Every apply (after the files) | macOS, Linux, FreeBSD | Rerun each `run_once_`/`run_onchange_` script that failed on an earlier apply (see [Never block an apply](#never-block-an-apply)) |
| `run_after_retry-failed-scripts.ps1` | Every apply (after the files) | Windows | Same, for the PowerShell scripts |

---

## Profile Detection

The system detects machine profile from multiple signals in `.chezmoi.toml.tmpl`:

| Profile | Detection | Example Hostname |
|---------|-----------|-----------------|
| `mac-personal` | macOS, not "jsoyer-macOS" | Standard Mac |
| `mac-pro` | macOS + "jsoyer-macOS" | Work MacBook Air (Apple Silicon) |
| `ubuntu-server` | Ubuntu without "desktop" in hostname | ubuntu-server-01 |
| `ubuntu-desktop` | Ubuntu + "desktop" in hostname | ubuntu-desktop-01 |
| `fedora-desktop` | Fedora DNF (not atomic) + "desktop" in hostname | fedora-desktop-01 |
| `fedora-server` | Fedora DNF + "server" in hostname | fedora-server-01 |
| `fedora-atomic` | rpm-ostree (immutable distros) | Fedora Silverblue/Kinoite |
| `toolbox` | Running in Fedora Toolbox container (/.toolboxenv exists) | Inside container |
| `arch-desktop` | Arch Linux + "desktop" in hostname | arch-desktop-01 |
| `arch-server` | Arch Linux + "server" in hostname | arch-server-01 |
| `omarchy` | OmArchy Linux distribution (osRelease.id = "omarchy") | OmArchy |
| `rpi` | Raspberry Pi (raspbian/raspios osRelease) | Detected by `/proc/device-tree/model` |
| `debian` | Generic Debian | debian-01 |
| `windows` | Windows OS | Standard Windows |

**Interactive prompts** ask for confirmation when hostname doesn't match patterns.

---

## Chezmoi Template Syntax

All `.sh.tmpl` and `.ps1.tmpl` scripts use Go text/template with chezmoi data:

```bash
{{- if eq .chezmoi.os "darwin" }}
# macOS-specific code
{{- else if eq .chezmoi.os "linux" }}
# Linux-specific code
{{- end }}

{{- if lookPath "command" }}
# 'command' is in PATH
{{- end }}

{{- if stat "/path/to/file" }}
# /path/to/file exists
{{- end }}

{{- if env "ENV_VAR" }}
# ENV_VAR is set
{{- end }}

# Include file contents with SHA256 for manifest-driven reruns
{{- include "dot_private/Aptfile_ubuntu_desktop" | sha256sum }}
```

Available template data:
- `.chezmoi.os` — "darwin", "linux", "windows"
- `.chezmoi.hostname` — system hostname
- `.chezmoi.homeDir` — home directory path
- `.chezmoi.arch` — "amd64", "arm64", etc.
- `.chezmoi.osRelease.id` — "ubuntu", "fedora", "arch", "raspbian", "omarchy", etc.
- `index . "machine_profile"` — detected profile (from data.machine_profile)
- `lookPath "cmd"` — true if cmd exists in PATH
- `stat "/path"` — true if path exists
- `env "VAR"` — environment variable value
- `has $profile $list` — true if profile in list
- `or`, `and`, `eq` — boolean operators
- `promptBoolOnce`, `promptStringOnce` — interactive prompts (cached in chezmoi state)

---

## Execution Order

Chezmoi executes scripts in alphabetical order within each stage directory. The pipeline flow:

```
01-setup/*.sh       → System prerequisites
   ↓
02-install/*.sh     → Package and tool installation
   ↓
03-configure/*.sh   → Configuration and secrets setup
   ↓
04-update/*.sh      → Manifest-based updates
   ↓
05-maintenance/*.sh → Maintenance tasks
   ↓
99-retry/*          → Retry the scripts that failed on an earlier apply
```

Each stage completes before the next begins. Trigger conditions (`run_once_*` vs `run_onchange_*`) are checked per-script.

---

## Manifest Files

Located in `dot_private/` (not committed to reduce noise):

- `Aptfile_ubuntu_server` — Core CLI tools
- `Aptfile_ubuntu_desktop` — Ubuntu Desktop + GUI apps
- `Aptfile_ubuntu_gui` — Additional GUI apps
- `Aptfile_debian` — Debian minimal
- `Aptfile_rpi` — Raspberry Pi specific
- `Aptfile_rpi_gui` — Pi GUI apps
- `Dnffile_fedora_server` — Fedora Server CLI
- `Dnffile_fedora_desktop` — Fedora Desktop + GUI
- `Dnffile_fedora_gui` — Additional Fedora GUI apps
- `Pacfile_arch_desktop` — Arch Desktop CLI
- `Pacfile_arch_server` — Arch Server minimal
- `Pacfile_aur_desktop` — AUR packages (arch-desktop)
- `Pacfile_aur_gui` — AUR GUI packages
- `Pacfile_arch_gui` — Arch official GUI packages
- `Pacfile_omarchy` — OmArchy specific packages
- `Rpmfile_fedora_atomic` — Fedora Atomic/Silverblue
- `Brewfile_*` — Homebrew packages (macOS)
- `Scoopfile.json` — Scoop packages (Windows)

Each package list is simple, one per line, with comment lines starting with `#`.

---

## Never block an apply

**Rule:** no script may fail or block `chezmoi apply`, `chezmoi update` or
chezmoi-autoupdate. A non-zero exit aborts the whole apply and the later
scripts never run. A failure prints one short warning line on stderr, exits 0,
and is retried at a later apply.

**Mechanism:** every script sources the script guard as the line right after
its shebang (checked by `scripts/test_chezmoi_scripts_nonblocking.py`):

```bash
#!/usr/bin/env bash
[ -r "{{ .chezmoi.sourceDir }}/.chezmoitemplates/script-guard.sh" ] && . "{{ .chezmoi.sourceDir }}/.chezmoitemplates/script-guard.sh" && guard_start 'run_onchange_name.sh'
```

(`[ -r ... ] &&`: an unreadable guard leaves the script unguarded instead of
aborting it, since `.` of a missing file kills sh/dash.)

```powershell
. '{{ .chezmoi.sourceDir }}/.chezmoitemplates/script-guard.ps1'; trap { Exit-DotfilesScript 1 "$_" }; Start-DotfilesGuard 'run_onchange_name.ps1' $PSCommandPath
```

- The guard (`.chezmoitemplates/script-guard.sh`, POSIX sh; `script-guard.ps1`)
  is sourced at run time, not rendered, so changing it reruns no script.
- An EXIT trap turns any non-zero exit (`exit N`, `set -e`, `set -u`, a PowerShell
  terminating error) into `Warning: <name> failed (exit N), retried on the next
  apply` and exit 0. `exit 1` in a script therefore means "failed, retry later".
  INT/TERM keep their status (130/143): Ctrl-C still stops the apply (the
  script is recorded for retry as well). In PowerShell a bare `exit N` (N > 0)
  bypasses the trap: use `Exit-DotfilesScript N 'reason'` or `throw`.
- Retry: chezmoi records a `run_once_`/`run_onchange_` script that exits 0 as
  done, so on failure the guard copies the rendered script to
  `${XDG_STATE_HOME:-~/.local/state}/dotfiles/pending-scripts/` (Windows:
  `%LOCALAPPDATA%\dotfiles\pending-scripts`). `99-retry/run_after_retry-failed-scripts`
  reruns each copy at the end of every later apply until it succeeds (a copy
  made during the same apply waits for the next one; the copy of a script
  removed from the source is dropped). Only the exact content that failed is
  retried: the runner renders the current template and drops the copy when it
  differs (chezmoi runs a changed script itself) or is empty on this host.
  - Bounds: each retry reads no stdin (`/dev/null`) and has no controlling
    terminal (`setsid`; elsewhere its own process group, killed at once if it
    stops on a terminal read); it lasts at most `DOTFILES_RETRY_TIMEOUT`
    seconds (default 900), after which its whole process group (or, on
    Windows, process tree) is killed. Its output goes through files, copied out
    when it ends: chezmoi waits for EOF on a script's output, so a leftover
    descendant (ignoring TERM, or no process group: dash without `setsid` has
    no job control) can never hang the apply. No new retry starts once
    `DOTFILES_RETRY_BUDGET` seconds (default 1800) are used in one apply:
    the rest stay pending.
  - Schedule: first retry on the next apply, then at most once per
    `DOTFILES_RETRY_INTERVAL` seconds (default 6 h); after
    `DOTFILES_RETRY_MAX_AGE` seconds of failures (default 14 days) it is only
    reported, once per apply. A new version run by chezmoi starts a fresh
    schedule (`<name>.retry` holds the first and last attempt times).
  - The pending dir and its parent are `0700`, copies and state files `0600`
    (umask 077). Every-apply scripts (`run_`, `run_always_`, `run_after_`) get no copy:
  chezmoi reruns them anyway.
- Upgrade path: the script minus its guard line is looked up where chezmoi
  itself decides (a copy of `chezmoistate.boltdb`, since the apply holds its
  lock): `run_once_` in `scriptState` (key = content hash), `run_onchange_` in
  `entryState` (key = target path `<dest>/.chezmoiscripts/<dir>/<name without
  run_/onchange_/after_>`, field `contentsSHA256`). When it already ran, the
  guard skips the body, so adding the guard reruns nothing (no surprise
  upgrades or bundles fleet-wide).
- A guarded script must not set its own `trap ... EXIT/INT/TERM` (register
  cleanups with `guard_on_exit 'rm -f "$TMP"'`, run on success and failure)
  nor `exec` another program (`exec >log` redirections are fine).
- Under chezmoi-autoupdate the update scripts skip upgrades: a retried
  `update-*` script exits 0 on that path and its retry is cleared.

Scripts still use `set -euo pipefail` for fail-fast behavior inside the script:
- `-e` — Exit on first error
- `-u` — Error on undefined variables
- `-o pipefail` — Fail if any command in pipeline fails

Non-fatal operations use `|| true` to continue:
```bash
sudo systemctl enable --now tailscaled || true
```

GUI-detection scripts check `_has_gui()` and exit cleanly (code 0) if no display:
```bash
if ! _has_gui; then
    echo "No display server detected, skipping"
    exit 0
fi
```

---

## User Output

All scripts use emoji prefixes for visual feedback (kept as per user preference):
- 🍎 macOS-specific
- 🍺 Homebrew
- 📦 Package installation
- 🔒 Security/Tailscale
- 📔 Configuration
- ✅ Completion messages

---

## Integration with Chezmoi State

Scripts can use chezmoi's state caching for interactive prompts:
```bash
machine_profile = "{{ promptStringOnce . "machine_profile" "Machine profile [ubuntu-server/ubuntu-desktop]" "ubuntu-server" }}"
install_ocx = {{ promptBoolOnce . "install_ocx" "Install OpenCode extensions?" false }}
```

These are stored in `~/.local/share/chezmoi/state.buc` (encrypted if age is available) and reused across applies.

---

## Customization

To add a new script:
1. Create `NX-description/run_once_or_onchange_name.sh.tmpl` in appropriate stage
2. Add platform detection using Go templates
3. Include manifest checksums for manifest-driven reruns
4. Put the guard line right after the shebang (see [Never block an apply](#never-block-an-apply)), then `set -euo pipefail`; use `guard_on_exit` instead of `trap ... EXIT`
5. Add emoji prefixes to echo statements
6. Test on target profile: `chezmoi apply --diff` then `chezmoi apply`

---

## Related Files

- `.chezmoi.toml.tmpl` — Configuration templates and profile detection
- `.chezmoiignore.tmpl` — Files excluded per profile
- `.chezmoiexternal.toml.tmpl` — External Git repos and pinned archives (e.g. `jsoyer/aictx`)
- `dot_private/` — Manifest files (packages, Brewfiles, etc.)
- `jsoyer/aictx` (`.skill-lock.json`) — AI skill dependency tracking (pulled to `~/.aictx/` when `install_aictx = true`)
