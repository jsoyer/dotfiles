# Dotfiles - Jerome Soyer

> Modern, comprehensive dotfiles managed with [chezmoi](https://www.chezmoi.io/) and synchronized via GitHub.

![Theme](https://img.shields.io/badge/Theme-Catppuccin%20Mocha-89b4fa?style=for-the-badge)
![Shell](https://img.shields.io/badge/Shell-Zsh%20%2B%20Bash%20%2B%20Nushell-a6e3a1?style=for-the-badge)
![Manager](https://img.shields.io/badge/Manager-Chezmoi-f38ba8?style=for-the-badge)

---

## 🎨 Theme & Philosophy

All configurations use the **Catppuccin Mocha** color palette for a consistent, eye-friendly visual experience across all tools. The setup emphasizes:

- 🎯 **Vim-first workflow** - Vim keybindings everywhere
- 🚀 **Modern CLI tools** - Replacements for traditional Unix tools
- 📦 **Modular configuration** - Clean, organized, well-documented
- 🔄 **Cross-machine sync** - Seamless setup on new machines

---

## ⚙️ Profile-Based Configuration

This setup uses `chezmoi`'s templating capabilities to apply different configurations based on `MACHINE_PROFILE`, detected at runtime from hostname, OS, and hardware. This allows for a clean separation between machine types.

| `MACHINE_PROFILE`  | Detection                              | OS       | Package Manager     | GUI Support    | Theme          |
| ------------------ | -------------------------------------- | -------- | ------------------- | -------------- | -------------- |
| `mac-pro` (work)   | hostname `jsoyer-macOS` (MacBook Air)  | macOS    | Homebrew            | Native         | Catppuccin     |
| `mac-personal`     | macOS (other hosts)                    | macOS    | Homebrew            | Native         | Catppuccin     |
| `ubuntu-desktop`   | Ubuntu, hostname not `ubuntu-server*`  | Linux    | apt + Linuxbrew     | Hybrid (apt)   | Catppuccin     |
| `ubuntu-server`    | Ubuntu, hostname `ubuntu-server*`      | Linux    | apt + Linuxbrew     | None           | Snazzy         |
| `fedora-desktop`   | Fedora, hostname not `fedora-server*`  | Linux    | dnf + Linuxbrew     | Hybrid (dnf)   | Catppuccin     |
| `fedora-server`    | Fedora, hostname `fedora-server*`      | Linux    | dnf + Linuxbrew     | None           | Snazzy         |
| `fedora-atomic`    | `rpm-ostree` present                   | Linux    | rpm-ostree          | None           | Snazzy         |
| `debian`           | Debian (non-RPi)                       | Linux    | apt + Linuxbrew     | None           | Snazzy         |
| `toolbox`          | `TOOLBOX_PATH` set                     | Linux    | dnf + Linuxbrew     | None           | Snazzy         |
| `rpi`              | `/proc/device-tree/model` contains rpi | Linux    | apt + Linuxbrew     | Pi-Apps        | Snazzy         |
| `arch-desktop`     | `pacman` present, hostname `arch-desktop*` | Linux    | pacman + Linuxbrew  | Hybrid (pacman)| Catppuccin     |
| `arch-server`      | `pacman` present, hostname `arch-server*` | Linux    | pacman + Linuxbrew  | None           | Snazzy         |
| `omarchy`          | `/etc/os-release` `ID=omarchy`         | Linux    | pacman + Linuxbrew  | Hybrid (pacman)| Catppuccin     |
| `windows`          | cygwin/msys/mingw                      | Windows  | Scoop               | Native         | N/A            |

---

## 📁 What's Included

### 🐚 Shells
- **Zsh** - Primary shell with minimal Oh-My-Zsh plugins + cached tool init (`_cache_eval`)
- **Bash** - Universal fallback shell with matching configuration
- **Nushell** - Modern structured data shell
- **Fish** - Friendly interactive shell (backup)

### Terminal Emulators
- **WezTerm** - Primary (GPU-accelerated, Lua config)
- **Ghostty** - Fast, native alternative
- **Alacritty** - Lightweight alternative
- **Kitty** - Feature-rich option

### Multiplexers & Workspace Managers
- **Zellij** - Modern Rust-based multiplexer
- **Tmux** - Classic terminal multiplexer

### Development Tools
- **Neovim** - Primary editor
- **Starship** - Cross-shell prompt
- **Atuin** - Magical shell history with sync
- **Direnv** - Per-directory environment switching

### Modern CLI Replacements
| Traditional | Modern | Description |
|-------------|--------|-------------|
| `ls` | `eza` | File listings with icons & git |
| `cat` | `bat` | Syntax highlighting |
| `cd` | `zoxide` | Smart directory jumping |
| `find` | `fd` | Fast file finding |
| `grep` | `ripgrep` | Faster searching |
| `vim` | `neovim` | Hyperextensible Vim |

### macOS Desktop
- **Aerospace** - Tiling window manager (i3-like, vim keybindings)
- **Sketchybar** - Custom status bar (Catppuccin Mocha, pill-style)

### Email
- **NeoMutt** - Terminal email client
- **mbsync (isync)** - IMAP synchronization
- **msmtp** - SMTP relay
- **notmuch** - Email indexing and search

### AI Tools
- **Claude Code** - Vendored Claude Workflow System (`dot_claude/`: commands, rules, hooks, workflows) + opt-in shared resource library ([`jsoyer/aictx`](https://github.com/jsoyer/aictx) pulled to `~/.aictx/` when `install_aictx = true`, managed via `aictx` in `tools/aictx/`)
- **CLI AI Tools** - Copilot CLI, Codex CLI, Grok CLI, Cursor Agent, pi, omp, Antigravity CLI (installed via `install-ai`)
- **OpenCode** - Alternative AI coding CLI (ocx extensions, shared MCP config, optional installation)
- **RTK** - Token optimization proxy for CLI agents
- **codecompanion.nvim** - Multi-provider AI in Neovim (Claude, OpenAI, Gemini, Mistral, Ollama + CLI agents)

### Other Tools
- **FZF** - Fuzzy finder
- **Vivid** - LS_COLORS generator
- **TheFuck** - Command corrector
- **LazyGit** - Terminal Git UI
- **gh** - GitHub CLI
- **Git, Jujutsu, Brew, Chezmoi** - Version control and system management with extensive custom aliases.

---

## 🚀 Quick Start - New Machine Setup

### One-Command Bootstrap (Recommended)

The bootstrap script detects your platform and installs everything automatically:

**macOS / Linux / Fedora / Raspberry Pi:**
```bash
curl -sL https://raw.githubusercontent.com/jsoyer/dotfiles/main/scripts/bootstrap.sh | bash
```

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/jsoyer/dotfiles/main/scripts/bootstrap.ps1 | iex
```

The bootstrap script will:
1. Detect your platform (macOS, Fedora, Debian/RPi, Windows)
2. Install prerequisites (git, package manager)
3. Install chezmoi
4. Install gh (GitHub CLI) via official repo (Debian/RPi/Fedora/Toolbox)
5. Apply all dotfiles and run platform-specific setup scripts

### Alternative: Manual Chezmoi Install

If you already have git and a package manager:

```bash
sh -c "$(curl -fsLS get.chezmoi.io)" -- init --apply jsoyer
```

### Platform Differences

| Feature | macOS | Fedora Desktop | Fedora Server/Atomic | Ubuntu Desktop | Ubuntu Server / RPi | Windows |
|---------|-------|----------------|----------------------|----------------|---------------------|---------|
| **Theme** | Catppuccin Mocha | Catppuccin Mocha | Snazzy | Catppuccin Mocha | Snazzy | N/A |
| **Package Manager** | Homebrew | dnf + Linuxbrew | dnf / rpm-ostree | apt + Linuxbrew | apt + Linuxbrew | Scoop |
| **Editor** | Neovim | Neovim | Neovim | Neovim | nano | N/A |
| **Tmux Prefix** | `Ctrl+A` | `Ctrl+A` | `Ctrl+A` | `Ctrl+A` | `Ctrl+B` | `Ctrl+A` |

### GUI & Package Installation Strategy

**GUI Apps (Desktop Profiles Only):**
- GUI applications are **only installed when a display server is detected** (`_has_gui()` check)
- **Hybrid native/Flatpak approach:**
  - **Ubuntu/Fedora:** Native packages from apt/dnf repos
  - **Arch/OmArchy:** Native packages from pacman + AUR
  - **Raspberry Pi:** Pi-Apps integration for curated GUI apps
- Separate GUI manifests track GUI-only packages: `Aptfile_ubuntu_gui`, `Dnffile_fedora_gui`, `Pacfile_arch_gui`, `Pacfile_aur_gui`, `Aptfile_rpi_gui`

**CLI AI Tools (All Platforms):**
- **Claude Code, Copilot CLI, Codex CLI** auto-update on `cup` command
- Installed via native package managers on Linux
- `update-ai` alias updates all CLI AI tools (integrated in `sysup` function)

**OpenCode (Optional):**
- Install via `install_ocx` prompt during `chezmoi init` on desktop profiles
- Includes ocx extension manager + npm plugins (oh-my-openagent, openspec, swarm-tools)
- Desktop profiles only: `mac-personal`, `fedora-desktop`, `toolbox`, `ubuntu-desktop`, `arch-desktop`, `omarchy`

**OmArchy Support:**
- New distro profile: Arch-based with optional config overrides
- Prompts for shell, nvim, tmux, git, and window manager config overrides
- All native packages installed via pacman/yay

### Post-Installation Steps

1. **Log out and log back in** to apply shell changes
2. **Install tmux plugins**: Press tmux prefix then `I` inside tmux

---

**Package scope:** new machines default to the base only. Set
`DOTFILES_PACKAGE_PROFILE=base` during initialization to choose it explicitly.
Technical profiles stay independent from package usage; existing installations
keep compatibility until migrated. See [Package layers](docs/PACKAGE_LAYERS.md)
for the MacBook Neo procedure, previews and per-machine migration.

## 📋 Manual Installation (Step-by-Step)

### 1. Install Homebrew (macOS/Linux)

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

### 2. Install Chezmoi

```bash
brew install chezmoi
```

### 3. Initialize with Your Dotfiles

```bash
# Using GitHub username
chezmoi init jsoyer

# Or with full URL
chezmoi init https://github.com/jsoyer/dotfiles.git

# With SSH (if you have keys configured)
chezmoi init git@github.com:jsoyer/dotfiles.git
```

### 4. Preview Changes (Optional)

```bash
# See what will be applied
chezmoi diff

# List all managed files
chezmoi managed
```

### 5. Apply Configurations

```bash
# Apply all dotfiles
chezmoi apply

# Apply with verbose output
chezmoi apply -v
```

---

## 🔧 Installing Required Tools

After applying dotfiles, install the modern CLI tools:

### Core Tools

```bash
brew install \
  eza bat fd ripgrep vivid fzf zoxide atuin direnv \
  neovim starship git-delta
```

### 🐚 Shells

```bash
brew install zsh nushell fish
```

### Terminal Emulators

```bash
brew install --cask wezterm alacritty kitty
```

### Multiplexers

```bash
brew install tmux zellij
```

### Development Tools (Optional)

```bash
brew install \
  docker kubectl helm terraform \
  node npm yarn pnpm \
  python \
  go rust cargo
```

### Fonts

```bash
brew install --cask \
  font-jetbrains-mono-nerd-font \
  font-fira-code-nerd-font \
  font-meslo-lg-nerd-font
```

---

## 📝 Daily Usage

### Master Machine (MacBook Pro)

This is your **source of truth** for configuration changes.

#### Approach 1: Modify in Real-time + Re-add (Recommended for Testing)

```bash
# 1. Edit config file directly
nvim ~/.config/alacritty/alacritty.toml

# 2. Test your changes
# (reload app, run commands, etc.)

# 3. Sync to chezmoi, then commit explicitly unless CHEZMOI_AUTO_GIT=1
chezmoi re-add ~/.config/alacritty/alacritty.toml
```

With `CHEZMOI_AUTO_GIT=1` at config render time, chezmoi can still auto-commit and auto-push. By default, broad chezmoi Git automation is disabled and wrapper scripts commit only their owned manifests.
- ✅ Adds changes to chezmoi
- ✅ Commits to git
- ✅ Pushes to GitHub

#### Approach 2: Edit via Chezmoi (For Simple Changes)

```bash
# 1. Edit in chezmoi
chezmoi edit ~/.config/alacritty/alacritty.toml

# 2. Apply changes
chezmoi apply

# 3. Test
```

### Secondary Machines (Mac Mini, etc.)

```bash
# Pull latest changes and apply
chezmoi update

# Or manually:
cd ~/.local/share/chezmoi
git pull
chezmoi apply
```

---

## 🎯 Common Workflows

### Adding a New Configuration File

```bash
# Add new file to chezmoi
chezmoi add ~/.config/newtool/config.toml

# Commit and push
cd ~/.local/share/chezmoi
git add .
git commit -m "feat(newtool): add initial configuration"
git push
```

### Editing an Existing Configuration

```bash
# Quick edit and test
nvim ~/.config/tool/config
chezmoi re-add ~/.config/tool/config  # Auto-commits & pushes

# Or via chezmoi
chezmoi edit ~/.config/tool/config
chezmoi apply
```

### Updating Homebrew Packages (macOS + Linux)

A custom `breww` script wraps the `brew` command. When you install a package with `breww install <package>`, it automatically:
1. Installs the package via Homebrew.
2. Dumps the machine's current list of packages into the correct profile-specific Brewfile.
3. Commits and pushes the change to GitHub.

**Brewfile profiles:**

| Profile | Brewfile | Content |
|---------|----------|---------|
| `mac-pro` | `Brewfile_macos` + `Brewfile_pro` | Full workstation (casks, go) |
| `mac-personal` | `Brewfile_macos` + `Brewfile_personal` | Personal Mac (casks, mas) |
| `rpi`, `debian`, `*-server` | `Brewfile_minimal` | `mise` only (kept light) |
| Linux desktop | `Brewfile_brew_only` | Brew-only (native packages via apt/dnf/pacman) |

**Usage:**
```bash
# Instead of 'brew install ...', use 'breww install ...'
breww install ripgrep
```

### Toolchains (mise)

[mise](https://mise.jdx.dev) is the declarative manager for language toolchains and per-project versions; it replaces pyenv, rbenv, jenv and nvm. Where the global languages come from depends on the machine:

See [docs/MISE.md](docs/MISE.md) for the full inventory of mise-managed tools,
how to install/update/remove them, project usage, agent-host behavior, and
Paseo's rolling `latest` channel.

| Machine | Global `node`/`python`/`go`/`rust`/`ruby`/`java` from | mise config |
|---------|------|------|
| Work Mac (`mac-pro`) | mise | languages (java: Temurin LTS plus the newest feature release with macOS builds) |
| Intel Macs (darwin/amd64) | mise (no Homebrew bottles) | languages plus the CLI-tools block below |
| Personal Apple Silicon Macs | Homebrew (`Brewfile_personal`: node, python@3.13, go, rust, ruby, openjdk, openjdk@25) | empty `[tools]` |
| Debian, Raspberry Pi, servers (`debian`, `rpi`, `*-server`) | native packages (no languages added; mise itself only, for per-project versions) | empty `[tools]` |
| Windows | Scoop (`mise` in `Scoopfile.json`; no languages) | empty `[tools]` (deployed to `~/.config/mise`) |
| Linux desktops | native packages (`Dnffile_fedora_desktop`, `Pacfile_arch_desktop`, `Aptfile_ubuntu_desktop`) | empty `[tools]` |

On the machines without global languages the install script runs `mise prune --yes` after `mise install` to remove toolchains installed by an earlier global config (versions pinned by a tracked project `mise.toml` / `.tool-versions` are kept). `~/.config/mise/config.toml` comes from `dot_config/mise/config.toml.tmpl`.

- **Install:** `.chezmoiscripts/03-configure/run_onchange_after_install-mise-tools.sh.tmpl` runs `mise install` whenever the config changes. mise itself comes from Homebrew (`brew "mise"`). Only if Homebrew cannot pour it (Intel macOS, no bottle) does the script fall back to a sha256-verified GitHub release binary in `~/.local/bin/mise`; that copy is removed once a brew mise exists. mise is installed on every machine. On Linux (RPi and servers included) it comes from Linuxbrew when brew pours a bottle for it (x86_64/arm64; `Brewfile_minimal` = `mise` only for rpi, debian and the `*-server` profiles); otherwise (32-bit Pis, no sudo/brew) the same verified binary is installed, picking `linux-x64`, `linux-arm64` or `linux-armv7` from `uname -m` (others skipped cleanly); `sysup` keeps it current with `mise self-update`. A brew mise always wins and removes the standalone copy. Windows installs mise via Scoop. On Intel macOS the standalone binary wins even when a brew mise is installed: it is installed, then `brew uninstall mise` runs, and `sysup` keeps it current with `mise self-update`.
- **Intel macOS (Homebrew Tier 3, no bottles):** a block of everyday CLI tools (ripgrep, fd, bat, fzf, jq, yq, gh, zoxide, starship, lazygit, uv, ...) is installed as prebuilt binaries through the `aqua:` backend instead of compiled by brew. ruby, eza, atuin and git-delta have no Intel macOS release binary, so they come prebuilt from conda-forge through mise's `conda:` backend (nothing compiles on Intel Macs). `run_onchange_after_purge-brew-mise-duplicates.sh.tmpl` (Intel only) then `brew uninstall`s the stale Homebrew copy of each such tool, but only if `mise which` resolves its binary and no other installed formula depends on it (plain `brew`, the shared Brewfiles are untouched).
- **Homebrew upgrades:** bulk `breww upgrade` pours available bottles and builds every remaining outdated formula from source. A final check reports packages still outdated, including pins and deferred casks. `bu` refreshes Homebrew metadata; `bup` upgrades installed packages.
- **Git-based fonts:** Homebrew always reports Git downloads with `version :latest` as outdated under `--greedy`. After a successful upgrade, `breww` checks that the installation receipt advanced before reporting the cask as refreshed. Pinned, disabled, deferred or failed updates remain errors; archive downloads and versioned casks keep the normal check.
- **Upgrades:** `sysup` runs `mise upgrade`.
- **Java on macOS:** `/usr/libexec/java_home` and GUI apps/IDEs only see JDKs in `/Library/Java/JavaVirtualMachines`, so `mise-java-macos-link` (run after `mise install` and by `sysup`) links each real mise JDK there as a managed `mise-<version>.jdk/Contents` symlink, removes stale ones after `mise upgrade`/`prune`, and never touches any other `*.jdk`. It calls `sudo` only when something must change; without usable sudo (unattended autoupdate, no TTY) it prints the exact commands instead of failing. Skipped on `mac-pro`. Preview with `mise-java-macos-link --check`.
- **Servers excluded:** rpi, debian, ubuntu-server, fedora-server, arch-server and Windows get neither the config nor the install script (they keep the system toolchain).
- **Scripts:** shims are last in `PATH`, so non-interactive scripts keep the system `python3`. Per-project versions go in a project `mise.toml` (run `mise trust` once).

### Package Manager Wrappers (Linux / Windows)

The same auto-sync pattern from `breww` is extended to Linux and Windows package managers via `aptw`, `dnfw`, and `scoopw`. Shell aliases make these transparent — just use `apt`, `dnf`/`yum`, or `scoop` as usual.

**How it works:**
1. Install or remove a package with the normal command (`apt install foo`).
2. The wrapper adds/removes the package from the correct manifest file (`dot_private/Aptfile_*`, `Dnffile_*`, or `Scoopfile.json`).
3. The manifest change is committed and pushed automatically.

**Manifest files (in `dot_private/`):**

| Profile | Base Manifest | GUI Manifest | Package Manager |
|---------|---------------|--------------|-----------------|
| `rpi` | `Aptfile_rpi` | `Aptfile_rpi_gui` | aptw |
| `ubuntu-server` | `Aptfile_ubuntu_server` | - | aptw |
| `ubuntu-desktop` | `Aptfile_ubuntu_desktop` | `Aptfile_ubuntu_gui` | aptw |
| `debian` | `Aptfile_debian` | - | aptw |
| `fedora-server` | `Dnffile_fedora_server` | - | dnfw |
| `fedora-desktop` | `Dnffile_fedora_desktop` | `Dnffile_fedora_gui` | dnfw |
| `arch-desktop` | `Pacfile_arch_desktop` | `Pacfile_arch_gui` | pacmanw / yayw |
| `arch-server` | `Pacfile_arch_server` | - | pacmanw |
| `omarchy` | `Pacfile_arch_desktop` | `Pacfile_arch_gui` | pacmanw / yayw |
| `windows` | `Scoopfile.json` | - | scoopw |

**Shell aliases (set automatically based on `MACHINE_PROFILE`):**
- `apt` → `aptw` (Linux non-Fedora profiles)
- `dnf` / `yum` → `dnfw` (Fedora desktop/server)
- `pacman` → `pacmanw` (Arch/OmArchy)
- `yay` → `yayw` (Arch desktop/OmArchy, for AUR packages)
- `scoop` → `scoopw` (Windows, via PowerShell alias)
- `rpm-ostree` → `ostreew` (Fedora Atomic)

**Usage:**
```bash
# Install a package — tracked automatically in the manifest
apt install htop

# Remove a package — removed from manifest
apt remove htop

# Fedora
dnf install btop

# Windows
scoop install neovim
```

### Checking What's Changed

```bash
# See differences between chezmoi source and actual files
chezmoi diff

# Check status
chezmoi status

# List all managed files
chezmoi managed
```

### Updating All Packages (All Platforms)

The `cup` command (chezmoi update + packages) updates everything:

```bash
# chezmoi update + Homebrew/DNF/Scoop + Docker/Podman
cup
```

This performs:
1. `chezmoi update` - Pull latest dotfiles
2. Package updates:
   - **macOS**: `brew upgrade` + `brew update` + `mas upgrade` (App Store, personal only)
   - **Linux (Ubuntu/Debian/RPi)**: `apt dist-upgrade` + `apt autoremove`
   - **Linux (Fedora)**: `dnf upgrade` or `rpm-ostree upgrade`
   - **Linux (Arch/OmArchy)**: `pacman -Syu` + `yay -Sua` (AUR)
   - **Windows**: `scoop update` + `scoop update --all`
3. **CLI AI Tools**: `update-ai` updates Claude Code, Copilot CLI, Codex CLI
4. **Docker/Podman** (if running): Update containers and prune images

### Automatic Updates & Fleet Management

**Background Daemon (Auto-Update)**

The dotfiles include an autonomous background daemon that:
- **Runs every 1 hour** (systemd timer on Linux, launchd on macOS, Task Scheduler on Windows)
- **Auto-heals**: Fixes git conflicts, stale caches, SSH permissions, deprecated packages, missing plugins
- **Post-validation**: Tests shell/starship/tmux after apply, auto-rollback if broken
- **Notifications**: Desktop alerts and Telegram (via `agent-alert`, once per error per 24 h) on errors
- **Starship integration**: Red ✗ in prompt if last update failed

**Manual Triggers:**

```bash
chezmoi-autoupdate           # Run once immediately
chezmoi-autoupdate --dry-run # Preview without applying
```

**Monitoring & Control:**

| Command | Purpose |
|---------|---------|
| `cmhealth` | Full system health check |
| `cmstatus` | Last auto-update status |
| `cmlog` | View execution log |
| `cmwho` | Show last pusher |
| `cmchangelog` | Recent updates |
| `cmbench` | Shell startup performance |
| `cmaudit` | Missing command audit |
| `cmrollback` | Interactive rollback |
| `cmreload` | Live reload configs |
| `cminventory` | Fleet status (if heartbeats) |

**Configuration:**

Managed by systemd/launchd/Task Scheduler. To disable:

```bash
# Linux
systemctl --user disable chezmoi-autoupdate.timer

# macOS
launchctl unload ~/Library/LaunchAgents/com.jsoyer.chezmoi-autoupdate.plist

# View logs
journalctl --user -u chezmoi-autoupdate -f  # Linux
```

**Fleet updates (`fleet`):**

Separate from the per-machine auto-update above, `fleet` updates every machine of the
tailnet from one of the two masters: by phases, with a canary, holds, reports and Telegram
notifications. It covers Linux hosts, appliances
(OMV, PiKVM, Proxmox, OPNsense, Home Assistant) and workstations (Windows, macOS, WSL,
with an opt-in pull mode for machines that are often off).

```bash
fleet check HOST[,HOST]      # read-only status (pending packages, health, reboot)
fleet up -l site=garage      # update one site (alias: fup)
fleet up --critical          # also include critical hosts (OPNsense, Proxmox), one confirmation each
fleet report --last          # last run report
```

Full guide (prerequisites, bootstrap, selectors, statuses, key revocation, manual
procedure): [docs/FLEET.md](docs/FLEET.md).

**Package Manager Safety:**

All wrappers (`breww`, `aptw`, `dnfw`, etc.) now:
1. Check blacklist (`Brewfile_blacklist`) before re-adding
2. Perform `git pull --rebase` before pushing changes
3. Auto-resolve conflicts with remote

### Syncing Multiple Machines

```bash
# On master machine (after changes)
cd ~/.local/share/chezmoi
git push

# On other machines
chezmoi update  # Pull + apply automatically
```

---

## 🗂️ Repository Structure

```
~/.local/share/chezmoi/
├── .chezmoiscripts/                    # Lifecycle scripts (numbered phases)
│   ├── 01-setup/                       # System prerequisites (sudo preflight, OS setup)
│   ├── 02-install/                     # Package installation (1Password, brew, dnf, apt, ...)
│   ├── 03-configure/                   # Post-install config (GPG, mail, SSH, secrets, aictx, fleet)
│   └── 04-update/                      # Package updates (Homebrew, App Store, Linux, Windows)
├── dot_claude/                         # Vendored Claude Workflow System (vinicius91carvalho/.claude)
│   ├── agents/                         # Specialized orchestrator/code reviewer agents
│   ├── commands/                       # Slash commands (/plan, /verify, etc.)
│   ├── rules/                          # Compound + language-specific rule sets
│   ├── hooks/                          # Enforcement hooks (RTK, quality gates, safety guards)
│   └── modify_private_settings.json.tmpl # Baseline settings + hook wiring
├── tools/aictx/                        # Rust CLI (aictx) managing per-CLI symlinks & project context (skills live in jsoyer/aictx)
├── docs/                               # Full documentation index (see docs/README.md)
├── dot_config/
│   ├── aerospace/                      # Tiling window manager (macOS)
│   ├── alacritty/                      # Terminal emulator
│   ├── atuin/                          # Shell history sync
│   ├── bat/                            # Syntax-highlighted cat
│   ├── ghostty/                        # Terminal emulator
│   ├── isync/                          # IMAP sync (mbsync)
│   ├── kitty/                          # Terminal emulator
│   ├── lazygit/                        # Terminal Git UI
│   ├── msmtp/                          # SMTP relay
│   ├── neomutt/                        # Email client
│   ├── nushell/                        # Structured data shell
│   ├── nvim/                           # Neovim editor (LazyVim)
│   ├── opencode/                       # OpenCode AI assistant (desktop profiles only)
│   ├── private_fish/                   # Fish shell (restricted)
│   ├── sketchybar/                     # macOS status bar
│   ├── starship/                       # Cross-shell prompt
│   ├── tmux/                           # Terminal multiplexer
│   ├── wezterm/                        # Terminal emulator (primary)
│   ├── zed/                            # Zed editor
│   ├── zellij/                         # Rust multiplexer
│   └── CONFIGURATION_INDEX.md          # Tool index documentation
├── dot_zsh/                            # Modular Zsh configuration
│   ├── 00-env.zsh                      # Environment variables
│   ├── 01-path.zsh                     # PATH management
│   ├── 02-completions.zsh              # Completion system
│   ├── 10-aliases.zsh                  # Command aliases
│   ├── 20-functions.zsh                # Custom functions
│   ├── 30-keybindings.zsh              # Vim-style keybindings
│   ├── 99-integrations.zsh             # FZF, Atuin, plugins
│   └── README.md                       # Zsh documentation
├── dot_bash/                           # Bash fallback configuration
├── dot_private/                        # Package manifests (0600): Brewfiles, Aptfiles, Dnffiles, Pacfiles
│   ├── Brewfile.tmpl                   # Templated Brewfile (macOS + Linuxbrew)
│   ├── Brewfile_*                      # Profile-specific Brewfiles (macOS, RPi, Linuxbrew)
│   ├── Aptfile_*                       # Ubuntu/Debian/RPi apt packages (base + GUI)
│   ├── Dnffile_*                       # Fedora dnf packages (base + GUI)
│   ├── Pacfile_*                       # Arch/OmArchy pacman packages (base + GUI)
│   ├── Pacfile_aur_*                   # Arch AUR packages (via yay, base + GUI)
│   ├── Rpmfile_fedora_atomic           # Fedora Atomic rpm-ostree packages
│   ├── Scoopfile.json                  # Windows Scoop packages
│   └── README.md                       # Package manifest documentation
├── dot_ssh/                            # SSH config directory
├── dot_local/bin/                      # Custom scripts
│   ├── executable_breww                # Homebrew wrapper with auto-sync
│   ├── executable_update-claude-agents # Agent updater
│   └── executable_claude-init          # CLAUDE.md generator for new projects
├── scripts/
│   ├── bootstrap.sh                    # Multiplatform bootstrap (macOS/Linux)
│   └── bootstrap.ps1                   # Windows bootstrap (PowerShell/Scoop)
├── .chezmoi.toml.tmpl                  # Chezmoi configuration template
├── .chezmoiignore.tmpl                 # Platform-specific file exclusions
├── .chezmoiexternal.toml.tmpl          # External git repos (Oh-My-Zsh, TPM)
├── CLAUDE.md                           # Claude Code instructions
└── README.md                           # This file
```

---

## ⚙️ Chezmoi Configuration

Your `chezmoi.toml` is configured for **automatic synchronization**:

```toml
[git]
    autoAdd = false     # Opt in with CHEZMOI_AUTO_GIT=1
    autoCommit = false  # Opt in with CHEZMOI_AUTO_GIT=1
    autoPush = false    # Opt in with CHEZMOI_AUTO_GIT=1

[data]
    name = "Jerome Soyer"
    email = "jeromesoyer@gmail.com"
    github_user = "jsoyer"
```

This means when you use `chezmoi re-add`, it automatically:
1. Adds the file to chezmoi
2. Commits with a generated message
3. Pushes to GitHub

**No manual git commands needed!** ��

---

## 🔐 Security & Secrets

### Secret Management Strategy

| Method | Used For |
|--------|----------|
| **1Password CLI (`op`)** | SSH keys, mail passwords, GPG signing |
| **Environment variables** | API tokens (GitHub, Slack, etc.) |
| **chezmoi templates** | Machine-specific emails, hostnames |
| **`private_` prefix** | Files requiring 0600 permissions |
| **`secrets.zsh`** | Local-only tokens (excluded from git) |

### 1Password Integration

Git signing and mail passwords are fetched from 1Password at apply time. SSH config is generated via a `run_onchange_` script that gracefully skips when 1Password is unavailable:

```go
// Mail password at runtime
passwordeval "op read 'op://Private/Gmail NeoMutt/password'"
```

Files depending on `op` are conditionally ignored when the CLI is unavailable.

### MCP Server Tokens

Claude Code and OpenCode MCP servers reference environment variables -- never hardcoded:

```json
"GITHUB_PERSONAL_ACCESS_TOKEN": "${GITHUB_TOKEN}"
```

`GITHUB_TOKEN` is not exported globally (it would override `gh auth login`); the zsh `opencode` wrapper sets it from `gh auth token`.

Required env vars: `SLACK_BOT_TOKEN`, `SLACK_TEAM_ID`, `BRAVE_API_KEY`, `LINEAR_API_KEY`, `DISCORD_TOKEN`, `OBSIDIAN_API_KEY`, `NOTION_API_KEY`.

### Adding Encrypted Files

```bash
chezmoi add --encrypt ~/.zsh/secrets.zsh
```

---

## 🔄 Syncing Workflow Summary

### Master Machine Workflow

```mermaid
graph LR
    A[Edit Config] --> B[Test]
    B --> C[chezmoi re-add]
    C --> D[Auto-commit]
    D --> E[Auto-push to GitHub]
```

### Secondary Machine Workflow

```mermaid
graph LR
    A[chezmoi update] --> B[Pull from GitHub]
    B --> C[Apply configs]
    C --> D[Reload apps]
```

---

## 🛠️ Useful Chezmoi Commands

### Basic Operations

```bash
chezmoi init <repo>          # Initialize with a repository
chezmoi apply               # Apply all changes
chezmoi apply -v            # Apply with verbose output
chezmoi update              # Pull from git + apply
chezmoi diff                # Show differences
```

### File Management

```bash
chezmoi add <file>          # Add new file
chezmoi re-add <file>       # Re-add modified file
chezmoi edit <file>         # Edit in chezmoi source
chezmoi remove <file>       # Remove from management
chezmoi forget <file>       # Untrack file (keep local copy)
```

### Status & Information

```bash
chezmoi status              # Show status
chezmoi managed             # List managed files
chezmoi cd                  # Go to chezmoi source directory
chezmoi doctor              # Check for potential issues
```

### Advanced

```bash
chezmoi apply --dry-run -v  # Preview what would be applied
chezmoi merge <file>        # Merge conflicts
chezmoi verify              # Verify all managed files
```

---

## 🎨 Catppuccin Mocha Theme

All tools are configured with consistent Catppuccin Mocha colors:

| Color | Hex | Usage |
|-------|-----|-------|
| Rosewater | `#f5e0dc` | - |
| Flamingo | `#f2cdcd` | - |
| Pink | `#f5c2e7` | Magenta |
| Mauve | `#cba6f7` | Purple |
| Red | `#f38ba8` | Errors |
| Maroon | `#eba0ac` | - |
| Peach | `#fab387` | Orange |
| Yellow | `#f9e2af` | Warnings |
| Green | `#a6e3a1` | Success |
| Teal | `#94e2d5` | Cyan |
| Sky | `#89dceb` | - |
| Sapphire | `#74c7ec` | - |
| Blue | `#89b4fa` | Info |
| Lavender | `#b4befe` | - |
| Text | `#cdd6f4` | Foreground |
| Subtext1 | `#bac2de` | - |
| Subtext0 | `#a6adc8` | - |
| Overlay2 | `#9399b2` | - |
| Overlay1 | `#7f849c` | - |
| Overlay0 | `#6c7086` | - |
| Surface2 | `#585b70` | - |
| Surface1 | `#45475a` | - |
| Surface0 | `#313244` | - |
| Base | `#1e1e2e` | Background |
| Mantle | `#181825` | - |
| Crust | `#11111b` | - |

---

## 📚 Documentation

### Quick Reference

See [docs/QUICKREF.md](docs/QUICKREF.md) for a 1-page cheat sheet of all commands and aliases.

### Per-Tool Documentation

Detailed documentation is available in each configuration directory:
- `~/.zsh/README.md` - Comprehensive Zsh setup guide
- `~/.config/starship/README.md` - Starship prompt documentation
- `~/.config/alacritty/README.md` - Alacritty configuration guide
- `~/.config/tmux/README.md` - Tmux configuration and usage
- `~/.config/wezterm/README.md` - WezTerm setup and features
- `~/.config/zellij/README.md` - Zellij layouts and keybindings
- `~/.local/bin/README.md` - Custom scripts and utilities

### External Resources

- [Chezmoi Documentation](https://www.chezmoi.io/)
- [Catppuccin Theme](https://github.com/catppuccin/catppuccin)
- [Oh-My-Zsh](https://ohmyz.sh/)
- [Starship](https://starship.rs/)
- [Neovim](https://neovim.io/)

---

## 🐛 Troubleshooting

### Chezmoi Issues

```bash
# Check for issues
chezmoi doctor

# Verify all files
chezmoi verify

# Force re-apply everything
chezmoi apply --force
```

### Git Conflicts

```bash
# If you have conflicts between machines
cd ~/.local/share/chezmoi
git status
git pull --rebase
chezmoi apply
```

### Missing Tools

```bash
# Check what's installed
which eza bat fd rg vivid fzf zoxide atuin

# Install missing tools
brew install <tool-name>
```

### Configuration Not Applied

```bash
# Check differences
chezmoi diff

# Re-apply specific file
chezmoi apply ~/.config/alacritty/alacritty.toml

# Force apply all
chezmoi apply --force
```

---

## 📚 Documentation

| Document | Description |
|----------|-------------|
| [Architecture](docs/ARCHITECTURE.md) | System design, Mermaid diagrams, profile detection, lifecycle phases |
| [Onboarding](docs/ONBOARDING.md) | Day-2 guide: customization, templates, adding tools and profiles |
| [Runbook](docs/RUNBOOK.md) | Operations, troubleshooting, disaster recovery, maintenance |
| [Zsh Config](dot_zsh/README.md) | Shell architecture, plugins, aliases, integrations |
| [Bash Config](dot_bash/README.md) | Bash architecture, cross-platform parity |
| [Configuration Index](dot_config/CONFIGURATION_INDEX.md) | All 25+ tool configurations |

---

## 🤝 Contributing

This is a personal dotfiles repository, but feel free to:
- Fork and adapt for your own use
- Submit issues if you find problems
- Suggest improvements via pull requests

---

## 📄 License

These dotfiles are based on various open-source projects and personal customizations. Feel free to use and modify as needed.

---

## 🙏 Credits

- **Catppuccin** - Beautiful pastel theme
- **Chezmoi** - Dotfiles management
- **Oh-My-Zsh** - Zsh framework
- **Starship** - Cross-shell prompt
- All the amazing open-source tool creators

---

**Last Updated:** 2026-03-28
**Maintained by:** Jerome Soyer (@jsoyer)

---

## ⚡ Quick Reference

```bash
# Setup new machine (macOS/Linux)
curl -sL https://raw.githubusercontent.com/jsoyer/dotfiles/main/scripts/bootstrap.sh | bash

# Setup new machine (Windows PowerShell)
# irm https://raw.githubusercontent.com/jsoyer/dotfiles/main/scripts/bootstrap.ps1 | iex

# Update configuration (master machine)
nvim ~/.config/tool/config
chezmoi re-add ~/.config/tool/config

# Sync + update packages (all platforms)
cup

# Check status
chezmoi status

# View managed files
chezmoi managed
```

Happy configuring!

---

## 🐚 Bash Configuration

Bash configuration mirrors the Zsh setup for consistency when Zsh isn't available (e.g., minimal servers, containers, or recovery scenarios).

### 📁 Structure

```
~/.bashrc                    # Main entry point
~/.bash/                     # Modular configuration directory
  ├── 00-env.bash           # Environment & theme configurations
  ├── 01-path.bash          # PATH management with lazy loading
  ├── 10-aliases.bash       # Command aliases & shortcuts
  ├── 20-functions.bash     # Custom shell functions
  ├── 99-integrations.bash  # External tool integrations
  └── README.md             # Detailed documentation
```

### ✨ Features

| Feature | Description |
|---------|-------------|
| 🎨 **Themed** | Catppuccin Mocha (macOS) / Snazzy (Linux) |
| 🚀 **Modern Tools** | eza, bat, zoxide, fzf, starship |
| 🔄 **Zsh Parity** | Same aliases, functions, and integrations |
| ⚡ **Fast Startup** | Language toolchains via mise |
| 🌍 **Cross-Platform** | macOS, Linux, Raspberry Pi detection |

### 🔗 Zsh ↔ Bash Equivalence

| Zsh Feature | Bash Equivalent |
|-------------|-----------------|
| Oh-My-Zsh plugins | bash-completion + manual sources |
| `typeset -U path` | `path_prepend`/`path_append` functions |
| `unfunction` | `unset -f` |
| zsh-autosuggestions | N/A (use atuin for history) |
| zsh-syntax-highlighting | N/A |
| Starship prompt | Starship prompt ✅ |

### 📖 Documentation

See `~/.bash/README.md` for detailed documentation including:
- File-by-file breakdown
- All aliases and functions
- Customization guide
- Troubleshooting tips
