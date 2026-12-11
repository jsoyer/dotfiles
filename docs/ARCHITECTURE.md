# Architecture

This document describes how the chezmoi dotfiles system works: how files flow from this repository to your home directory, how platform profiles are detected, and how the various subsystems (packages, agents, shells) are orchestrated.

## System Overview

```mermaid
graph TD
    A[Git Repository<br>~/.local/share/chezmoi] --> B[chezmoi engine]
    C[.chezmoi.toml.tmpl<br>Profile data & secrets] --> B
    D[.chezmoiexternal.toml.tmpl<br>External git repos] --> B
    E[.chezmoiignore.tmpl<br>All exclusions] --> B
    B --> F{Template evaluation<br>Go text/template}
    F --> G[Target files<br>~/.*]
    F --> H[Lifecycle scripts<br>.chezmoiscripts/]
    H --> I[01-setup]
    H --> J[02-install]
    H --> K[03-configure]
    H --> L[04-update]
```

Key inputs:
- **`.chezmoi.toml.tmpl`** -- profile detection, user data, encryption config
- **`.chezmoiexternal.toml.tmpl`** -- Oh-My-Zsh, zsh plugins, TPM (weekly refresh), plus opt-in pinned `jsoyer/aictx` archive (`install_aictx = true`)
- **`.chezmoiignore.tmpl`** -- the only ignore file: repo dirs, platform skips, NAS `bin/**`, Claude runtime, `.agents`

## Profile Detection

The `machine_profile` variable is the primary branching mechanism. It is resolved once during `chezmoi init` and stored in `~/.config/chezmoi/chezmoi.toml`.

```mermaid
flowchart TD
    START[chezmoi init] --> OS{.chezmoi.os?}

    OS -->|windows| WIN[windows]
    OS -->|darwin| MAC{hostname?}
    MAC -->|jsoyer-macOS| MACPRO[mac-pro]
    MAC -->|other| MACPERS[mac-personal]

    OS -->|linux| LINUX{Distribution?}
    LINUX -->|raspbian/raspios| RPI[rpi]
    LINUX -->|/proc/device-tree/model| RPIPROMPT[prompt: rpi/debian]
    LINUX -->|CI env set| UBSERV[ubuntu-server]
    LINUX -->|ubuntu| UB{hostname prefix?}
    UB -->|ubuntu-server-*| UBSERV2[ubuntu-server]
    UB -->|ubuntu-desktop-*| UBDESK[ubuntu-desktop]
    UB -->|other| UBPROMPT[prompt: server/desktop]
    LINUX -->|rpm-ostree + not toolbox| ATOMIC[fedora-atomic]
    LINUX -->|.toolboxenv or TOOLBOX_PATH| TBX[toolbox]
    LINUX -->|dnf| FED{hostname prefix?}
    FED -->|fedora-server-*| FEDSERV[fedora-server]
    FED -->|fedora-desktop-*| FEDDESK[fedora-desktop]
    FED -->|other| FEDPROMPT[prompt: desktop/server]
    LINUX -->|arch| ARCH{hostname prefix?}
    ARCH -->|arch-server-*| ARCHSERV[arch-server]
    ARCH -->|arch-desktop-*| ARCHDESK[arch-desktop]
    ARCH -->|other| ARCHPROMPT[prompt: desktop/server]
    LINUX -->|debian| DEB[debian]
    LINUX -->|other| DEBPROMPT[prompt: fallback debian]
```

See the [README profile table](../README.md#-platform-profiles) for the full feature matrix per profile.

## 4-Phase Lifecycle

Scripts in `.chezmoiscripts/` are organized into numbered phases. chezmoi runs them in lexicographic order based on trigger type.

```mermaid
graph LR
    A[01-setup<br>Prerequisites] --> B[02-install<br>Packages & tools]
    B --> C[03-configure<br>Post-install config]
    C --> D[04-update<br>Package updates]
```

**Trigger types:**
- `run_once_` -- runs once per machine (state tracked by chezmoi)
- `run_onchange_` -- re-runs when file content hash changes
- `run_always_` -- runs on every `chezmoi apply`

### Script Reference

| Phase | Script | Trigger | Platform |
|-------|--------|---------|----------|
| 01 | `run_once_setup-macos.sh` | once | macOS |
| 01 | `run_once_setup-linux.sh` | once | Linux |
| 02 | `run_once_01-install-1password.sh` | once | macOS, Linux |
| 02 | `run_once_01-install-1password.ps1` | once | Windows |
| 02 | `run_once_02-install-linuxbrew.sh` | once | Linux (x86_64/arm64, non-OMV) |
| 02 | `run_onchange_05-install-linux-flatpak.sh` | onchange | Linux Desktop |
| 02 | `run_onchange_05-install-toolboxes.sh` | onchange | Fedora Atomic only |
| 02 | `run_once_06-install-opencode-tools.sh` | once | Desktop profiles (`install_ocx`) |
| 02 | `run_once_06-install-claude-plugins.sh` | once | Desktop profiles (`install_ocx`) |
| 02 | `run_onchange_04-install-windows-packages.ps1` | onchange | Windows |
| 02 | `run_onchange_03-brew-bundle.sh` | onchange | macOS, Linux (Homebrew) |
| 02 | `run_onchange_04-install-linux-packages.sh` | onchange | Linux |
| 03 | `run_once_configure-atuin.sh` | once | All (interactive) |
| 03 | `run_once_configure-gpg.sh` | once | macOS (1Password) |
| 03 | `run_once_configure-linux.sh` | once | Linux |
| 03 | `run_onchange_configure-mail.sh` | onchange | All |
| 03 | `run_onchange_generate-ssh-config.sh` | onchange | All |
| 03 | `run_once_before_backup-aictx.sh` | once before | Non-Windows (`install_aictx = true`) |
| 03 | `run_onchange_build-aictx.sh` | onchange | Non-Windows, non-base (`install_aictx = true`) |
| 03 | `run_after_sync-aictx.sh` | after apply | Non-Windows (`install_aictx = true`) |
| 04 | `run_onchange_update-appstore.sh` | onchange | mac-personal |
| 04 | `run_onchange_update-homebrew.sh` | onchange | macOS |
| 04 | `run_onchange_update-linux.sh` | onchange | Linux |
| 04 | `run_onchange_update-windows.ps1` | onchange | Windows |

## Package Layers

Package scope is independent of the technical `machine_profile`:

```text
platform base + optional usage (personal/professional/server) + current host
```

`package_profile=base` is the initial default. Missing saved scope retains legacy
behavior on existing machines. The shared catalog is `dot_private/package-layers.json`;
chezmoi templates and native wrappers resolve the same active lists. Host-local
exclusions make removals persistent without changing shared files. See
[Package layers](PACKAGE_LAYERS.md) for previews, migration, compatibility and rollback.

## Package Management

Every supported package manager has a wrapper script that installs packages **and** updates a tracked manifest. Active manifest changes trigger the corresponding `run_onchange_` scripts. New installations are recorded for their host; promotion into a shared layer is explicit.

```mermaid
graph TD
    USER[User runs<br>brew install foo] --> ALIAS[Alias intercepts<br>brew -> breww]
    ALIAS --> WRAPPER[Wrapper script<br>breww / aptw / dnfw / ...]
    WRAPPER --> PKG[Package manager<br>installs package]
    WRAPPER --> MANIFEST[Updates manifest<br>Brewfile_* / Aptfile_* / ...]
    MANIFEST --> GIT[explicit wrapper commit/push<br>syncs to GitHub]
    GIT --> OTHER[Other machines<br>chezmoi apply]
    OTHER --> ONCHANGE[run_onchange_<br>detects manifest hash change]
    ONCHANGE --> INSTALL[Installs missing<br>packages from manifest]
```

| Wrapper | Package Manager | Manifest | Platforms |
|---------|----------------|----------|-----------|
| `breww` | Homebrew | `Brewfile_macos` (macOS) / `Brewfile_brew_only` (Linux) + profile | macOS, Linux |
| `aptw` | APT | `Aptfile_{debian,rpi,ubuntu_desktop,ubuntu_server}` | Debian, Ubuntu, RPi |
| `dnfw` | DNF/YUM | `Dnffile_{fedora_desktop,fedora_server}` | Fedora |
| `pacmanw` | Pacman | `Pacfile_{arch_desktop,arch_server}` | Arch |
| `yayw` | YAY (AUR) | `Pacfile_aur_desktop` | Arch |
| `ostreew` | rpm-ostree | `Rpmfile_fedora_atomic` | Fedora Atomic |
| `scoopw` | Scoop | `Scoopfile.json` | Windows |

All manifests live in `dot_private/` (mapped to `~/.private/`).

## AI Agent & Skill Ecosystem

```mermaid
graph TD
    subgraph Sources
        VA[VoltAgent / msitarzewski<br>dot_claude/ agents & skills]
        AX[jsoyer/aictx v1.0.0<br>pinned archive external]
    end

    subgraph Scripts
        UCA[update-claude-agents / skills]
        SYNC[run_after_sync-aictx.sh<br>runs aictx apply when install_aictx=true]
    end

    subgraph Targets
        CA[~/.claude/]
        QA[~/.qwen/skills/]
        VA2[~/.vibe/skills/]
        CX[~/.codex/ / ~/.opencode/]
    end

    VA --> UCA --> CA
    AX -->|install_aictx=true| SYNC
    SYNC --> CA
    SYNC --> QA
    SYNC --> VA2
    SYNC --> CX
```

**Plugins** (managed via `run_once_06-install-claude-plugins.sh`):
- `octo@nyldn-plugins` -- Claude Octopus multi-AI orchestrator (39 commands, 32 personas, 50 skills)
- LSP plugins: lua, pyright, swift, typescript, gopls

**Commands / Rules / Hooks**: vendored in `dot_claude/` (pinned upstream commit `59f35666` in `docs/CLAUDE_UPSTREAM.json`), with native `rtk hook claude` PreToolUse hook wired in `dot_claude/private_settings.json`. Shared cross-CLI skills, agents, commands, and rules live in the opt-in [`jsoyer/aictx`](https://github.com/jsoyer/aictx) archive external (`~/.aictx/`).

## Shell Configuration

```mermaid
graph LR
    A[.zshrc / .bashrc] --> B[Oh-My-Zsh init<br>zsh only]
    B --> C[00-env<br>Platform detection<br>Environment vars]
    C --> D[01-path<br>PATH management<br>Lazy loading]
    D --> E[02-completions<br>zsh only]
    E --> F[10-aliases<br>Modern CLI replacements]
    F --> G[20-functions<br>Custom functions]
    G --> H[30-keybindings<br>Vim-style bindings]
    H --> I[99-integrations<br>FZF, Atuin, etc.]
    I --> J[Starship prompt]
```

Numbered files are loaded in order. See [dot_zsh/README.md](../dot_zsh/README.md) and [dot_bash/README.md](../dot_bash/README.md) for details.

## Template System

Templates use [Go text/template](https://pkg.go.dev/text/template) with chezmoi extensions. Common patterns:

- **Platform branching**: `{{ if eq .chezmoi.os "darwin" }}...{{ end }}`
- **Tool detection**: `{{ if lookPath "op" }}...{{ end }}`
- **Environment checks**: `{{ if env "TOOLBOX_PATH" }}...{{ end }}`
- **1Password secrets**: `{{ onepasswordRead "op://vault/item/field" }}`
- **Unattended secret reads** go through `secret-read` (Connect, service account or desktop app per host `op_backend`): machine secrets in vault `Infra`, personal ones in `Private` (desktops only). See [SECRETS.md](SECRETS.md).

See [CLAUDE.md Templating Patterns](../CLAUDE.md#templating-patterns) for code examples.

**Testing templates locally:**

```bash
chezmoi execute-template < dot_config/tool/config.toml.tmpl
chezmoi diff   # preview what would change
chezmoi cat    # show rendered content of a managed file
```

## External Dependencies

Managed via `.chezmoiexternal.toml.tmpl`. Git repos are cloned and refreshed every 168 hours (1 week):

| Path | Repository | Purpose |
|------|-----------|---------|
| `.oh-my-zsh` | ohmyzsh/ohmyzsh | Shell framework |
| `.oh-my-zsh/custom/plugins/zsh-autosuggestions` | zsh-users/zsh-autosuggestions | Shell suggestions |
| `.oh-my-zsh/custom/plugins/zsh-syntax-highlighting` | zsh-users/zsh-syntax-highlighting | Syntax highlighting |
| `.config/tmux/plugins/tpm` | tmux-plugins/tpm | Tmux plugin manager |
| `.wallpapers` | orangci/walls-catppuccin-mocha | Desktop wallpapers |
| `.aictx` | jsoyer/aictx (pinned `v1.0.0` tarball, SHA-256 `836121c6a0938e1a6bff6433b5aa7036c5742da5803c81140cc9cf55e48de27c`, opt-in `install_aictx = true`) | Shared AI skills, agents, commands, rules |

Wallpapers are only fetched on desktop profiles (`package_profile != "base"`). `.aictx` is opt-in (`install_aictx = false` by default) and is only fetched on non-Windows hosts when `install_aictx = true` (pinned by tag URL `v1.0.0` + SHA-256 in `.chezmoiexternal.toml.tmpl`). Everything else is skipped on `fedora-atomic` (`rpm-ostree`) and Windows.

## Security Architecture

- **Secrets**: managed via 1Password CLI (`op`) or age encryption. Never hardcoded.
- **Age encryption**: identity file at `~/.config/chezmoi/key.txt`, recipient public key from 1Password.
- **File permissions**: `private_` prefix in chezmoi sets 0600 on target files.
- **SSH config**: Linux preserves the user's config and adds a managed include; macOS validates the 1Password SSH document before replacing the generated config. Existing content is backed up before replacement.
- **Shell secrets**: generated as a pair from one validated 1Password item read. Read or validation failures preserve the last valid files.
- **MCP tokens**: environment variable references (`${ENV_VAR}`) resolved at runtime.
- **`.chezmoiignore.tmpl`**: excludes `secrets.zsh`, NAS `bin/**` off omv, Claude runtime, and `.agents` / `.skills`.

See the [README Security section](../README.md#-security--secrets) for operational details.
