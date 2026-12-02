# Utility Scripts

Custom scripts installed to `~/.local/bin/` for package management, configuration syncing, and AI agent updates.

## Package Manager Wrappers

These scripts intercept package manager commands, auto-update manifests in the chezmoi source, and commit changes. They transform imperative package commands into declarative tracked state.

| Script | Command | Manifest | Platforms |
|--------|---------|----------|-----------|
| `breww` | `brew install/remove foo` | `Brewfile_*` | macOS, Linux (Homebrew) |
| `aptw` | `apt install/remove foo` | `Aptfile_*` | Debian, Ubuntu, Raspberry Pi |
| `dnfw` | `dnf install/remove foo` | `Dnffile_*` | Fedora |
| `pacmanw` | `pacman -S/-R foo` | `Pacfile_*` | Arch Linux |
| `apkw` | `apk add/del foo` | `Apkfile_*` | Alpine Linux |
| `pkgw` | `pkg install/delete foo` | `Pkgfile_*` | FreeBSD |
| `yayw` | `yay -S/-R foo` | `Pacfile_aur_*` | Arch Linux (AUR) |
| `ostreew` | `ostreew install/remove foo` | `Rpmfile_fedora_atomic` | Fedora Atomic |
| `scoopw` | `scoop install/uninstall foo` | `Scoopfile.json` | Windows |

### Wrapper Behavior

Each wrapper:
1. Intercepts package manager command (via shell alias)
2. Runs the actual package manager (e.g., `apt install`)
3. Updates the profile-specific manifest file
4. Commits and pushes wrapper-owned manifest changes explicitly with Git
5. Other machines detect the manifest hash change and install missing packages

Chezmoi's broad `[git] autoAdd/autoCommit/autoPush` defaults are disabled unless `CHEZMOI_AUTO_GIT=1` is set while rendering `.chezmoi.toml.tmpl`. Package wrappers do not rely on those global settings.

### brewfile-filter-bottled

Homebrew 6 treats Intel macOS Sequoia as **Tier 3**: no bottles, and install/upgrade will not compile from source unless you pass `--build-from-source`. `brew bundle` does not pass that flag, so `chezmoi update` used to print `Installing X has failed!` for every unbottled formula.

`run_onchange_03-brew-bundle.sh` pipes the Brewfile through this filter first for installation. Formulae with no pourable bottle (or a required dep with no bottle that still needs installing/upgrading) are dropped from that installation pass. Existing installations are not removed by this filter.

Upgrades use a different policy: `bup` (`breww upgrade`) and `run_onchange_update-homebrew.sh` install available bottles, then explicitly build **every remaining outdated formula** with `--build-from-source`. There is no source-build allowlist and `BREWW_COMPILE_ALLOWLIST` no longer disables updates. Intel builds can take hours and require working Xcode Command Line Tools. If a package cannot build, it remains installed and the updater reports failure; it is never presented as up to date.

After an upgrade, the wrapper checks `brew outdated` again. Pinned formulae and outdated casks deferred for admin permissions also cause a non-zero exit with their names. The non-admin work Mac's cask exclusions are respected, but deferred updates are reported as incomplete. `--dry-run` previews commands without requiring the pending updates to disappear.

`sysup` updates mise before Homebrew on macOS and propagates failures from mise, Homebrew and the App Store. The existing Intel migration installs mise replacements and removes their Homebrew copies only after the replacement resolves and no installed formula depends on the old copy. Libraries still required by Homebrew remain managed and upgraded by Homebrew.

The macOS and Linux chezmoi updaters share `.chezmoitemplates/update-npm-globals`: it creates the global root reported by `npm root -g` (the configured `~/.npm-global` prefix may not exist yet), reads `npm ls --json`, and installs each existing global package at `@latest`. An empty inventory is a successful no-op; discovery, permissions, JSON and installation failures remain errors.

```bash
python3 dot_local/bin/executable_brewfile-filter-bottled < Brewfile
python3 dot_local/bin/executable_brewfile-filter-bottled --mode=upgradeable
python3 dot_local/bin/test_brewfile_filter_bottled.py
```

To force a source build on this machine: `brew install --build-from-source <name>`.

### misew

The filter above stops brew from compiling, so skipped formulae never get updates. `misew` moves them to mise instead, from prebuilt sources only: aqua/github release binaries (checked with `mise lock --platform macos-x64`; a `github:` asset must name macOS and must not be a source tarball or `.dmg`), PyPI, npm or conda-forge. The tools go into the `{{ if $intel }}` block of `dot_config/mise/config.toml.tmpl`, so only Intel Macs get them.

- `misew add <formula> [--backend B]`: resolve a backend (mise registry, then the formula's PyPI/npm source, then its GitHub repo), add it to the template, `chezmoi apply` + `mise install`, check that the formula's binaries now resolve through mise, then `brew uninstall`, drop it from the host Brewfile overlay and commit those two files. If any step fails, the template is restored and the brew copy is kept.
- `misew suggest [--refresh]`: list outdated, on-request leaf formulae that mise can take over. `sysup` runs it on Intel Macs. Results are cached for 7 days in `~/.cache/misew/suggest.json`.

Shared base Brewfiles are left alone: on Intel the filter already drops their unbottled lines.

```bash
misew suggest
misew add railway
misew add ansible --backend pipx:ansible
python3 dot_local/bin/test_misew.py
```

### brew-untap-blacklisted

Untap leftover taps listed in `Brewfile_blacklist`. Homebrew 6 aborts `brew update` when a stale tap still ships disabled cask DSL (`sidneys/homebrew` used `depends_on macos: :sierra`). The blacklist already prevented re-adding; this actually removes the tap.

```bash
python3 dot_local/bin/executable_brew-untap-blacklisted --dry-run
python3 dot_local/bin/executable_brew-untap-blacklisted
python3 dot_local/bin/test_brew_untap_blacklisted.py
```

**Example workflow:**
```bash
brew install ripgrep       # Command
breww intercepts          # Wrapper runs
brew install ripgrep      # Actual install
Brewfile_personal updated # Add ripgrep
git commit + push         # Auto-sync to Git
other machines run:       # chezmoi apply detects change
  brew bundle install     # Install ripgrep on other machines
```

**Uninstall is symmetric** — and has to be. `brew bundle` never uninstalls, and a
dump only ever rewrites the host overlay, so an entry left in the base Brewfile
gets reinstalled on the next `chezmoi apply`:

```bash
breww uninstall firefox    # Actual uninstall
Brewfile_personal updated  # Drop firefox from the profile base
Brewfile_<host> updated    # Overlay re-dumped (installed − base − blacklist)
git commit + push          # Auto-sync to Git
```

Entries that also live in `Brewfile_macos` (shared by mac-pro **and**
mac-personal) are reported but never edited — removing them is a decision about
the other profile too, so do it by hand.

## AI Agent & Skill Tools

### update-claude-agents

**Purpose:** Pull latest Claude Code agents from upstream sources

**Sources:**
- VoltAgent/awesome-claude-code-subagents (132 agents)
- msitarzewski/agency-agents (22 agents)
- Additional custom agents

**Usage:**
```bash
update-claude-agents           # Update all agents from sources
update-claude-agents --dry-run # Preview changes without writing
```

**What it does:**
1. Fetches agent definitions from GitHub (VoltAgent + msitarzewski)
2. Organizes by category (core-development, language-specialists, infrastructure, etc.)
3. Saves to `~/.claude/agents/`
4. Syncs to chezmoi source at `~/.local/share/chezmoi/dot_claude/agents/`
5. Commits changes to chezmoi repo

### update-claude-skills

**Purpose:** Pull latest Claude Code skills from upstream sources

**Sources:**
- Jeffallan/claude-skills (90+ skills)
- Shubhamsaboo/awesome-llm-apps (15+ skills)
- Plus 646 additional skills in the dotfiles repo

**Usage:**
```bash
update-claude-skills           # Update all skills from sources
update-claude-skills --dry-run # Preview changes without writing
```

**What it does:**
1. Fetches skill definitions from GitHub repositories
2. Saves to `~/.claude/skills/`
3. Syncs to chezmoi source
4. Commits changes

### ca

**Purpose:** Safer `chezmoi apply` wrapper that captures output and highlights warnings.

**Usage:**
```bash
ca                  # Apply everything (same flags as chezmoi apply)
ca ~/.zshrc         # Apply a specific path
```

**What it does:**
1. Runs `chezmoi apply -v` with your arguments
2. Saves output to a temp log
3. Prints a reminder if “warning” appears anywhere in the log

### sync-mcp-servers

**Purpose:** Re-render `~/.config/opencode/opencode.json` from the chezmoi template after updating Claude settings.

**Usage:**
```bash
sync-mcp-servers           # Apply the template
sync-mcp-servers --dry-run # Preview changes (chezmoi diff)
```

**What it does:**
1. Runs `chezmoi diff/apply` against `~/.config/opencode/opencode.json`
2. Ensures OpenCode picks up the latest MCP list defined in chezmoi

## Configuration & Development

### cmupgrade

**Purpose:** Manual package/system upgrade entry point. This keeps unattended `chezmoi-autoupdate` lightweight while preserving an explicit command for full upgrades.

**Usage:**
```bash
cmupgrade --dry-run
cmupgrade --yes
```

**What it does:**
1. Runs available platform package upgrades (`brew`, `apt`, `dnf`, `pacman`, `rpm-ostree`, `flatpak`).
2. Updates selected developer tools when present (`uv`, `claude`).
3. Requires confirmation unless `--yes` or `--dry-run` is used.

### tailscale (macOS shim)

**Purpose:** Put the Tailscale CLI on PATH on macOS. The App Store and standalone apps ship it inside the bundle only, so `ts`, `tss`, `tsnet` and the other Tailscale aliases stayed undefined on the Macs.

**Behavior:** Runs `/Applications/Tailscale.app/Contents/MacOS/Tailscale` with the given arguments, like the app's own "Install CLI" setting. Deployed only on macOS when that binary exists; Linux keeps its native `tailscale`.

### chezmoi-test-scripts

**Purpose:** Render `.chezmoiscripts/**/*.tmpl` and syntax-check rendered shell scripts.

**Usage:**
```bash
chezmoi-test-scripts
```

**What it does:**
1. Renders every script template with `chezmoi execute-template`.
2. Runs `bash -n` on rendered shell scripts.
3. Runs PowerShell parsing when `pwsh` is available.
4. Runs `chezmoi diff --no-tty --no-pager` against `CHEZMOI_DESTINATION_PATH` or `$HOME`.

### ai-resource-dedup-report

**Purpose:** Inventory duplicate AI resources between `dot_claude/` and `dot_aictx/` before any cleanup.

**Usage:**
```bash
ai-resource-dedup-report > docs/.artifacts-ai-resource-dedup.md
```

**What it does:**
1. Compares `skills`, `agents`, `commands`, `hooks`, and `rules` by relative path and SHA-256.
2. Reports identical, different, Claude-only, and aictx-only counts.
3. Does not delete or modify resources.

### update-claude-upstream

**Purpose:** Update vendored `dot_claude/` from `vinicius91carvalho/.claude` while preserving local patches.

**Usage:**
```bash
update-claude-upstream --check
update-claude-upstream --patch-report
update-claude-upstream --update --dry-run
update-claude-upstream --update
```

**What it does:**
1. Reads `docs/CLAUDE_UPSTREAM.json` for repo, branch, and pinned commit.
2. Builds a three-way merge: pinned upstream base, latest upstream, local `dot_claude/`.
3. Preserves local-only patches and writes conflict markers when upstream and local edits overlap.
4. Updates the upstream pin only after a clean update.
5. Reports local patch inventory against the pinned upstream snapshot with `--patch-report`, normalizing chezmoi prefixes such as `executable_` and `symlink_`.

### verify-claude-vendor

**Purpose:** Validate that `dot_claude/` is tracked as vendored content and provenance metadata matches.

**Usage:**
```bash
verify-claude-vendor
```

### update-zellij-plugins

**Purpose:** Verify and intentionally upgrade tracked Zellij WASM plugins using a pinned lockfile.

**Usage:**
```bash
update-zellij-plugins
update-zellij-plugins --check
update-zellij-plugins --bump zjstatus
update-zellij-plugins --bump zellij-datetime
```

**What it does:**
1. Reads `dot_config/zellij/plugins/plugins.lock.json`.
2. Downloads release assets to temporary files.
3. Verifies SHA-256 before replacing tracked `.wasm` files.
4. Keeps new GitHub releases opt-in via `--bump`.

### claude-init

**Purpose:** Generate a `CLAUDE.md` file for the current project

**Usage:**
```bash
cd /path/to/project
claude-init
```

**What it does:**
1. Detects project tech stack (TypeScript, Rust, Go, Python, etc.)
2. Identifies frameworks (Next.js, React, Django, etc.)
3. Generates `CLAUDE.md` with:
   - Stack summary
   - Key dev commands (install, test, build, lint)
   - Relevant Claude Code guidelines
4. Prompts to overwrite if file already exists

**Example detection:**
- `package.json` + `pnpm-lock.yaml` → TypeScript/JavaScript (pnpm)
- `Cargo.toml` → Rust (cargo build/test/clippy)
- `go.mod` → Go (go build/test/golangci-lint)
- `pyproject.toml` → Python (uv sync/test/lint)

## Toolbox Helpers

### tbx-app

**Purpose:** Create a `.desktop` wrapper for a GUI app running in a toolbox container

**Usage:**
```bash
tbx-app <container> <app>
tbx-app fedora-43 firefox
tbx-app arch-rolling gimp
```

**What it does:**
1. Looks for `.desktop` file inside the container
2. Extracts Name, Icon, Exec, and Categories
3. Creates wrapper at `~/.local/share/applications/<app>-<container>.desktop`
4. Updates desktop database so app appears in application menu
5. Wrapper executes: `toolbox run --container <container> <app>`

**Result:** GUI apps in containers appear in your desktop app menu and launch seamlessly.

### tbx-export-apps

**Purpose:** Bulk export GUI apps from a toolbox container to your desktop

**Usage:**
```bash
tbx-export-apps fedora-43
tbx-export-apps arch-rolling
```

**What it does:**
1. Finds all `.desktop` files in the container's `/usr/share/applications/`
2. Creates individual app launchers for each
3. Updates desktop database
4. All apps now available in your application menu

## Auto-Update & Health Monitoring

Central auto-update system with notifications, auto-healing, and fleet monitoring.

### Core Auto-Update Script

**`chezmoi-autoupdate`** (Primary daemon)

Runs periodically (every 1 hour on Linux/macOS) via systemd timer or launchd. Performs:

1. **Auto-update**: `git pull --rebase` in chezmoi source, `chezmoi apply`
2. **Auto-heal**: Git conflict resolution, stale cache cleanup, SSH permissions fix, deprecated brew removal, TPM plugin sync
3. **Notifications** (on error only): desktop (osascript/notify-send) and `agent-alert --category chezmoi` (Telegram), at most one message per error signature per 24 h
4. **Post-apply validation**: Test zsh/bash startup, starship version, tmux launch
5. **Auto-rollback**: If validation fails, revert to previous commit
6. **Status tracking**: Save result JSON to `~/.cache/chezmoi-autoupdate/status.json`

**Usage:**
```bash
chezmoi-autoupdate             # Run once manually
chezmoi-autoupdate --dry-run   # Preview without applying
chezmoi-autoupdate --rollback  # Force rollback to previous commit
```

### Configuration Validation

**`chezmoi-validate`** (Pre-apply validation)

Run before applying changes to catch errors early:
```bash
chezmoi-validate               # Full validation suite
chezmoi-validate --strict      # Fail on warnings
```

### Health & Diagnostics

**`cmhealth`** — Complete system health check

Validates:
- Git repository clean (no uncommitted changes)
- Auto-update timer active and running
- Last update < 2 hours ago
- No deprecated brew packages
- No stale caches
- SSH permissions correct (700 dirs, 600 files)
- Required environment variables present (MCP server tokens)
- Nerd Fonts installed
- No config drift (`chezmoi verify`)
- Network connectivity (ping)
- Shell startup time < 1s
- Tmux/zsh/bash can launch

**Usage:**
```bash
cmhealth                       # Full check
cmhealth --machine-profile     # Show detected profile
```

**`cmwho`** — Show last pusher

```bash
cmwho                          # "Author (hash) 5 hours ago: commit message"
```

**`cminventory`** — Fleet status (if heartbeats collected)

```bash
cminventory                    # List all machines with last update time
```

### Performance & Auditing

**`cmbench`** — Shell startup performance

Measures startup time for multiple shells and alerts if > 1 second:

```bash
cmbench                        # Benchmark zsh, bash, fish, nushell
```

**`cmaudit`** — Audit missing command dependencies

Parses all alias files, extracts referenced commands, checks if they're installed:

```bash
cmaudit                        # List missing commands referenced in aliases
```

**`cmaudit-packages`** — Audit unused brew packages

Checks last access time of brew formula binaries and flags packages unused for 30+ days:

```bash
cmaudit-packages               # Default 30-day threshold
cmaudit-packages --days 60     # Custom threshold
```

**`zsh-profiler`** — Per-file zsh startup profiler

Measures and ranks each config file's load time using `EPOCHREALTIME`:

```bash
zsh-profiler                   # Profile all zsh config files
```

**`config-search`** — FZF-powered config search

Search across all `~/.config/` files with bat preview:

```bash
config-search                  # Interactive browse
config-search "theme"          # Pre-filtered
```

### Security & State

**`chezmoi-state-backup`** — Backup chezmoi state (age-encrypted)

Dumps state, age key, and config into an encrypted archive. Auto-prunes old backups (keeps 5):

```bash
chezmoi-state-backup                    # Create backup
chezmoi-state-backup --restore FILE     # Restore from archive
```

**`mcp-health`** — MCP server health check

Validates env vars, HTTP endpoints, and CLI tools for all 20 MCP servers:

```bash
mcp-health                     # Full health check
```

**`secret-age`** — Secret staleness audit

Checks age of SSH keys, age encryption keys, tokens, and warns if older than threshold:

```bash
secret-age                     # Default 90-day threshold
secret-age --days 60           # Custom threshold
```

### Maintenance & Recovery

**`cmrollback`** — Interactive commit rollback

Shows last 5 commits, choose one to revert:

```bash
cmrollback                     # Interactive menu to select commit
```

After rollback, automatically re-applies configuration.

**`cmreload`** — Live reload of modified configs

Sources changed files in active shell, reloads tmux, restarts shell:

```bash
cmreload                       # Source modified files + reload shell
cmreload --tmux-only          # Just reload tmux sessions
```

### Package Management Enhancements

**Wrapper updates** (`breww`, `masw`, `snapw`, `aptw`, `dnfw`, `pacmanw`, `yayw`, `ostreew`)

All wrappers now include:

1. **Blacklist checking** (`breww` only): Skip packages in `Brewfile_blacklist`
2. **Git pull before push**: Sync latest from remote before updating manifest
3. **Conflict resolution**: Auto-rebase if remote has changes

**Blacklist example** (`dot_private/Brewfile_blacklist`):
```
go@1.19
python@3.10
neofetch
temurin@8
```

Prevents these packages from being automatically re-added.

**Per-host cask upgrade skip** (`dot_private/Brewfile_cu_skip_<hostname>`):

Casks that need admin (OBS virtualcam, Claude, Logitech, Elgato, XQuartz) stay installed but are skipped by bulk `bcu` / `bup` / `sysup`. Hostname file and `Brewfile_cu_skip_<MACHINE_PROFILE>` are merged. Override with an explicit name: `breww cu -a obs`.

### Starship Integration

Custom Chezmoi status indicator in prompt:
- Starship modules: `starship-desktop.toml.tmpl` + `starship-ssh.toml.tmpl`
- Shows `✗` in red if last auto-update failed
- No indicator if everything is healthy

## OS release check (`sysup-os-check`)

`sysup` only updates packages inside the installed OS release. At the end of
every run it calls `sysup-os-check`, a **notify-only** check for a newer
release: it prints one line (`OS: Fedora 45 is available (installed: 44).
Upgrade: ...`) and never upgrades, prompts, uses sudo or fails sysup (offline or
missing tool = silent). Network calls time out after 5 s. Skip with
`SYSUP_NO_OS_CHECK=1`.

| Platform | Source | Hint |
|----------|--------|------|
| Fedora (dnf) | `fedoraproject.org/releases.json` (stable only; Rawhide skipped) | `dnf system-upgrade download --releasever=N` + `reboot` |
| Fedora Atomic | same; ref from `rpm-ostree status --json` | `rpm-ostree rebase <ref with N>` |
| Ubuntu | `do-release-upgrade -c` (respects `Prompt=`) | `sudo do-release-upgrade` |
| Debian / Raspberry Pi OS / Proxmox | `deb.debian.org/debian/dists/stable/Release` | Proxmox: official upgrade guide + `pveXtoY`; RPi: fresh install recommended |
| macOS | `softwareupdate --list-full-installers` | Software Update, or `softwareupdate --fetch-full-installer --full-installer-version X` |
| Windows | Windows Update "Upgrades" category (in `run_onchange_update-windows`) | Settings > Windows Update |
| Arch / OmArchy / containers | none (rolling) | silent |

Tests: `scripts/test_sysup_os_check.py` (env seams `SYSUP_OS_CHECK_*`).

## Mandatory AI CLIs

`install-ai` installs the eight mandatory AI CLIs, one official one-liner each,
idempotently: **claude, copilot-cli, codex, grok, cursor-agent, pi (pi.dev),
omp (omp.sh), agy (Antigravity CLI)**. `update-ai` (shell function, runs inside
`sysup`) upgrades the same eight. omp is a separate product from pi — different
binary (`omp`). **macOS** keeps Homebrew `can1357/tap/omp` (`bup`); **Linux and
the rest** use `https://omp.sh/install`. agy follows the same split: **macOS**
keeps the Homebrew cask `antigravity-cli` (`install-ai` never touches it there),
**Linux** uses `https://antigravity.google/cli/install.sh` (`~/.local/bin/agy`,
upgraded with `agy update`); a Linuxbrew cask copy is uninstalled first.

```bash
install-ai              # install whatever is missing
install-ai --status     # presence + version of each
install-ai --only grok  # a single one
install-ai --only cursor --cursor-desktop   # + the Cursor desktop, no question
```

**Cursor desktop** (Linux + apt): after the cursor step, `install-ai` asks
whether to install the headless desktop Cursor agents drive over VNC —
`dbus-x11 ffmpeg tigervnc-standalone-server x11-utils x11-xserver-utils xdotool
xfce4 xfce4-terminal rsync`, with `--no-install-recommends` (keeps lightdm and
Xorg out: ~340 packages instead of 740 on Debian). Asked only on a TTY and only
when something is missing; `--cursor-desktop` / `--no-cursor-desktop` answer it
up front. `install-ai --status` shows what is missing.

Once those packages are there, `cursor-worker.service` (and the drop-in written
by `cursor-setup`) starts the worker with `--computer-use --share-desktop
view_and_control`: agents drive the desktop, and "Show desktop" in Cursor lets
you watch and take control. `--connect-workspace` is always on (files, terminal,
ports of the agent's workspace from Cursor). Packages installed after the fact:
`chezmoi apply` then `cursor-setup --worker-dir <dir>` (or restart the worker).
Check with `cursor-agent worker debug`.

Two rules learned the hard way:

- **These CLIs never go in a Brewfile** (except **omp and agy on macOS**, which
  stay on `can1357/tap/omp` and cask `antigravity-cli`). Each ships its own installer and self-updater; a
  brew/npm copy fights it. pi ended up installed through two channels at once
  (`~/.npmrc` sets `prefix=~/.npm-global`, so the system npm and Linuxbrew's
  npm share one global prefix — what looks like two installs may be one).
  `pi-coding-agent` is blacklisted in `Brewfile_blacklist`.
- **Grok is probed at `~/.grok/bin/agent`, never as `agent` on PATH** — that
  name is owned by cursor-agent and has flip-flopped between the two (it is
  what caused the cursor-worker crash-loop).

## Container Engine

`install-docker` installs the engine each platform expects, idempotently (an
engine already present is kept, never mixed with another source):

| Platform | Engine |
|---|---|
| macOS | **Colima** + docker CLI, buildx, compose (Homebrew; plugins linked into `~/.docker/cli-plugins`, Colima started at login) |
| Debian, Ubuntu, Raspberry Pi | **Docker Engine** from `download.docker.com` (`docker-ce`, compose + buildx plugins); conflicting distro packages removed first |
| Arch, OmArchy | **Docker** from the Arch repos |
| Fedora, RHEL-likes, Fedora Atomic | **Podman** (their default) + `podman-docker` (docker CLI shim) + `podman-compose`; user `podman.socket` for Docker-API tools |
| Windows | **Docker Desktop** via winget (chezmoi script only) |
| Toolbox | skipped |

On Linux with Docker Engine the user is added to the `docker` group so `docker`
runs without sudo — that group is **root-equivalent** on the machine.

```bash
install-docker            # install whatever is missing
install-docker --status   # engine, versions, service, group
install-docker --dry-run  # print without executing
```

Opt-in per machine: `install_docker` in `chezmoi.toml` (asked once by
`chezmoi init`; absent = off). When true, `run_onchange_after_15-install-docker`
runs it on every change of the script.

## Self-hosted Agent Stacks

Seven independent agent tools with different runtime scopes and service managers.
**Moshi / Orca / Cursor / T3 / Paseo / Happy are not enabled automatically**:
`chezmoi apply` only drops the files on disk. Run `agentctl install <tool>` and
then `agentctl configure <tool>` on machines that should host them. **herdr is
the exception**:
- **macOS** — Homebrew formula on the hostname Brewfile overlays (`bup` upgrades it)
- **Linux** — official `https://herdr.dev/install.sh` via `run_once_after_14-install-herdr`
  (never Linuxbrew). The systemd update timer stays Linux-only (`herdr-install`).

| Stack | Runtime scope | Install | Configure | Native service |
|-------|---------------|---------|-----------|----------------|
| **Moshi** (mobile terminal) | `--user` (+ launchd on macOS) | `agentctl install moshi` | `agentctl configure moshi` | `moshi-hook.service`, `moshi-update.{service,timer}` |
| **Orca** (headless runtime) | **system** (root) | `agentctl install orca` | `agentctl configure orca` | `orca-serve.service` + drop-ins, update and health timers |
| **Cursor** (private worker) | `--user` | `agentctl install cursor` | `agentctl configure cursor` | `cursor-worker.service`, `cursor-update.{service,timer}` |
| **herdr** (multiplexer) | `--user` | `agentctl install herdr` | `agentctl configure herdr` | `herdr-update.{service,timer}` (Linux) |
| **T3 Code** (headless server) | `--user` (+ linger), Linux only | `agentctl install t3` | `agentctl configure t3`; `agentctl connect t3` | `t3code.service`, update and health timers |
| **Paseo** (agent server) | **system** (root), Linux only | `agentctl install paseo` (mise) | `agentctl configure paseo` | `paseo.service`, firewall, health timer |
| **Happy Agent** (agent server) | **system** (root), Linux only | `agentctl install happy` | `agentctl configure happy` | `happy-agent.service`, `happy-health.timer` |

`agentctl` is the user-facing lifecycle entry point for all seven. It keeps
software installation separate from configuring a machine as a server:

```bash
agentctl install t3             # install the CLI only
agentctl configure t3           # create/enable the local background service
agentctl connect t3             # link this host to T3 Connect
agentctl pair t3                # direct pairing link; separate from T3 Connect
agentctl status t3
agentctl update t3
agentctl uninstall t3           # remove the CLI/service; keep data by default
agentctl purge t3               # uninstall and erase local T3 data
```

Targets are `t3`, `paseo`, `orca`, `happy`, `cursor`, `moshi` and `herdr`.
For Paseo, `agentctl install paseo` installs the tool already declared in mise;
run `agent-host-setup --paseo` first if that declaration is missing.
`agentctl configure <tool>` requires that tool to be installed first. It never
installs a missing binary implicitly. `install` does not enable the server or
worker service. `pair` exists only for tools that offer client pairing; use
`connect t3` for the T3 Connect account link. Each native command remains
available for advanced options. `agentctl purge` removes local state but never
edits chezmoi or mise manifests. Paseo's CLI remains managed by mise and is not
removed by `paseo-uninstall`; remove it from the mise config explicitly if you
no longer want it installed. `agentsvc status|update|restart|logs|reload` remains
available for service-level operations.

### moshi-setup

Installs `mosh`, `tmux` and `moshi-hook`, then enables the daemon.

- Detects the package manager from `/etc/os-release` (`apt`, `dnf`, `rpm-ostree`,
  `pacman`, `zypper`, `apk`, `xbps`, Homebrew) and **prefers the repo wrappers**
  (`aptw`/`dnfw`/`pacmanw`/`breww`) when present, so the manifests in
  `dot_private/` stay in sync.
- macOS: `brew tap rjyo/moshi` + `brew install moshi-hook`. Linux: the official
  `getmoshi.app/install.sh` with `MOSHI_HOOK_SKIP_FIRST_RUN=1`.
- Enables `loginctl enable-linger` — without it the `--user` manager (and the
  daemon) dies at SSH logout, which is exactly what a mosh box must not do.
- Refuses to install the service inside a toolbox/container: the daemon belongs
  on the host.

```bash
moshi-install                  # alias for agentctl install moshi (binary/packages only)
moshi-setup --dry-run          # show every command without running it
moshi-setup --status
moshi-setup --no-service       # binaries only
moshi pair                     # pair the phone app (after install)
```

### orca-setup / update-orca

Orca runs as a **system** service (`/opt/orca`, boots without a session), which
is why its units are generated by the script instead of deployed by chezmoi —
chezmoi only writes inside `$HOME`.

- Picks the release asset by architecture: `orca-linux.AppImage` (x86_64) vs
  `orca-linux-arm64.AppImage` (aarch64). **Required for RPi** — the previous
  version hardcoded the x86_64 asset.
- AppImage type-2 needs `libfuse.so.2`. Raspberry Pi OS ships fuse3, so
  `orca-setup` installs `libfuse2`/`libfuse2t64` (REDACTED-HOST crash-looped with
  `error loading libfuse.so.2`). **Extraction is now the fallback, not the
  default**: when FUSE is available the AppImage mounts itself read-only and
  writes nothing to `/tmp`. See *The 2026-09-14 outage* below.
- Headless Electron still needs X: `ExecStart` is `xvfb-run --auto-servernum …`
  (REDACTED-HOST SIGSEGV'd with `Missing X server or $DISPLAY` / `Xvfb not found`).
- Derives `User=` from `$SUDO_USER` and the `--pairing-address` from Tailscale
  (fallback: the default route source IP) instead of hardcoding them.
- Keeps the Electron drop-in (`SIGTERM`, `KillMode=mixed`, `LogFilterPatterns`)
  and installs `update-orca` **and `orca-health`** into `/usr/local/bin` +
  `restorecon`: systemd refuses to execute a script labelled `home_t` under
  `/home`.
- Provisions the monitoring: `orca-health.timer` every 10 min, plus
  `OnFailure=orca-alert@%n.service` on both `orca-serve` and `orca-update`.
- Sweeps Orca's own `/tmp` residue with the service stopped, just before
  restarting it: orphaned `appimage_extracted_*` and dead `.mount_orca-*`. Both
  are left over from the old extract-and-run behaviour and nothing else reaps
  them. Skipped entirely while any Orca process is running — the extraction path
  is a hash of the *content*, so a live instance is using the very path that
  would be deleted, and that deletion is the crash-loop bug itself.

**Drop-in layering.** `override.conf` is REGENERATED by `orca-setup` on every
run. The `zz-` files are written separately and drop-ins load in alphabetical
order, so `zz-*` always loads last and always wins. Never fold a `zz-` setting
back into `override.conf` — it would be silently lost on the next `orca-setup`.

| Drop-in | Unit | Purpose |
|---------|------|---------|
| `override.conf` | orca-serve | Electron shutdown + log filtering (regenerated) |
| `zz-tmp-fix.conf` | orca-serve | FUSE mode (or contained extraction) + `PrivateTmp` |
| `zz-crashloop-guard.conf` | orca-serve | slow-loop ceiling, 5 starts / 30 min |
| `zz-alert.conf` | orca-serve, orca-update | `OnFailure=orca-alert@%n.service` |
| `zz-tmp-fix.conf` | orca-update | `PrivateTmp` for the script's `mktemp -d` calls |

```bash
orca-install                   # alias for agentctl install orca (AppImage only)
orca-setup --pairing-address 100.x.y.z --port 6768
orca-version                   # installed vs latest GitHub release
orca-gui                       # stop headless → open GUI → restore headless
orca-setup --status            # AppImage, service, timers, health timer, port
journalctl -u orca-health -p err   # real outages only
```

#### Long-lived server (orcadev): pairing, PATH, schedule, firewall

For a host that stays up as *the* Orca server for desktops and phones:

```bash
orca-setup --pairing-address 100.x.y.z --update-at 04:30 --tailnet-only
orca-pair                      # QR + link for Orca Mobile (iOS / Android)
orca-pair --desktop            # access link for Orca desktop (+ browser URL)
orca-pair --rotate             # retire an unused, possibly leaked, offer
orca-pair --status             # server state + how to revoke a client
```

- **No pairing link in the journal.** `orca-serve` runs with `--no-pairing`:
  without it every start printed a fresh link — a credential — to the journal.
  `orca-pair` wraps `orca-ide pair`, which asks the *running* server for an
  offer: nothing restarts and paired clients stay connected. Revoking is done
  from a paired app (Settings → Remote Orca Servers → Shared Server Access).
- **Agents on PATH.** A system unit never reads shell rc files, so the agent
  CLIs Orca launches were not found. `zz-user-path.conf` puts the mise shims,
  `~/.local/bin` and `~/.grok/bin` on PATH; its name must sort after
  `zz-tmp-fix.conf`, whose empty `Environment=` resets the list.
- **mise dirs pinned.** Orca runs agent logins and managed accounts with private
  `XDG_*_HOME` dirs. mise derives its dirs from them, so its shims found no
  install and rejected `~/.config/mise/config.toml` as untrusted.
  `zz-user-path.conf` sets `MISE_DATA_DIR`, `MISE_CONFIG_DIR`, `MISE_STATE_DIR`
  and `MISE_CACHE_DIR`; export the same four in the shell that runs `orca-ide`.
- **`orca-ide` temp dir.** `orca-serve` runs with `PrivateTmp`, and
  `orca-ide account add --agent opencode|devin` logs in under `$TMPDIR`, then
  asks the server to import that dir: from `/tmp` the server sees nothing
  (`ENOENT .../data/opencode/opencode.db`). Point the CLI at a shared dir:
  `orca-ide() { local t="$HOME/.cache/orca/cli-tmp"; mkdir -p -m 0700 "$t" && TMPDIR="$t" command orca-ide "$@"; }`
- **OpenCode 2.** `orca-ide account add --agent opencode` needs OpenCode 2
  (`@opencode/cli`, binary `opencode2`). With mise, both install side by side:
  list `"npm:@opencode/cli"` (with `--ignore-scripts=false`) after
  `"npm:opencode-ai"`, and `opencode` stays v1.
- **Boot order.** `zz-tailscale.conf` starts the server after `tailscaled`
  (the advertised address is the Tailscale IP).
- **`--update-at HH:MM`.** An update restarts the server and cuts running
  sessions; this pins `orca-update.timer` to a quiet hour (drop-in
  `orca-update.timer.d/zz-schedule.conf`). Without it: daily, random 1 h.
- **`--tailnet-only`.** orcad binds `0.0.0.0` and accepts LAN addresses, so
  anything on the LAN can attempt pairing. This drops the port on every
  interface but `lo` and `tailscale0`, in its own nftables table
  (`orca-firewall.service`, ordered before `orca-serve`).
- **Alerts.** `orca-health` and `agents-update` push through `agent-alert` (see
  *Alerting* below). `orca-setup` writes a Telegram template to
  `/etc/agent-alert.conf` (0600) when it is missing. The legacy
  `/etc/orca-alert.conf` is no longer read: `orca-setup` and `agent-alert` only
  report it (run `sudo agent-alert --configure --system`, then remove it).

### Alerting (agent-alert)

`agent-alert [--category C] [--title T] [--priority low|default|high] [--tags a,b] [--strict] "msg"`
is the single push channel of `orca-health`, `agents-update`, `t3-health`,
`paseo-health` and `chezmoi-autoupdate`; changing backend is a config change.
Categories select the Telegram topic: `fleet`, `agents`, `chezmoi`, `media`.

| File (first readable, safe one wins) | Used by |
|------|------|
| `$AGENT_ALERT_CONF` | tests / overrides |
| `~/.config/agent-alert.conf` | user contexts: `chezmoi-autoupdate`, user units (t3), `agents-update`; generated by `dotfiles-generated-config alert` (1Password) or `agent-alert --configure` |
| `/etc/agent-alert.conf` | root contexts (`orca-health`, `paseo-health`); `sudo agent-alert --configure --system`, never generated by chezmoi |
| `/etc/orca-alert.conf` | legacy, no longer read: only reported as an error when no usable config exists |

| Key | Meaning |
|-----|---------|
| `ALERT_BACKEND` | `telegram` or `none` (a comma list stays accepted so another backend can be added later); default: telegram if token and chat are set, else none. A removed or unknown entry warns |
| `ALERT_TELEGRAM_BOT_TOKEN`, `ALERT_TELEGRAM_CHAT_ID` | Telegram Bot API `sendMessage` (text truncated to 3900 chars) |
| `ALERT_TELEGRAM_THREAD_FLEET`, `_AGENTS`, `_CHEZMOI`, `_MEDIA` | topic (`message_thread_id`) per category |

Secrets are never printed. A config file that holds a token and is group/world
accessible is skipped with a warning (`chmod 600`). A failed send warns and exits
0 so an alert never breaks its caller (`--strict` exits 1; `--test` is strict).
A config that still only holds keys of the removed push backend (an `*_URL` key) or
an unknown backend is never silent: the alert goes to stderr (journal) with
`ERROR: no usable alert backend ..., alert NOT delivered`.
A user caller that finds only the root-only `/etc/agent-alert.conf` (mode 0600)
also logs `ERROR: /etc/agent-alert.conf not readable by <user>, alert NOT delivered`:
user contexts need their own `~/.config/agent-alert.conf`, generated 0600 from
1Password by `dotfiles-generated-config alert` or written by `agent-alert --configure`.
Until a host has both configs (system for `orca-health` / `paseo-health`, user for
`agents-update`, `chezmoi-autoupdate` and the T3 units), its alerts are journal only.
No config at all stays a quiet, explicit journal-only choice.

```bash
agent-alert --configure            # user file, prompts (token via read -s)
sudo agent-alert --configure --system
agent-alert --test                 # reports backend + config file, exits 1 on failure
dotfiles-generated-config alert    # user file from 1Password (op://Private/Telegram)
```

**Rotating the bot token:** revoke/regenerate it with @BotFather, update the
`bot-token` field of the 1Password item `Telegram`, then run
`dotfiles-generated-config alert` on hosts with `op` and
`agent-alert --configure` (or `sudo agent-alert --configure --system` for root
contexts) on the others; verify with `agent-alert --test`.

### T3 Code — install, configure, connect

T3 Code is a thin wrapper over the upstream `t3` CLI: the service itself is
`t3 service install` (systemd **user** unit `t3code.service`). `agentctl install
t3` installs the CLI; `agentctl configure t3` creates the service, writes
`~/.t3/service.env` (0600) when options are given, enables linger
(`sudo loginctl enable-linger`, the only sudo), and installs monitoring/update
timers. `agentctl connect t3` separately runs `t3 up --connect` to register the
host with T3 Connect. `t3-pair` creates a direct pairing offer and is not the
T3 Connect enrollment flow.
Linux only; macOS gets the `t3-code` cask (host overlay `Brewfile_<host>`, next to Orca; `Brewfile_personal`/`_pro` are frozen). There is **no `t3-gui`**: the desktop
app is the cask / an AppImage, not a service. Headless browser support is
upstream's (`sudo t3 browser setup`).

```bash
agentctl install t3            # CLI only
agentctl configure t3          # service + linger + health + update timer
agentctl connect t3            # T3 Connect host enrollment
t3-setup                       # native service configuration (CLI must exist)
t3-setup --lan --port 3773     # T3CODE_LAN=true / T3CODE_PORT in ~/.t3/service.env
t3-setup --host 100.x.y.z --update-at 04:30
t3-setup --status | --dry-run | --uninstall
t3-pair [--tailscale]          # direct `t3 pair` (interactive: links are credentials)
t3-connect --status            # inspect T3 Connect host link
t3-connect --unlink            # unlink this host
t3-version                     # installed / restart-pending
update-t3                      # `t3 update --yes`, restart if needed, smoke via t3-health
t3-uninstall [-y] [--purge]    # t3 service uninstall + t3 uninstall; --purge drops ~/.t3
```

- **Monitoring.** `t3-health.timer` every 10 min (service active, `t3 status`,
  listening port, `NRestarts` delta) plus `OnFailure=t3-alert@%n.service`. Journal
  always; a push through `agent-alert` when configured. User units read
  `~/.config/agent-alert.conf` (the root-only `/etc/agent-alert.conf` is not
  readable by them): run `agent-alert --configure`, then `agent-alert --test`.
- **`--update-at HH:MM`** pins `t3-update.timer` to a quiet hour (default: daily, random 1 h).
- **OpenCode 2.** With mise, `opencode` is v1 and `opencode2` holds the OpenCode
  Go/Zen login: `t3-setup` points T3's existing OpenCode instance at
  `opencode2` (`providerInstances.opencode.config.binaryPath`, set once, server
  stopped while editing; a path set by hand is kept).
- **Agents on PATH.** The upstream `t3code.service` sets no PATH, and a unit never
  reads shell rc files: `t3-setup` adds `t3code.service.d/zz-user-path.conf` (mise
  shims, `~/.local/bin`, `~/.grok/bin`, pinned `MISE_*_DIR`) and restarts the
  service when it changes.
- **Tailnet only, web UI kept.** On the headless host: `t3-setup --host 127.0.0.1`
  plus Tailscale Serve (`https://<host>.<tailnet>.ts.net` -> `127.0.0.1:3773`).
  Nothing listens on the LAN; the web UI stays reachable over the tailnet.
- **From the community-scripts T3Code template.** It runs `t3 serve --host 0.0.0.0`
  as **root** (system unit, npm-global agents, `/opt/t3code`, `/usr/bin/update`).
  To align it with the other agent hosts: stop the root unit, copy
  `/opt/t3code/userdata` to `~/.t3/userdata` (paired devices and threads survive)
  and `/root/.t3/runtime/versions/<v>` to `~/.t3/runtime/versions/`, write the
  `~/.local/bin/t3` launcher, copy the agents' logins, run `t3-setup`, then remove
  the npm globals, the root unit and the template's `update` command (it would
  reinstall the root service).

### agents-update

Unattended update of the agent CLIs on such a host, with a smoke test and a
rollback. Two channels:

The full mise inventory and day-to-day usage is documented in
[`docs/MISE.md`](../../docs/MISE.md). Paseo follows its `latest` request and
is upgraded outside the pinned rollback group.

| Channel | CLIs | Update | Rollback |
|---------|------|--------|----------|
| mise (`npm:` / `pipx:` / `aqua:`) | claude, codex, copilot, opencode, opencode2, pi, omp, cline, vibe, gemini, paseo, rtk (+ node, bun, uv) | Pinned set: `mise upgrade --bump --pin --no-prune`; Paseo: `mise upgrade --bump --no-prune npm:@getpaseo/cli` (unless held; default hold on non-AVX2 CPUs: rtk) | Pinned set: restore the config backup; Paseo failure is reported separately and does not roll back the set |
| vendor updater | grok, agy, cursor-agent, devin | `<cli> update` (devin under `script`: it needs a terminal) | none — reported as broken |

Every CLI must answer `--version` afterwards; a mise CLI that the upgrade broke
rolls back the whole mise set (the versions form one tested set). Old versions
are pruned on Sundays only, so there is always something to roll back to.
Running sessions are unaffected: mise flips the shim, a running process keeps
its binary.

mise runs npm with `--ignore-scripts=true`. `claude` and `opencode` need their
`postinstall` (it places the native binary) and fail with "native binary not
installed" / "postinstall script was not run" without it. Opt in **per
package**, never globally:

```toml
"npm:@anthropic-ai/claude-code" = { version = "2.1.330", npm_args = "--ignore-scripts=false" }

[settings]
npm.package_manager = "npm"   # npm_args verified with npm (not tested with "auto")
``` Alerts go through `agent-alert` (user timer: `~/.config/agent-alert.conf`).

```bash
agents-update --install-timer --at 05:00 --user <name>   # system timer, User=<name>
agents-update --check                                     # smoke test only
agents-update --dry-run                                   # what mise would upgrade
journalctl -u agents-update -e
```

`--install-timer` also wires **obsidian-update** (next section) as
`ExecStopPost` when it sits next to `agents-update`, and puts `~/.npm-global/bin`
and Linuxbrew on the unit PATH when they exist (agents installed with `npm -g`
or brew, as on the Raspberry Pis).

#### Obsidian CLI and skills: obsidian-update

Every agent host gets the Obsidian CLI (`ob`, npm `obsidian-headless`, Node
>= 22) and the skills from `obsidianmd/obsidian-skills`:

```bash
npx skills add obsidianmd/obsidian-skills -g -y   # ~/.agents/skills + each agent's dir
```

`ob` comes from mise (`"npm:obsidian-headless"` in `mise-agents.toml`) on the
agent hosts, from `npm install -g` into `~/.npm-global` on the Pis.
`obsidian-update` runs after `agents-update` and refreshes the skills
(`npx skills update -g -y`); for an npm install it also moves `ob` to the latest
version with `npm install -g obsidian-headless@<latest>` — never `npm update
-g`, which resolves the whole global tree and fails on unrelated peer conflicts
(ERESOLVE). The channel is detected from where `ob` lives (`OB_CHANNEL=mise|npm|none`
overrides it; `OB_MISE_BUMP=1` lets it bump a mise pin on a host without
agents-update).

#### Monitoring: orca-health

`orca-health` probes **the real symptom — does the port actually answer** —
rather than trusting the state systemd reports, which said `active` throughout
the outage below. It runs every 10 minutes from `orca-health.timer`, and
immediately via `orca-alert@` whenever `orca-serve` or `orca-update` fails.

It checks three things: the service is active *and* something is listening on
6768; the restart delta since the previous pass (a slow crash-loop); and `/tmp`
occupancy. Anti-spam: it notifies on state change, then every 6 h while the
problem lasts, plus one back-to-normal message.

Output goes to the journal by default (`<3>`/`<4>` prefixes give journald the
priority, so `-p err` shows only genuine outages). For a push notification run
`sudo agent-alert --configure --system` (`/etc/agent-alert.conf`, mode 600, never
overwritten by `orca-setup`). State lives in `/var/lib/orca-health/state`.

#### The 2026-09-14 outage

`orca-serve` crash-looped for 16 h — 826 restarts — saturating the tmpfs `/tmp`,
and **nothing surfaced it**. Four independent failures had to line up, and each
one is now fixed:

1. **The loop.** `APPIMAGE_EXTRACT_AND_RUN=1` unsquashed the whole 546 MB
   AppImage into `/tmp` (i.e. RAM) on every launch, into a directory named after
   a hash of the *content* — therefore the same path every time. With
   `KillMode=mixed` and `TimeoutStopSec=45`, the outgoing instance's cleanup ran
   while the incoming one had just extracted there: truncated `AppRun` →
   `Exec format error` → crash → restart → re-extract. Self-sustaining.
   → `zz-tmp-fix.conf` (FUSE mode, nothing in `/tmp`) + `PrivateTmp=yes`.
2. **Nothing reported it.** `update-orca` triggered the loop at 00:25, observed
   that nothing listened on 6768, printed a warning — then logged
   `Orca updated successfully` and returned **exit 0**.
   → `update-orca` now exits non-zero and rolls back to `.bak` automatically.
3. **The ceiling never fired.** `StartLimitBurst=8` over
   `StartLimitIntervalSec=120` demands 8 starts per 2-minute window. At one cycle
   every ~69 s the service produced ~1.7, so the counter reset before reaching 8,
   indefinitely. **A rate ceiling only catches *fast* loops**; this one was slow,
   and the unit stayed `active` for 16 h.
   → 5 starts per 30 min, in the unit *and* in `zz-crashloop-guard.conf`.
4. **`/var/tmp` never expired.** `/etc/tmpfiles.d/tmp.conf` held a single line,
   `D /tmp 1777 root root -`. A file in `/etc/tmpfiles.d/` masks the same-named
   file in `/usr/lib/tmpfiles.d/` **in full**, not line by line — so that one
   line deleted two rules: `/tmp` expiry *and* `q /var/tmp 1777 root root 30d`.
   Result: 22 GB in `/var/tmp`, including directories from September 2024.
   `systemd-tmpfiles-clean.timer` had been running daily all along; it simply had
   no age rule left to apply.
   → `.chezmoiscripts/03-configure/run_always_repair-tmpfiles-tmp.sh.tmpl`.

Two bugs found in the same sweep, both now fixed: `mktemp` creates in mode 600
and a non-executable AppImage cannot self-extract, so `update-orca` read *every*
downloaded version as `unknown` until `chmod 755` was moved ahead of the version
probe; and `ss -ltn | grep -qE ":${PORT}\b"` gives false positives — with
`PORT=1`, `:1\b` matches `[::1]:631` because `]` counts as a word boundary. Both
`update-orca` and `orca-setup` now use the real filter, `ss -ltn "sport = :N"`.

#### Cleaning up a host that is already dirty

Nothing deletes anything from a `chezmoi apply`. That is deliberate: apply runs
unattended and as root (`chezmoi-autoupdate`, hourly), and `/tmp` and `/var/tmp`
hold live data belonging to other services — the `systemd-private-*` directories
of every unit running with `PrivateTmp`, some of them months old and still in
use. Recursive deletion on that path would break running services.

The division of labour instead:

| What | Who cleans it | When |
|------|---------------|------|
| orca-serve's own `/tmp` | systemd (`PrivateTmp=yes`) | every stop, forever |
| orphaned `appimage_extracted_*`, dead `.mount_orca-*` | `orca-setup` | explicit run, service stopped |
| dead `.mount_orca-*` | `orca-gui` | every GUI exit |
| `~/.cache/orca/appimage-run` extractions | `orca-gui` | >24 h old, FUSE-less path only |
| `/tmp` >10 d, `/var/tmp` >30 d | `systemd-tmpfiles-clean.timer` | daily, once the rules are restored |

The repair script restores the *rules*; it does not delete. To apply them
immediately instead of waiting for the daily timer — systemd's own reaper, which
knows to spare live private directories:

```bash
sudo systemd-tmpfiles --clean
```

#### Open: the isolated SIGBUS (not acted on)

`orca-serve` took a single **SIGBUS (exit 135)** on 2026-09-14 at 17:02 and
recovered on its own in 7 s, with no kernel trace whatsoever — no FUSE error, no
squashfs error, no I/O error, no OOM. Unproven hypothesis: under FUSE the
binary's pages are served from the squashfs, so a failed page-in kills the
process — something extraction into tmpfs could not produce.

**One event is not enough to conclude, and the launch mode was deliberately left
alone.** The monitoring above exists precisely to catch a recurrence. If it does
recur, the fallback is already identified: Orca maintains a fully extracted
AppDir under `~/.cache/orca` (547 MB, a single hash, old ones purged) that the
service could launch directly — no `/tmp`, no extraction, and pages mapped from
an ordinary on-disk filesystem, so the risk disappears by construction.
`orca-gui` **already** takes that path when the AppDir is demonstrably in sync
(its mtime is newer than the AppImage's), falling back to FUSE otherwise rather
than launching a stale build.

On **macOS**, the GUI cask `stablyai/orca/orca` is in `Brewfile_personal` and
`Brewfile_pro` (every Mac). `orca-update` upgrades that cask. Never write
`cask "orca"` — that is plotly/orca, deprecated and a different app.

### cursor-setup / update-cursor-agent

Starts a private Cursor worker (`cursor-agent worker start`) that runs cloud
agents on this machine.

> **Trap this replaces:** the old unit called `~/.local/bin/agent`, which is a
> symlink to the **Grok** CLI — it has no `worker` subcommand. The service failed
> instantly, restarted every 10 s and reached **262 847 failed restarts** before
> anyone noticed. `cursor-setup` now verifies `worker --help` answers, refuses to
> enable an unauthenticated worker, and watches `NRestarts` for 15 s after start,
> disabling the service again if it is REDACTED-HOST.

> **Second trap — worker auth is not session auth.** `cursor-agent status` prints
> *"Login successful"* with the ordinary session token, but `worker start` still
> exits with *"Authentication required for worker mode"*: the worker needs an
> **API key**. `cursor-setup` therefore validates with `cursor-agent worker debug`
> (the real preflight) and stores the key in `~/.config/cursor/worker.env`
> (mode 0600, outside the chezmoi source), read by the unit through
> `EnvironmentFile=-`. Get the key from cursor.com/dashboard → Integrations.

- `update-cursor-agent` also **prunes old versions** — `cursor-agent update`
  never deletes them (570 MB for 3 versions observed). It keeps the active
  version plus the most recent one, for a manual rollback, and aborts the purge
  entirely if the active version cannot be identified.
- `update-cursor-agent --prune` purges without attempting an update. Needed
  because `cursor-agent update` itself fails with `[unauthenticated]` when no API
  key is configured — without this flag the disk is never reclaimed.

```bash
cursor-install                 # alias for cursor-setup
cursor-setup --api-key         # masked prompt, writes worker.env
cursor-setup --api-key-file ~/secret.txt
cursor-setup --worker-dir ~/Documents/Github/noxys-eu --name my-worker
cursor-setup --status          # session vs worker auth, plus the restart counter
cursor-uninstall [-y] [--purge]  # disable units + remove cursor-agent (--purge drops config/auth)
```

**Editing the exposed scope.** `--worker-dir` is repeatable and **rewrites** the
override — it never appends, so always pass the full set:

```bash
cursor-setup --worker-dir ~/a --worker-dir ~/b   # two roots (first = assignment identity)
cursor-setup --clear-overrides                   # back to the base unit
systemctl --user edit cursor-worker.service      # hand-edit, then restart yourself
```

Three things make a mistyped path survivable, all learned the hard way:

- Each path must exist — `cursor-setup` refuses a non-existent directory instead
  of silently exposing something else.
- The override rewrites `ExecStart=` wholesale, which **erases `--name` from the
  base unit**. The script re-emits `<hostname>-worker` so the worker does not
  quietly reappear in Cursor under a different name.
- `systemctl enable --now` does nothing to an already-running service, so a fresh
  override loads but the live process keeps the old command line — and
  `systemctl show` reports the *new* value, hiding it. `cursor-setup` restarts on
  override change, and `--status` prints both `Config` and `Exposé`, flagging any
  divergence in red.

### update-herdr

herdr is the odd one out: a **multiplexer, not a daemon**. Its server daemonizes
itself (reparented to PID 1) and holds the live panes, so systemd manages only
the update timer — there is no long-running unit. `herdr-setup` installs the
binary (official installer at herdr.dev on Linux; Homebrew on macOS) and
enables the timer on Linux; the server itself is started by simply running
`herdr`. chezmoi applies `herdr-setup` / `update-herdr` on every Unix machine.
On Linux, `run_once_after_14-install-herdr` runs the installer once
(`--no-service`, so an unattended apply never prompts for linger sudo). Linux
can still enable the 04:00 timer with `herdr-install`.

That also makes the update dangerous to do naively. `herdr update --handoff`
installs the new version and transfers live sessions to the new server. Without
the handoff the client moves to N+1 while the server stays at N, and the next
attach fails on a protocol mismatch (`compatible: no`) — a broken terminal, not
just a stale version. `update-herdr` passes `--handoff` only when a server is
actually running, then verifies client/server versions agree afterwards.

`agentsvc restart herdr` deliberately refuses: restarting the server would drop
your panes. Use `update-herdr` (handoff) or `herdr server stop` explicitly.

```bash
hu                  # alias for update-herdr
hs                  # herdr status server
agentsvc status herdr
```

### Aliases (bash, zsh, fish, nushell)

| Alias | Action |
|-------|--------|
| `asvcs` / `asvcu` | `agentsvc status` / `agentsvc update` |
| `<stack>-install` | run the setup script (moshi, orca, cursor, herdr) |
| `<stack>-status` | state of binary, service/timer, auth |
| `<stack>-update` | run the updater (herdr's does a pane handoff) |
| `<stack>-logs` | follow the relevant journal |
| `<stack>-restart` | restart the service — deliberately absent for herdr (panes) |
| `orca-gui`, `orca-version` | real scripts, orca-specific extras |

One uniform scheme, tab-completable on the stack name. The earlier two-letter
aliases (`mhs`, `cwl`, `hu`…) were dropped in favour of this.

## Proxmox MCP (`proxmox-mcp-add`)

`proxmox-mcp-add` registers the tailnet Proxmox MCP server (`proxmox`) in every agent
config of the current user (claude, codex, opencode, gemini, cursor-agent, copilot, omp,
grok, vibe, hermes, devin). The Bearer key is read from stdin, never stored in this
repo; `--check` changes nothing. See [docs/PROXMOX_MCP.md](../../docs/PROXMOX_MCP.md).

## Agent host (shared base for Orca / T3 Code / Paseo / Happy Agent)

One recipe for every headless agent host (Proxmox LXC). Only one or two of them
are meant to run at a time: everything below is per CT and tolerates the others
being stopped. The agent CLI set is the same everywhere
(`dot_local/share/agent-host/mise-agents.toml`); only the server on top differs.

```bash
# Proxmox host (root)
pct-bootstrap <ctid> --user <name> --no-postfix --ssh-key ~/.ssh/id_ed25519.pub
pct exec <ctid> -- tailscale up                 # if the template ships tailscale
pct-snapshot --install-timer <ctid> --at 04:20 --keep 3

# In the CT, as <name> (no chezmoi there: deploy the scripts from a clone)
gh auth login && gh repo clone jsoyer/dotfiles ~/src/dotfiles -- --depth 1
cd ~/src/dotfiles
for f in agent-host-setup agents-update agent-alert \
         orca-setup orca-pair orca-version update-orca orca-health \
         t3-setup t3-health t3-pair t3-version t3-uninstall update-t3 \
         paseo-setup paseo-pair paseo-version paseo-uninstall update-paseo; do
  install -Dm755 "dot_local/bin/executable_$f" "$HOME/.local/bin/$f"
done
install -Dm644 dot_local/share/agent-host/mise-agents.toml ~/.local/share/agent-host/mise-agents.toml

agent-host-setup [--paseo] [--vendor]         # mise + agents + ~/.bashrc + rtk hooks
#   then ONE server:
orca-setup --pairing-address <tailscale-ip> --update-at 04:30 --tailnet-only
t3-setup --host 127.0.0.1 --port 3773 --update-at 04:30   # + tailscale serve
sudo ~/.local/bin/paseo-setup --user "$USER"              # then paseo daemon set-password
#   updates (full path: sudo's secure_path skips ~/.local/bin):
sudo ~/.local/bin/agents-update --install-timer --at 05:00 --user "$USER" \
     [--restart-on paseo=paseo.service]
#   alerts (Telegram) — two files, two readers:
sudo agent-alert --configure --system   # /etc/agent-alert.conf: root units (paseo-health, orca-health)
agent-alert --configure                 # ~/.config: user units (agents-update, t3-health)
agent-alert --test
agent-host-setup --check
```

| Step | Why |
|------|-----|
| one mise template | the same exact versions everywhere; `agents-update` bumps, smoke-tests and rolls back per host |
| merge, never overwrite | re-running `agent-host-setup` adds tools new to the template, keeps every existing pin |
| `~/.bashrc` block | shims + `MISE_*_DIR` for login shells; units get the same values from their own drop-ins |
| `--vendor` | grok / agy / cursor-agent have no package feed: their official installers (`curl … | bash`) |
| rtk hooks | one `rtk init -g` per installed agent; grok and devin have none |
| two alert configs | `/etc/agent-alert.conf` is root-only (0600); `agents-update` and the T3 units run as the user and read `~/.config/agent-alert.conf` |

Current layout (Proxmox `REDACTED-HOST`, 2026-11): only the primary runs all the time.

| CT | Server | Role | Boot |
|----|--------|------|------|
| 211 `paseo` | Paseo | primary, always on | `onboot=1`, `startup order=1` |
| 210 `t3code` | T3 Code | second choice; may run next to Paseo | `onboot=0`, `pct start 210` when needed |
| 205 `orcadev` | Orca | fallback | `onboot=0`, `pct start 205` when needed |

A CT started after weeks off catches up by itself: the update timers are
`Persistent=true`, and the 04:20 host snapshots run whether the CT is up or not.

- **Moving a host** (e.g. stopping one CT for another): copy the agents' login
  dirs (`~/.claude`, `~/.claude.json`, `~/.codex`, `~/.pi`, `~/.omp`,
  `~/.config/opencode`, `~/.local/share/opencode`, `~/.gemini`, `~/.grok`,
  `~/.cursor`, `~/.config/cursor`, `~/.config/antigravity`, `~/.vibe`) and,
  for T3, `~/.t3/userdata` (paired devices + threads). Never into git.
- **Snapshots are not backups.** `pct-snapshot` keeps them on the same thin
  pool as the CT; a disk loss takes both. Back the CTs up to another device
  (vzdump job to a NAS / PBS) for that.

## Paseo server (headless)

`paseo-setup` turns a Linux box into an always-on [Paseo](https://paseo.sh)
server reachable over Tailscale only, on the same model as the Orca server.
Install the CLI per user with mise first (`"npm:@getpaseo/cli"`), then, as root:

```bash
paseo-setup --user <name>            # config + firewall + units + health timer
sudo -u <name> paseo daemon set-password
systemctl start paseo.service paseo-health.timer
paseo-setup --status
agents-update --install-timer --at 05:00 --user <name> --restart-on paseo=paseo.service
```

| Piece | What it does |
|-------|--------------|
| `~/.paseo/config.json` | listen `0.0.0.0:6767`, relay **off**, web UI **on**, hostnames `<host>` + `<host>.<tailnet>.ts.net` |
| `paseo-firewall.service` | nftables `paseo_guard`: port dropped on every interface but `lo` and `tailscale0` |
| `paseo.service` | `paseo daemon run` as `<name>`, `Requires=` the firewall (fails closed), after `tailscaled` |
| `paseo-health.timer` | every 10 min `/api/health`; two misses in a row restart the daemon and alert |
| `agents.providers` | ACP entries for agents Paseo has no built-in for, when installed: `cursor-agent acp`, `gemini --acp`, `grok agent stdio`, `devin acp`; `omp` enabled (off by default), `muse` disabled when absent. Missing keys only: edits are kept |
| `/usr/local/bin/paseo-setup` | copy of the script: sudo's `secure_path` skips `~/.local/bin` (`sudo paseo-setup: command not found`) |

- **Password first.** The unit is not started until `paseo daemon set-password`
  has stored a bcrypt hash (or `--allow-no-password`). It protects the API and
  the web UI. Revoking a single device is not documented by Paseo: rotate the
  password to cut every client.
- **Web UI kept on**, at `http://<host>.<tailnet>.ts.net:6767`: the firewall and
  the password protect it.
- **Alerts.** The health script routes through `agent-alert` (installed to
  `/usr/local/bin` by `paseo-setup`, like `orca-setup` does): configure with
  `sudo agent-alert --configure --system`; the legacy `/etc/orca-alert.conf` is
  still read. `agents-update` runs as the user and cannot read that root-only
  file: also run `agent-alert --configure` (user file), then `agent-alert --test`.
- **Helpers.** `paseo-pair` (wraps `paseo daemon pair`, interactive, run as the
  service user, never logs a link), `paseo-version` (installed / requested /
  latest), `update-paseo` (thin wrapper over `agents-update` with the restart hook
  set, then an `/api/health` check; no rollback logic of its own),
  `paseo-uninstall [-y] [--purge]` (runs `sudo paseo-setup --uninstall`;
  `--purge` also drops `~/.paseo`; the mise package is yours to remove).
- **Updates.** A running daemon keeps its binary: `--restart-on paseo=paseo.service`
  makes `agents-update` restart it (with `sudo -n`) when the Paseo CLI moved and
  the new set was kept.
- **Held tools.** `agents-update` smoke-tests but never bumps the tools in
  `AGENTS_UPDATE_HOLD` (mise names, space separated). Default on a CPU without
  AVX2: `aqua:rtk-ai/rtk`, whose x86_64 builds from 1.2.0 die with
  `Illegal instruction` on the Ivy Bridge host; pin it at `1.1.0`. Without the
  hold, the whole-set rollback would cancel every other agent's update nightly.
  `AGENTS_UPDATE_HOLD=""` holds nothing.
- **rtk on the agent hosts.** `agent-host-setup` runs one `rtk init -g` per
  installed agent (hooks are per agent, Orca/T3/Paseo need nothing): plain
  (Claude) or `--opencode`, `--codex`, `--gemini`, `--copilot`,
  `--agent cursor|antigravity|pi|omp|vibe` (with `--auto-patch
  --no-trust-filters`, except `--codex` which takes neither). Grok and Devin
  have no rtk integration. Restart the server afterwards.
- Same lessons as the Orca server: explicit PATH (mise shims, `~/.local/bin`,
  `~/.grok/bin`), pinned `MISE_*_DIR`, `0.0.0.0` + firewall instead of binding
  the Tailscale IP (absent at boot). mise's node needs `libatomic1` on a minimal
  Ubuntu template.
- **Agents outside mise.** `~/.npm-global/bin` and Linuxbrew
  (`/home/linuxbrew/.linuxbrew/bin`) join the unit PATH when they exist, so
  agents installed with `npm -g` or brew are found too.
- **SELinux (Fedora).** Under `Enforcing`, `init_t` may not execute the mise
  shim in `/home` (`203/EXEC`, `Permission denied` in the journal, AVC on
  `user_home_t`). The unit starts it through `/usr/bin/env` (`bin_t`): the
  daemon then runs as `unconfined_service_t`, which may read the home. Harmless
  elsewhere.
- **Hosts whose `config.toml` belongs to chezmoi** (Raspberry Pis, a desktop):
  put Paseo in `~/.config/mise/conf.d/paseo.toml` instead (`node = "lts"` +
  `"npm:@getpaseo/cli"`), and point agents-update at that file with a drop-in
  `Environment="MISE_GLOBAL_CONFIG_FILE=<home>/.config/mise/conf.d/paseo.toml"`
  (its backup and rollback then act on it, not on the chezmoi file). On a
  Raspberry Pi, also `Nice=19` + `IOSchedulingClass=idle`: a heavy `npm install`
  once rebooted one through the hardware watchdog.
- **Paseo Desktop next to the service** (Linux rpm/AppImage): the app manages a
  bundled daemon by default, on the same `~/.paseo`. Write
  `~/.config/Paseo/desktop-settings.json` before its first start with
  `"daemon": {"manageBuiltInDaemon": false}` (and `"updates": {"mode": "notify"}`
  if the system package manager owns it), then add `localhost:6767` as a host:
  the app uses the service's daemon instead of starting its own.

## Happy Agent server (headless)

`happy-setup` turns a Linux box into an always-on [Happy Agent](https://github.com/slopus/happy-agent)
server running as the agents' user (same model as Orca / T3 / Paseo: no
separate workload user). Happy Agent runs the agent loop itself on that user's
provider logins; Happy Desktop reaches it through **Tailcat** (WireGuard, no
open port), phones through a Happy **relay**. It binds no TCP port, so there is
no firewall step. Install the agent CLIs first (`agent-host-setup --vendor`),
then, as root:

```bash
happy-setup --user <name> [--relay https://happy-relay.example] [--name "Full Name" --email you@example.com]
# log the agents in as <name>: claude, codex login --device-auth, grok login, agy, gh auth login
systemctl restart happy-agent.service        # picks up new provider logins
happy-setup --status --user <name>
happy-setup --user <name> --upgrade          # newer stable release, drained + rolled back on failure
```

| Piece | What it does |
|-------|--------------|
| `/usr/local/bin/happy-agent` | latest stable release (or `--version vX.Y.Z`), `linux-x64`/`linux-arm64`, SHA-256 checked against the release `.sha256`, root-owned |
| `~/happy/config/happy.toml` | created **only when absent** (0600): optional `[profile]`, team mode off, a fresh 43-char `[api]` token, Tailcat on (port 24779), `permission_mode = "auto"`. Never rewritten |
| `~/.config/happy-agent/service.env` | `HAPPY_AGENT_HAPPY_SERVER_URL` from `--relay` (self-hosted relay), 0600 |
| `happy-agent.service` | `happy-agent run` as `<name>`, `UMask=0077`, explicit PATH + pinned `MISE_*_DIR`, after `tailscaled` |
| `happy-health.timer` | every 10 min an authenticated `/v0/health` on the unix socket must say `ready`; two misses in a row restart the daemon and alert (`agent-alert`) |
| `/usr/local/bin/happy-setup` | copy of the script (sudo's `secure_path` skips `~/.local/bin`) |

- **Secrets stay private.** The `[api]` token and the Tailcat address
  (`~/.happy/agent/tailcat/address`) are never printed: register the server in
  Happy Desktop (`[connections.<id>]` with `address`, `port`, `token`) by
  copying them privately. Anyone with both can drive the server as you.
- **Sandbox.** Commands run under Bubblewrap in Auto (`apt-get install
  bubblewrap socat`); an unprivileged LXC needs `nesting=1` and working user
  namespaces (`unshare -Ur true`). Ubuntu 24.04 also needs an AppArmor `userns`
  allowance for the binary (see the upstream permissions doc).
- **Upgrades** are not handled by `agents-update` (not a mise tool):
  `happy-setup --upgrade` downloads and verifies first, then `happy-agent drain`,
  stop, swap, start and waits for `ready`; the old binary stays as
  `happy-agent.prev` and is restored automatically when the new one is not ready.

## Proxmox host helpers

Run as root on the Proxmox VE host (`REDACTED-HOST`). Both refuse to run where `pct`
is missing, and are only deployed on Linux.

### pct-bootstrap

First-day setup of an LXC container, idempotent (`--dry-run` shows what would
change, a second run reports everything as already done):

```bash
pct-bootstrap 210 --user jeromesoyer --no-postfix [--ssh-key ~/.ssh/id_ed25519.pub]
pct exec 210 -- passwd jeromesoyer        # if you also want a password
```

| Step | What it does |
|------|--------------|
| user | creates it (bash shell), adds it to `sudo`/`wheel`, `/etc/sudoers.d/90-<user>` NOPASSWD, `visudo -cf` before the rename |
| keys | appends each `--ssh-key` to `authorized_keys` (no duplicates) |
| root SSH | `sshd_config.d/00-no-root.conf` = `PermitRootLogin no`, `sshd -t` checked (removed again on failure), then sshd is **restarted** (never reloaded: the SIGHUP re-exec killed it on Debian 13) and started again if it is down; `--keep-root-ssh` skips it |
| DNS | only when names do not resolve: with systemd-resolved, `/etc/.pve-ignore.resolv.conf` + `/etc/resolv.conf` -> resolved stub; otherwise a hint for `pct set <id> --nameserver` |
| postfix | `--no-postfix` disables it (templates enable it on port 25 for nothing) |

Why the DNS step: with no nameserver in `pct config`, Proxmox copies the host
`resolv.conf` into the container at each start. A host on Tailscale MagicDNS
(`100.100.100.100`) hands containers a resolver they cannot reach.

### pct-snapshot

Rotating snapshots taken just before a guest's unattended updates (CT 205: 04:20,
then `orca-update` 04:30 and `agents-update` 05:00). Containers and VMs (`qm`)
alike. Only `<prefix>-YYYYMMDD-HHMM` snapshots rotate; `pre-orca` or manual ones
are never deleted.

```bash
pct-snapshot 205                          # snapshot now, keep the last 3
pct-snapshot --list 205
pct-snapshot --install-timer 205 --at 04:20 --keep 3
pct-snapshot --uninstall-timer 205        # snapshots are kept
```

The timer is `pct-snapshot-<id>.{service,timer}` (`Persistent=true`: a missed run
happens at boot) and runs a root-owned copy in `/usr/local/sbin`, not the
chezmoi-managed one in root's home.

## Related Documentation

- [RUNBOOK.md](../docs/RUNBOOK.md#script-reference) — Script reference
- [ARCHITECTURE.md](../docs/ARCHITECTURE.md#package-management) — Package management system
- [ONBOARDING.md](../docs/ONBOARDING.md#working-with-ai-agents-and-skills) — Adding custom agents and skills

## Example Workflows

### Install a new package and sync to all machines

```bash
brew install ripgrep              # macOS/Linux: breww intercepts
# OR
apt install ripgrep               # Debian/Ubuntu: aptw intercepts
# Manifest updates + explicit wrapper commits
# Other machines run chezmoi apply and install ripgrep automatically
```

### Update all Claude agents quarterly

```bash
update-claude-agents
# Fetches latest agents from VoltAgent + msitarzewski
# Commits to chezmoi repo
# Other machines pull on next chezmoi update
```

### Create desktop launchers for toolbox apps

```bash
tbx-export-apps fedora-43
# All .desktop files from fedora-43 appear in your app menu
# Click to launch directly from desktop
```

### Set up a new project with Claude Code

```bash
cd my-new-project
npm init vite@latest .
claude-init
# Generates CLAUDE.md with tech stack and dev commands
```
