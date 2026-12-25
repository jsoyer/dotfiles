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

**Purpose:** Manual full-upgrade entry point. It is a thin wrapper of `sysup`, the single update path (OS packages, Flatpak, Homebrew, AI CLIs, mise, herdr). Unattended `chezmoi-autoupdate` does not call it.

**Usage:**
```bash
cmupgrade --dry-run      # list what sysup would run; executes nothing
cmupgrade                # same as: sysup
cmupgrade --reboot       # other options go straight to sysup
```

**What it does:**
1. Prints `cmupgrade now runs sysup` to stderr, then `exec sysup` with the remaining arguments.
2. `--yes` / `-y` are accepted and dropped: `sysup` never prompts.
3. Never escalates privileges itself: `sysup` owns the sudoers rule.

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

### sshkeys

Manage `~/.ssh/authorized_keys` locally or on a remote host (needs `ssh-keygen`; `fzf` optional).

```bash
sshkeys                          # fzf menu: list / add / remove
sshkeys ls  [--host H]           # type, SHA256 fingerprint, comment, [restricted] / [managed]
sshkeys rm  [--host H] [--yes]   # fzf multi-select (Tab/Space), Enter removes after confirmation
sshkeys add [--host H] [--yes] [SOURCE...]
```

- **Sources**: a `.pub` file, `gh:<user>` (GitHub public keys via `curl`, else `gh api`), `op://vault/item/field` (`op read`, else `secret-read`), or `-`/nothing for pasted stdin.
- **Validation**: every key is checked with `ssh-keygen -l`; invalid lines are rejected, duplicates skipped by fingerprint, anything containing a private key refused.
- **Protected keys** are never offered for removal: `fleet-master-*` comments and the key of the current SSH session (`SSH_USER_AUTH`). With `--host`, keys matching a local public key (`~/.ssh/*.pub`, `ssh-add -L`) are also protected against self-lockout; `--force` lifts only that one. Removing every key is refused.
- **Writes** ask `[y/N]` (non-tty stdin requires `--yes`), make an `authorized_keys.bak-YYYYmmdd-HHMMSS` backup, then replace the file atomically (mode 600, `~/.ssh` 700).
- **Remote mode** reads with `ssh -o BatchMode=yes` and pipes the new content on stdin to a POSIX `sh` snippet; no key material appears in the ssh command line.
- Exit codes: 0 ok, 1 nothing done or declined, 2 usage or validation error. Tests: `python3 scripts/test_sshkeys.py`.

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

### gh-app-token

Prints a short-lived (1 h, cached) GitHub App installation token for one owner, minted from the App private key (`GH_APP_ID` or `~/.config/gh-app/app-id`, `~/.config/gh-app/key.pem`). No cap on the number of machines, unlike `gh auth login` OAuth tokens. See [GITHUB_APP.md](../../docs/GITHUB_APP.md).

```bash
gh-app-token <owner>        # token for a personal account or an organisation
gh-app-token --print-jwt    # App JWT only, no network
```

### git-credential-ghapp

The matching git credential helper (opt-in, per machine, enabled with `git config`). It answers for `github.com` only and prints nothing otherwise, so git falls through to its next helper. Both scripts are deployed on containers and servers only (`package_profile` `server`, or a `-server` / `-container` machine profile); clients keep the regular `gh auth login`.

### gh-app

Runs `gh` with the GitHub App token of the repository owner (from `-R owner/repo`, else the `origin` remote). `gh` has no native App support, so the token is given to the child process only and never exported. Same deployment scope as `gh-app-token`.

```bash
gh-app pr create --fill
gh-app -R noxys-eu/some-repo issue list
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

**`secret-read`** — Single 1Password read entry point for automation

Reads `op://Infra/...` through 1Password Connect, a read-only service account or the desktop app, depending on the host's `op_backend`. The personal vault is served by the desktop app only; the admin vault is refused (exit 2). Exit codes: 0 served, 2 refused, 3 no backend served, 4 not found. Values never reach argv or the journal. Runbook: [docs/SECRETS.md](../../docs/SECRETS.md).

```bash
secret-read op://Infra/Telegram/chat-id        # one field
secret-read --item "op://Infra/Shell Secrets"  # whole item as JSON
printf '%s\n' REF1 REF2 | secret-read --batch  # JSON per reference
secret-read --status                           # backend, Connect, tokens, last journal line
```

**`connect-enroll`** — Give fleet hosts a 1Password Connect token (admin, by hand)

Creates a per-host Connect token with `op connect token create` and pipes it into `secret-read --install-token connect` over ssh (never in argv or output), sets `op_connect_host` in the host's `chezmoi.toml`, applies the secret-read config and verifies `connect=ok`. Idempotent. Interactive (admin `op` sign-in), so not part of chezmoi-autoupdate or sysup. Runbook: [docs/SECRETS.md](../../docs/SECRETS.md) section 6.

```bash
connect-enroll --server <server> --url https://<name>.<tailnet>.ts.net --all --dry-run
connect-enroll --server <server> --url https://<name>.<tailnet>.ts.net <host> [<host> ...]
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

`install-ai` installs the seven mandatory AI CLIs, one official one-liner each,
idempotently: **claude, copilot-cli, codex, grok, pi (pi.dev), omp (omp.sh),
agy (Antigravity CLI)**. `update-ai` (shell function, runs inside `sysup`)
upgrades the same seven. cursor-agent is retired (2026-12-02): `install-ai
--only cursor` refuses it, see *Retired stacks* below. omp is a separate product from pi — different
binary (`omp`). **macOS** keeps Homebrew `can1357/tap/omp` (`bup`); **Linux and
the rest** use `https://omp.sh/install`. agy follows the same split: **macOS**
keeps the Homebrew cask `antigravity-cli` (`install-ai` never touches it there),
**Linux** uses `https://antigravity.google/cli/install.sh` (`~/.local/bin/agy`,
upgraded with `agy update`); a Linuxbrew cask copy is uninstalled first.

```bash
install-ai              # install whatever is missing
install-ai --status     # presence + version of each
install-ai --only grok  # a single one
```

Two rules learned the hard way:

- **These CLIs never go in a Brewfile** (except **omp and agy on macOS**, which
  stay on `can1357/tap/omp` and cask `antigravity-cli`). Each ships its own installer and self-updater; a
  brew/npm copy fights it. pi ended up installed through two channels at once
  (`~/.npmrc` sets `prefix=~/.npm-global`, so the system npm and Linuxbrew's
  npm share one global prefix — what looks like two installs may be one).
  `pi-coding-agent` is blacklisted in `Brewfile_blacklist`.
- **Grok is probed at `~/.grok/bin/agent`, never as `agent` on PATH** — that
  name used to belong to cursor-agent (now retired) and flip-flopped between
  the two (it is what caused the cursor-worker crash-loop).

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

Five independent agent tools with different runtime scopes and service managers.
**Moshi / Rex / T3 / Paseo are not enabled automatically**:
`chezmoi apply` only drops the files on disk. Run `agentctl install <tool>` and
then `agentctl configure <tool>` on machines that should host them. **herdr is
the exception**:
- **macOS** — Homebrew formula on the hostname Brewfile overlays (`bup` upgrades it)
- **Linux** — official `https://herdr.dev/install.sh` via `run_once_after_14-install-herdr`
  (never Linuxbrew). The systemd update timer stays Linux-only (`herdr-install`).

| Stack | Runtime scope | Install | Configure | Native service |
|-------|---------------|---------|-----------|----------------|
| **Moshi** (mobile terminal) | `--user` (+ launchd on macOS) | `agentctl install moshi` | `agentctl configure moshi` | `moshi-hook.service`, `moshi-update.{service,timer}` |
| **herdr** (multiplexer) | `--user` | `agentctl install herdr` | `agentctl configure herdr` | `herdr-update.{service,timer}` (Linux) |
| **Rex** (terminal + multiplexer) | `--user` on Linux (headless); app on macOS | `agentctl install rex` | `agentctl configure rex` | `rex.service` (created by `rex server install`) |
| **T3 Code** (headless server) | `--user` (+ linger), Linux only | `agentctl install t3` | `agentctl configure t3`; `agentctl connect t3` | `t3code.service`, update and health timers |
| **Paseo** (agent server) | **system** (root), Linux only | `agentctl install paseo` (`npm install -g`) | `agentctl configure paseo` | `paseo.service`, firewall, health timer |

`agentctl` is the user-facing lifecycle entry point for all five. It keeps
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

Targets are `t3`, `paseo`, `moshi`, `herdr` and `rex` (`orca`, `happy` and `cursor`
only for `uninstall`/`purge`: they are retired).
For Paseo, `agentctl install paseo` runs `npm install -g @getpaseo/cli@latest`
(Paseo is a real npm global, not a mise tool: the daemon UI "Update" button
requires it); `agent-host-setup --paseo` does that plus the migration off mise.
Where chezmoi manages `~/.config/mise/config.toml` (`chezmoi source-path`
succeeds), `agent-host-setup` writes any missing template tools to
`~/.config/mise/conf.d/agent-host.toml` instead (mise loads it as global config):
chezmoi would rewrite `config.toml` and `mise prune` would then uninstall them.
`agentctl configure <tool>` requires that tool to be installed first. It never
installs a missing binary implicitly. `install` does not enable the server or
worker service. `pair` exists only for tools that offer client pairing; use
`connect t3` for the T3 Connect account link. Each native command remains
available for advanced options. `agentctl purge` removes local state but never
edits chezmoi or mise manifests. Paseo's CLI is an npm global and is not
removed by `paseo-uninstall`; run `npm uninstall -g @getpaseo/cli` if you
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

### rex-setup

Installs and configures [Rex](https://www.superlogical.com/rex): a headless
personal server on Linux (`rex.service`, `systemd --user`), the graphical app on
macOS. Headless mode uses Tailscale by default and requires it unless
`--no-tailscale` is given: the server listens on the
tailnet (`tailnet://:7297`) and clients connect to
`http://<host>.<tailnet>.ts.net:7297`; SSH works too. There is no pairing step
through `agentctl`.

```bash
rex-setup [--headless|--gui] [--user] [--channel NAME] [--no-tailscale] [--[no-]allow-identified]
          [--no-service] [--no-install] [--no-skill] [--dry-run] [-y]
rex-setup --status | --update | --uninstall
agentctl install rex           # binary/app only (rex-setup --no-service)
agentctl configure rex         # server and agent skill (rex-setup --no-install)
agentsvc logs rex              # journalctl --user -u rex.service -f
```

Restarting the server ends every program running in its sessions, so
`agentsvc restart` (all targets) skips Rex: use `agentsvc restart rex`. For the
same reason `rex-setup` and `rex-uninstall` refuse to run inside a Rex terminal.
The Tailscale access choice is kept in `~/.config/rex-setup/state`.

### rex-uninstall

Removes Rex (`rex-uninstall [-y] [--purge]`); `--purge` also erases local state.
Also reachable as `agentctl uninstall rex` / `agentctl purge rex`.

### Retired stacks: cursor-agent, Orca, Happy

Retired on every host on 2026-12-02 (only Paseo and T3 Code stay, plus moshi).
Their installers, updaters, units and aliases are gone; `install-ai`, `agentsvc`
and `agentctl` refuse them (except `agentctl uninstall|purge`). What is already
installed in user scope is cleaned up by `retire-agent-stacks`, which chezmoi
runs as the target user from `run_onchange_after_20-retire-agent-stacks` (Linux
and macOS, not toolbox). The hook never fails `chezmoi apply`:

- **cursor**: `cursor-uninstall -y` (stops `cursor-worker`/`cursor-update`
  first, removes the binaries and user units); macOS also `brew uninstall
  --cask cursor-cli`. The Cursor IDE cask stays.
- **Orca**: macOS `orca-uninstall -y` (cask without `--zap`, untap
  `stablyai/orca`). On Linux, system cleanup for **Orca and Happy** is
  detected and reported, not performed. Keep the shared `agent-alert` and
  `/etc/agent-alert.conf` when cleaning up Orca.
- Stale wrappers (`orca-setup`, `update-orca`, `happy-setup`, ...) that chezmoi
  never deletes, and Orca's agent skills (moved to
  `~/.local/state/retire-agent-stacks/backup/`).
- Writes the `install-ai` opt-out markers (`~/.local/state/install-ai/opt-out/`).

If Linux system files remain, the helper exits 3 and reports this through
`agent-alert` (category `chezmoi`). An administrator must handle those files
separately using trusted system tooling. Do not run uninstallers from a
user-writable path as root. User data is never deleted by this helper.

```bash
retire-agent-stacks --check     # exit 0 when nothing is left
retire-agent-stacks --dry-run   # show user cleanup and pending system work
retire-agent-stacks             # run user cleanup; report pending system work
```

### Alerting (agent-alert)

`agent-alert [--category C] [--title T] [--priority low|default|high] [--tags a,b] [--strict] "msg"`
is the single push channel of `agents-update`, `t3-health`,
`paseo-health` and `chezmoi-autoupdate`; changing backend is a config change.
Categories select the Telegram topic: `fleet`, `agents`, `chezmoi`, `media`.

| File (first readable, safe one wins) | Used by |
|------|------|
| `$AGENT_ALERT_CONF` | tests / overrides |
| `~/.config/agent-alert.conf` | user contexts: `chezmoi-autoupdate`, user units (t3), `agents-update`; generated by `dotfiles-generated-config alert` (1Password) or `agent-alert --configure` |
| `/etc/agent-alert.conf` | root contexts (`paseo-health`); installed by `agent-alert --install-system` (copy of the user file) or `sudo agent-alert --configure --system`; chezmoi never generates it |
| `/etc/orca-alert.conf` | legacy, no longer read: only reported as an error when no usable config exists |

| Key | Meaning |
|-----|---------|
| `ALERT_BACKEND` | `telegram` or `none` (a comma list stays accepted so another backend can be added later); default: telegram if token and chat are set, else none. A removed or unknown entry warns |
| `ALERT_TELEGRAM_BOT_TOKEN`, `ALERT_TELEGRAM_CHAT_ID` | Telegram Bot API `sendMessage` (text truncated to 3900 chars) |
| `ALERT_TELEGRAM_THREAD_FLEET`, `_AGENTS`, `_CHEZMOI`, `_MEDIA`, `_LIVESYNC` | topic (`message_thread_id`) per category; `livesync` falls back to the `_AGENTS` topic when unset |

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
Until a host has both configs (system for `paseo-health`, user for
`agents-update`, `chezmoi-autoupdate` and the T3 units), its alerts are journal only.
No config at all stays a quiet, explicit journal-only choice.

```bash
agent-alert --configure            # user file, prompts (token via read -s)
sudo agent-alert --configure --system
agent-alert --install-system       # non-interactive: user file -> /etc/agent-alert.conf
agent-alert --test                 # reports backend + config file, exits 1 on failure
dotfiles-generated-config alert    # user file from 1Password (op://Infra/Telegram)
```

`agent-alert --install-system` copies the calling user's `~/.config/agent-alert.conf`
(or `$AGENT_ALERT_CONF`; under `sudo` the `SUDO_USER` file) to `/etc/agent-alert.conf` with
`sudo -n install -m 0600 -o root -g root`. Run it once the user file exists (after
`dotfiles-generated-config alert`), on every host with a root unit (`paseo-health`);
`bootstrap-paseo-ct.sh` runs it when the file is already there. Exit 2 when the source is
missing, group/world accessible, or lacks `ALERT_TELEGRAM_BOT_TOKEN` or a chat id;
"already up to date" (exit 0) when identical; a different system file is first saved as
`/etc/agent-alert.conf.bak-<date>`. Rerun it after rotating the token.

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
Linux only; macOS gets the `t3-code` cask (host overlay `Brewfile_<host>`; `Brewfile_personal`/`_pro` are frozen). There is **no `t3-gui`**: the desktop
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
[`docs/MISE.md`](../../docs/MISE.md). Paseo is a real `npm -g` install
upgraded outside mise and the pinned rollback group.

| Channel | CLIs | Update | Rollback |
|---------|------|--------|----------|
| mise (`npm:` / `pipx:` / `aqua:`) | claude, codex, copilot, opencode, opencode2, pi, omp, cline, vibe, gemini, paseo, rtk (+ node, bun, uv) | Pinned set: `mise upgrade --bump --pin --no-prune`; Paseo: `npm install -g @getpaseo/cli@latest` (unless held; default hold on non-AVX2 CPUs: rtk) | Pinned set: restore the config backup; Paseo failure is reported separately, does not roll back the set, and prints `npm install -g @getpaseo/cli@<previous>` |
| vendor updater | grok, agy, devin | `<cli> update` (devin under `script`: it needs a terminal) | none — reported as broken |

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

**Root launcher, not a root copy.** systemd cannot execute a script under
`/home` on SELinux hosts, so the unit runs `/usr/local/bin/agents-update`, a
~5-line POSIX `sh` launcher that checks `<home>/.local/bin/agents-update` is
executable (otherwise: message on stderr, exit 127, so the alert path fires),
refuses to run at all as root (exit 126; the unit runs as `User=`, so root has no
reason to start it: root maintenance goes through
`sudo ~/.local/bin/agents-update --install-timer ...`, which runs the script
itself, not the launcher; that installer is already root running a user-owned
script, so the hook copy below does not widen that trust) and
runs `exec /usr/bin/env bash <that script> "$@"` (same `/usr/bin/env` trick as
`paseo-setup`). A `chezmoi update` therefore refreshes what the timer runs; hosts
without chezmoi must copy the script to `~/.local/bin/agents-update` themselves.
Re-run `--install-timer` only when the timer/unit changes (schedule, user,
`--restart-on`); the `obsidian-update`/`livesync-update` hooks are copied to
`/usr/local/bin` only when they are plain files (not symlinks) inside
`~/.local/bin`, otherwise a warning is logged and they are skipped; it rewrites the launcher only if different, prints what it did,
and `--install-timer --dry-run` shows the launcher without writing. Migration:
re-running `--install-timer` replaces an old full root copy by the launcher and
keeps the old file once as `/usr/local/bin/agents-update.bak-<date>` (never
overwritten). Rollback: `sudo mv /usr/local/bin/agents-update.bak-<date>
/usr/local/bin/agents-update`.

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

#### Self-hosted LiveSync CLI

`livesync-cli` is the official command-line client of
[Self-hosted LiveSync](https://github.com/vrtmrz/obsidian-livesync/tree/main/src/apps/cli):
it syncs a vault with CouchDB without Obsidian. It is not on npm, so the payload
is built from a **pinned** upstream tag (`dot_local/share/livesync-cli/pin.env`:
tag + 40-hex commit, never "the latest"). One tool per role:

| Tool | Role |
|------|------|
| `livesync-update` | sole owner of the payload (`~/.local/lib/livesync-cli/{releases,current,previous}`): builds the pinned release, tests it, switches atomically, rolls back, alerts |
| `livesync-setup` | per-vault instance installer (`--mode cli\|daemon`, `--instance`, `--vault`, `--check`) |
| `livesync` | wrapper agents call (`livesync --instance <n> sync\|ls\|cat\|put ...`); refuses destructive commands |
| `livesync-settings` | writes `~/.config/livesync-cli/<n>/settings.json` (0600) |
| `livesync-uninstall` | definitive removal with an opt-out marker |
| `vault-git-backup` | commit-only GitHub backup of a vault (Linux, one pusher per vault) |

**Vaults and modes.** Default set: `noxys`, `jsoyer` (both hosts and workstations)
and `work`, the work vault, **on workstations only** (never a daemon host:
`livesync-setup` refuses it with code 4, so does `agent-host-setup --livesync`).
A workstation (a workstation profile, a graphical session or an Obsidian config)
never runs a daemon: the Obsidian plug-in is its only syncer, the CLI is
`cli` mode (on demand, `livesync --instance <n> sync`). A headless host
(`rpi`, `debian`, `ubuntu-server`, `fedora-server`, `arch-server`,
`arch-container`) may run `daemon` mode: a user unit `livesync-mirror@<n>` keeps
the vault as plain files under `~/vaults/<n>` (0700). `alpine`, `freebsd`,
`windows` and `mac-pro` install nothing. Syncthing in or above a vault is
refused (code 4).

**chezmoi data.** Everything per machine is data, in `~/.config/chezmoi/chezmoi.toml`;
the default is an empty list, so nothing is installed until you opt in:

```toml
[data.livesync]
    deny = false          # true: the host is denied, chezmoi drops ~/.config/livesync-cli/deny and does nothing else
    build = true          # false = receiver: never builds, a builder pushes the payload (D18)
    push_to = []          # SSH hosts a builder pushes the payload to
    vaults = [
      { name = "noxys",  path = "", mirror = true, backup = false },
      { name = "jsoyer", path = "", mirror = true, backup = false },
    ]
```

`chezmoi init` asks "Install the LiveSync CLI?" once (never on `base`,
`alpine`, `freebsd`, `windows`, `mac-pro` or under `CI`); an existing table is
re-emitted untouched (a hand-set `backup = true` or an added vault survives).
`run_onchange_after_livesync-cli.sh` then, per vault: renders the settings from
1Password when `op` is signed in, runs `livesync-setup`, and (daemon + `backup = true`
+ `backup.env`) installs the backup timer. It honours the opt-out markers, never
reinstalls what `livesync-uninstall` removed, and only reports an instance that
left the list (`livesync-uninstall --instance <n>`). On a host with a payload it
calls `livesync-update` once first (build, or wait for a push).

```bash
livesync --instance noxys status             # instance, mode, unit, last_exit, last_alert, state_log, journal
livesync-setup --check                       # linger=, update_hook=, per instance mode/unit/settings
livesync-setup --reset-partial noxys         # undo an interrupted first sync before rerunning setup
livesync-setup --force --instance noxys      # reinstall after a livesync-uninstall
livesync-uninstall --instance noxys --yes    # opt out one vault (--all: the whole host)
livesync --instance noxys --pause-daemon cat "Notes/x.md"
```

`livesync status` reads no database and takes no lock: it prints `last_exit` and
`last_alert` from the per-instance state log (`~/.local/state/livesync-cli/<instance>.log`,
plus `journal=ok|empty` and hints when journald is empty or volatile). If an
initial `fetch` fails or is interrupted (leaving `~/.local/state/livesync-cli/<instance>.bootstrap-partial`),
run `livesync-setup --reset-partial <instance>` to quarantine only fetch-created
files into `~/.local/share/livesync-cli/<instance>/reset-partial-<utc>/` and
clear the new database before retrying `livesync-setup`.

A daemon needs `loginctl enable-linger <user>`: `livesync-setup` prints the exact
root command (exit 1) when it cannot do it itself.

**Settings** come from the 1Password item `LiveSync-<Name>` plus the non-secret
`settings.base.json`. Where `secret-read` is configured:
`livesync-settings render --instance <n> --from-op` (reads `op://Infra/LiveSync-<Name>/{uri,user,password,dbname,passphrase}`
through `secret-read --batch`, values never on argv; an optional `path_obfuscation` field,
`true` or `false`, declares a vault that uses path obfuscation, and the server must then
announce the same value). The render then adopts the vault's
preferred tweak values from CouchDB (whitelisted keys; `--no-remote-tweaks` skips it; a
structural change on an existing `settings.json` exits 4, see GENERATED_CONFIG.md). Without a backend (a CT), pipe the
item from a machine that has one:

```bash
python3 ~/.local/bin/secret-read --item op://Infra/LiveSync-Noxys \
  | ssh <ct> livesync-settings render --instance noxys --from-stdin
```

See [GENERATED_CONFIG.md](../../docs/GENERATED_CONFIG.md#livesync-settings).

**Plugin release watch.** The weekly `livesync-plugin-watch` workflow
(`scripts/livesync_plugin_watch.py`) opens one issue `LiveSync plugin <version> released`
when upstream publishes a newer stable plugin release (not `-cli`), as a reminder to update
the Obsidian plugin on the clients and to check the CLI pin. Existing issues, open or
closed, are the state: it never opens a duplicate.

**livesync-update.** Builds only the pinned release (a bump is a commit that
changes `pin.env`; the weekly `livesync-bump` workflow proposes it as one PR,
merged by hand), `npm ci --omit=dev` from our own lockfile, tests, switches
`current` and restarts the active instances; a failure restores the previous
release and alerts. The `agents-update` unit runs it as `ExecStopPost` hook. A
fragile host (heavy npm I/O trips its watchdog, under 1 900 000 kB of RAM) is a
**receiver**: `build = false` in its data (written to
`~/.config/livesync-cli/update.env` as `LIVESYNC_BUILD=0`), and the builder lists
it in `push_to` (`LIVESYNC_PUSH_TO`). The builder's key is confined on the receiver
to write-only rsync into `incoming/` by one `authorized_keys` line, verify
`test -x /usr/bin/rrsync` first (fallback `/usr/local/bin/rrsync`, adjust the path):

```
command="/usr/bin/rrsync -wo /home/<user>/.local/share/livesync-cli/incoming",restrict,from="<tailnet IP of the builder>" ssh-ed25519 AAAA... livesync-push
```

A builder that pushes builds with Node major `LIVESYNC_BUILD_NODE_MAJOR` (default
`22`, env or `update.env`): a system/PATH Node of another major is skipped and
`mise install node@22` is used, because a receiver refuses a release built for a
different Node major (`incoming release built for Node 26, receiver has 22`). After
fixing a builder, run `livesync-update --force` on it to rebuild and re-push.

The receiver activates a pushed release locally through the
`livesync-incoming.path` unit; only the build step has a hardware guard.

**Backup.** `vault-git-backup init --instance <n> --remote <url>` (daemon host,
one deploy key per repository, `~/.ssh/vault-backup-<n>_ed25519` 0600) then
`vault-git-backup run` / `--install-timer`: commit only, never a force-push; the
vault is never written to. A mass deletion (more than 20 tracked files, more than
10 %, or a whole top-level directory) pauses the backup (exit 4, one alert): the same
deleted set is accepted automatically after 24 h of continuous observation (every hourly pass), restored files resume normal runs, and
`touch ~/.config/livesync-cli/<n>/allow-deletions` accepts at once, once the pause alert has been
raised and for that deleted set only (the file is consumed; a stale one is deleted).
Other clones of the repository:
`vault-git-backup --readonly-clone <path>` (Linux; on macOS
`git -C <path> remote set-url --push origin DISABLED`). On an Obsidian clone,
copy `data.json` and `workspace*.json` aside before the first `git pull` (the
`.obsidian` policy only commits what is safe) and put them back afterwards. Work notes
may live in the Jsoyer vault: they are synced and backed up like the rest.

**Hosts without chezmoi (headless, e.g. a CT).**

- **A (recommended):** install chezmoi, write `~/.config/chezmoi/chezmoi.toml`
  with `machine_profile = "debian"`, `package_profile = "base"` and a
  `[data.livesync]` block listing `noxys` and `jsoyer` with `mirror = true`, then
  `chezmoi init --apply jsoyer`: bumps, opt-out and the `run_onchange` script all work.
- **B (fallback):** `agent-host-setup --livesync noxys,jsoyer` from a clone at a noted
  SHA. It installs each vault in `daemon` mode, then prints, per vault, the stdin
  command for the settings **followed by** `livesync-setup --mode daemon --instance <n>`
  to run again (idempotent: bootstrap and activation happen on that second pass).
  `agent-host-setup --check` prints `livesync=<n>:<state>,...`. Bumps need a re-copy.

A host that must never carry LiveSync: set `deny = true` in its chezmoi data (the
documented way). Fallback only, when chezmoi is not in play: by hand
`mkdir -p ~/.config/livesync-cli && : > ~/.config/livesync-cli/deny && chmod 600 ~/.config/livesync-cli/deny`.
The marker is never removed automatically; delete it by hand to lift it.

**Agent policy.** On a daemon host work on the files under the vault (the base
commands are refused while the unit is active, code 3, except with
`--pause-daemon`). On a workstation run `livesync --instance <n> sync` before
reading and after writing. In `ls`, `*` marks a conflict: report it. `put`, `rm`
and `resolve` only under `LIVESYNC_WRITE_PREFIXES` (default `Robot Workspace/`,
`21 - AI-Memory/`); never `rm` a human note. `rebuild`, `fetch`, `setup` and
`remote-*` are blocked by the wrapper. `work` is the work vault: never copy its
content to the other vaults. Renamed from `varonis`: an instance installed under the old name must be
re-created as `work` (item `LiveSync-Work`); none was deployed before the rename. `livesync-cli` coexists with the Obsidian CLI
(`ob`): different tools, never both on the same vault folder.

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
| `<stack>-install` | run the setup script (moshi, herdr, rex, t3, paseo) |
| `<stack>-status` | state of binary, service/timer, auth |
| `<stack>-update` | run the updater (herdr's does a pane handoff) |
| `<stack>-logs` | follow the relevant journal |
| `<stack>-restart` | restart the service — deliberately absent for herdr (panes) |

One uniform scheme, tab-completable on the stack name. The earlier two-letter
aliases (`mhs`, `cwl`, `hu`…) were dropped in favour of this.

## Tailnet MCP servers (`mcp-add`, `proxmox-mcp-add`)

`mcp-add` registers a tailnet MCP server (Streamable HTTP + Bearer key) in every agent
config of the current user (claude, codex, opencode, gemini, cursor, copilot, omp,
grok, vibe, hermes; devin reported). `MCP_NAME` / `MCP_HOST` / `MCP_PATH` (or `MCP_URL`)
choose the server; the key is read from stdin and also kept in `~/.config/mcp-keys`
(0600) for the chezmoi-managed opencode config; `--check` changes nothing.
`proxmox-mcp-add` = `mcp-add` for the Proxmox server. Used for `proxmox` and
`obsidian-<vault>`. See [docs/MCP_SERVERS.md](../../docs/MCP_SERVERS.md) and
[docs/PROXMOX_MCP.md](../../docs/PROXMOX_MCP.md).

## Obsidian vault reorganisation (`vault-reorg`)

`vault-reorg` reorganises a vault in a separate Git clone: `start`, `mv [--dry-run]`
(moves and rewrites the `[[links]]` / Markdown links it breaks, verifies, commits;
rolls back on any failure or broken link), `check`, `status`, `abort --yes`,
`finish [--merge]` (re-checks the merged result before pushing). Refuses the live
LiveSync folder and the vault-git-sync work tree. Agents use the
`obsidian-vault-reorg` skill. See [docs/VAULT_REORG.md](../../docs/VAULT_REORG.md).

## Agent host (shared base for T3 Code / Paseo)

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
         livesync livesync-setup livesync-settings livesync-uninstall livesync-update \
         vault-git-backup \
         t3-setup t3-health t3-pair t3-version t3-uninstall update-t3 \
         paseo-setup paseo-pair paseo-hub paseo-version paseo-uninstall update-paseo; do
  install -Dm755 "dot_local/bin/executable_$f" "$HOME/.local/bin/$f"
done
install -Dm644 dot_local/share/agent-host/mise-agents.toml ~/.local/share/agent-host/mise-agents.toml
# only with --livesync (units, pin.env, settings.base.json, vault-gitignore, runtime/):
mkdir -p ~/.local/share/livesync-cli && cp -R dot_local/share/livesync-cli/. ~/.local/share/livesync-cli/

agent-host-setup [--paseo] [--vendor] [--livesync noxys,jsoyer]   # mise + agents + ~/.bashrc + rtk hooks (+ LiveSync vaults)
#   then ONE server:
t3-setup --host 127.0.0.1 --port 3773 --update-at 04:30   # + tailscale serve
sudo ~/.local/bin/paseo-setup --user "$USER"              # then paseo daemon set-password
#   updates (full path: sudo's secure_path skips ~/.local/bin):
sudo ~/.local/bin/agents-update --install-timer --at 05:00 --user "$USER" \
     [--restart-on paseo=paseo.service]
#   alerts (Telegram) — two files, two readers:
sudo agent-alert --configure --system   # /etc/agent-alert.conf: root units (paseo-health)
agent-alert --configure                 # ~/.config: user units (agents-update, t3-health)
agent-alert --test
agent-host-setup --check
```

| Step | Why |
|------|-----|
| one mise template | the same exact versions everywhere; `agents-update` bumps, smoke-tests and rolls back per host |
| one channel per CLI | claude, copilot, codex, grok, pi, omp, agy and muse belong to `install-ai` (`install-ai --list-owned`), never to mise. `agent-host-setup` runs `install-ai`, then removes an old mise copy and its pin only once the native binary answers `--version`; if the native install failed the mise copy stays, the script exits non-zero and names `install-ai --only <cli>`. Re-running is safe |
| merge, never overwrite | re-running `agent-host-setup` adds tools new to the template, keeps every existing pin |
| `~/.bashrc` block | shims + `MISE_*_DIR` for login shells; units get the same values from their own drop-ins |
| `--vendor` | grok / agy have no package feed: their official installers (`curl … | bash`) |
| rtk hooks | one `rtk init -g` per installed agent; grok and devin have none |
| two alert configs | `/etc/agent-alert.conf` is root-only (0600); `agents-update` and the T3 units run as the user and read `~/.config/agent-alert.conf` |

Current layout (the Proxmox host, 2026-11): only the primary runs all the time.

| CT | Server | Role | Boot |
|----|--------|------|------|
| 211 `paseo` | Paseo | primary, always on | `onboot=1`, `startup order=1` |
| 210 `t3code` | T3 Code | second choice; may run next to Paseo | `onboot=0`, `pct start 210` when needed |
| 205 `orcadev` | none (Orca retired 2026-12-02) | spare | `onboot=0`; Orca removed by `retire-agent-stacks` |

A CT started after weeks off catches up by itself: the update timers are
`Persistent=true`, and the 04:20 host snapshots run whether the CT is up or not.

- **Moving a host** (e.g. stopping one CT for another): copy the agents' login
  dirs (`~/.claude`, `~/.claude.json`, `~/.codex`, `~/.pi`, `~/.omp`,
  `~/.config/opencode`, `~/.local/share/opencode`, `~/.gemini`, `~/.grok`,
  `~/.config/antigravity`, `~/.vibe`) and,
  for T3, `~/.t3/userdata` (paired devices + threads). Never into git.
- **Snapshots are not backups.** `pct-snapshot` keeps them on the same thin
  pool as the CT; a disk loss takes both. Back the CTs up to another device
  (vzdump job to a NAS / PBS) for that.

## Paseo server (headless)

`paseo-setup` turns a Linux box into an always-on [Paseo](https://paseo.sh)
server reachable over Tailscale only, on the same model as the former Orca server.
Install the CLI per user as an npm global first (`agent-host-setup --paseo`, i.e. `npm install -g @getpaseo/cli@latest`), then, as root:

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
| `agents.providers` | ACP entries for agents Paseo has no built-in for, when installed: `gemini --acp`, `grok agent stdio`, `devin acp`; `omp` enabled (off by default), `muse` disabled when absent. Missing keys only: edits are kept |
| `/usr/local/bin/paseo-setup` | copy of the script: sudo's `secure_path` skips `~/.local/bin` (`sudo paseo-setup: command not found`) |

- **Password first.** The unit is not started until `paseo daemon set-password`
  has stored a bcrypt hash (or `--allow-no-password`). It protects the API and
  the web UI. Revoking a single device is not documented by Paseo: rotate the
  password to cut every client.
- **Web UI kept on**, at `http://<host>.<tailnet>.ts.net:6767`: the firewall and
  the password protect it.
- **Alerts.** The health script routes through `agent-alert` (installed to
  `/usr/local/bin` by `paseo-setup`): configure with
  `sudo agent-alert --configure --system`; the legacy `/etc/orca-alert.conf` is
  no longer read. `agents-update` runs as the user and cannot read that root-only
  file: also run `agent-alert --configure` (user file), then `agent-alert --test`.
- **Helpers.** `paseo-pair` (wraps `paseo daemon pair`, interactive, run as the
  service user, never logs a link), `paseo-version` (installed / requested /
  latest), `update-paseo` (thin wrapper over `agents-update` with the restart hook
  set, then an `/api/health` check; no rollback logic of its own),
  `paseo-uninstall [-y] [--purge]` (runs `sudo paseo-setup --uninstall`;
  `--purge` also drops `~/.paseo`; the mise package is yours to remove).
- **Hub link.** `agentctl hub paseo [status|connect|disconnect]` (= `paseo-hub`).
  `connect` is idempotent (a daemon already on that hub is left alone) and refuses
  a different hub until `disconnect`. The hub URL is never in this public repo:
  pass it, export `PASEO_HUB_URL`, or set `paseo_hub_url` under `[data]` in the
  machine's local `~/.config/chezmoi/chezmoi.toml`. A URL passed once is saved
  (`~/.config/paseo-hub/url`, 0600) after a successful connect. Credentials: an earlier
  `paseo hub login <url>` (browser), `PASEO_HUB_API_KEY`, or
  `--api-key-ref op://...` read with `secret-read`; never `--api-key` in argv.
  Default permission `hub.execute` (`--permission` to change). `agentsvc status
  paseo` shows a `hub` row.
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
  installed agent (hooks are per agent, T3/Paseo need nothing): plain
  (Claude) or `--opencode`, `--codex`, `--gemini`, `--copilot`,
  `--agent antigravity|pi|omp|vibe` (with `--auto-patch
  --no-trust-filters`, except `--codex` which takes neither). Grok and Devin
  have no rtk integration. Restart the server afterwards.
- Same lessons as the former Orca server: explicit PATH (mise shims, `~/.local/bin`,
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
  Paseo needs no mise config (it is an `npm -g` install); `node = "lts"` must
  still come from mise or the system. On a
  Raspberry Pi, also `Nice=19` + `IOSchedulingClass=idle`: a heavy `npm install`
  once rebooted one through the hardware watchdog.
- **Paseo Desktop next to the service** (Linux rpm/AppImage): the app manages a
  bundled daemon by default, on the same `~/.paseo`. Write
  `~/.config/Paseo/desktop-settings.json` before its first start with
  `"daemon": {"manageBuiltInDaemon": false}` (and `"updates": {"mode": "notify"}`
  if the system package manager owns it), then add `localhost:6767` as a host:
  the app uses the service's daemon instead of starting its own.

## Proxmox host helpers

Run as root on the Proxmox VE host. Both refuse to run where `pct`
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

Rotating snapshots taken just before a guest's unattended updates (e.g. 04:20,
then `update-t3` 04:30 and `agents-update` 05:00). Containers and VMs (`qm`)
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

## Script Catalog

Entries below complete the `### <name>` catalog for scripts not already headed individually above (see the sections above for detailed usage and workflows).

### agent-alert

Backend-agnostic push alert sender (Telegram) for agent stacks, `agents-update`, and `chezmoi-autoupdate` (`--configure`, `--test`, `--strict`).

### agent-host-setup

Idempotent installer for the shared headless agent CLI mise set (`mise-agents.toml`) and `install-ai` handoff on T3 Code or Paseo hosts.

### agentctl

Unified lifecycle entry point (`install`, `configure`, `connect`, `hub`, `pair`, `status`, `update`, `uninstall`, `purge`) for hosted agent tools (`t3`, `paseo`, `moshi`, `herdr`, `rex`).

### agentsvc

Service-level entry point for self-hosted agent stacks (`moshi`, `herdr`, `rex`, `t3`, `paseo`, `livesync`).

### apkw

Native `apk` wrapper that tracks successful package changes in this machine's package layer via `package_layers.py`.

### aptw

Native `apt` wrapper that tracks package layers and machine-local manifest sync via `package_layers.py`.

### brew-deprecated

List deprecated or disabled installed Homebrew formulae and casks.

### brew-usage

Estimate last usage of installed Homebrew formulae (Cellar binary atime) and casks (Spotlight `kMDItemLastUsedDate` / atime).

### breww

Smart Homebrew wrapper that updates the per-hostname `Brewfile_<hostname>` overlay (`installed - base - blacklist`) and syncs changes to Git without overwriting shared base Brewfiles.

### chezmoi-autoupdate

Scheduled auto-heal, `chezmoi update`, status JSON writer (`~/.cache/chezmoi-autoupdate/status.json`), and error-only desktop/`agent-alert` notifier.

### chezmoi_history_recovery.py

Checks the upstream history epoch, prepares a fresh clone when a verified
rewrite requires it, and records the applied epoch after a successful update.
Used by `chezmoi-autoupdate` on Unix and by its Windows scheduled task.

### chezmoi-state-backup

Back up chezmoi state and age key into an age-encrypted archive (`--restore FILE` supported).

### chezmoi-validate

Post-apply validation check run by `chezmoi-autoupdate`; exits 0 on pass and non-zero with details on failure.

### cmaudit

Audit shell alias files (`~/.zsh/10-aliases.zsh`, `~/.bash/10-aliases.bash`) and report missing referenced commands.

### cmaudit-packages

Find installed Homebrew packages unused for 30+ days (`--days N`).

### cmbench

Benchmark interactive shell startup times across shells.

### cmhealth

Comprehensive chezmoi environment health check (`--quiet`).

### cminventory

Display local chezmoi auto-update status from `~/.cache/chezmoi-autoupdate/status.json`.

### cmreload

Reload shell configurations and running tmux sessions.

### cmrollback

Interactively roll back the chezmoi source repository to a previous commit.

### cmwho

Show who made the last push to the chezmoi source repository (`git log -1`).

### config-search

FZF-powered search across configuration files in `$XDG_CONFIG_HOME` (`~/.config`).

### connect-enroll

Interactively provision fleet hosts with per-host 1Password Connect tokens (`op connect token create` piped to `secret-read --install-token connect`) and `op_connect_host` in `chezmoi.toml`.

### cursor-uninstall

Remove retired `cursor-agent` and `cursor-worker` units, binaries, and store (preserving Cursor IDE and config unless `--purge`).

### dnfw

Native `dnf` wrapper that tracks package layers and machine-local manifest sync via `package_layers.py`.

### dotfiles-generated-config

Atomically generate SSH configuration, shell secrets, and `agent-alert` config from 1Password without losing previous files on failure.

### flatpakw

Native `flatpak` wrapper that tracks package layers and machine-local manifest sync via `package_layers.py`.

### fleet

Wrapper for the fleet-updates system (`ping`, `check`, `up`, `reboot`, `report`, `packages`, `hold`/`unhold`, `pin-keys`, `package-send`/`package-receive`).

### fleet-pikvm-up

Scheduled, unattended `fleet up -l kind=pikvm` (run by the opt-in `fleet-pikvm-up.timer`, Saturday night). Same lock, hold and Telegram summary as `fleet up`; sends an `agent-alert` (category `fleet`) when the run fails or does not start. See `docs/FLEET.md`, section Scheduled PiKVM updates.

### happy-uninstall

Remove retired Happy Agent from the machine while keeping shared `agent-alert` files and preserving user data unless `--purge`.

### herdr-setup

Idempotently install herdr (Homebrew on macOS, official installer on Linux) and enable its Linux daily update timer.

### herdr-uninstall

Stop the auto-daemonized herdr server and remove its binary (and Homebrew formula on macOS).

### install-ai

Idempotently install the seven mandatory AI CLIs (`claude`, `copilot-cli`, `codex`, `grok`, `pi`, `omp`, `agy`) using each tool's official channel.

`muse` (Meta Muse Code) is owned but opt-in: only `install-ai --only muse` installs it (a plain run never does). macOS: `brew install --cask muse-code`. Linux: the installer from `https://dev.meta.ai/install.sh` is downloaded to a private temp file, then run with `MUSE_NO_MODIFY_PATH=1` and `MUSE_INSTALL_DIR=$HOME/.local/bin`. The launcher self-updates (`agents-update` has no muse entry); sign-in is manual (run `muse` once).

### install-docker

Idempotently install the platform-appropriate container engine (Colima on macOS, Docker Engine on Debian/Ubuntu/RPi, Docker on Arch/OmArchy, Podman on Fedora).

### livesync

Instance-aware, lock-protected wrapper around the Self-hosted LiveSync CLI payload that blocks destructive commands and confines writes.

### livesync-settings

Generate (`render --from-op` / `--from-stdin`), check, and migrate per-vault LiveSync CLI `settings.json` (`0600`).

### livesync-setup

Per-vault instance installer (`--mode cli|daemon`, `--check`, `--reset-partial`) for the Self-hosted LiveSync CLI.

### livesync-uninstall

Remove a LiveSync CLI vault instance (or whole host via `--all`) and write opt-out markers without touching the vault directory.

### livesync-update

Build the pinned `livesync-cli` release from `pin.env`, test it, and atomically switch `current` (or push to receivers).

### masw

`mas` wrapper that keeps per-host `Brewfile_<hostname>` overlay `mas` entries in sync without modifying base Brewfiles.

### mcp-add

Register a tailnet Streamable HTTP + Bearer MCP server across every AI agent config in `$HOME`, using `MCP_<NAME>_TOKEN` env refs (or literal key for Cursor).

### mcp-health

Check MCP server health across configured environment variables and HTTP endpoints.

### mise-java-macos-link

Expose mise-installed JDKs to macOS by maintaining `mise-*.jdk` symlinks in `/Library/Java/JavaVirtualMachines`.

### moshi-hook-launch

Resolve the `moshi-hook` binary location on macOS (Apple Silicon, Intel, or `~/.local/bin`) and run `serve` for launchd.

### moshi-uninstall

Remove Moshi services, binaries, hooks, brew package/tap, and unit/plist files (keeping config/state unless `--purge`).

### nuke

Interactive factory-reset kill switch for dotfiles, Homebrew, caches, and home directory (rendered from `executable_nuke.tmpl`, requires typing `NUKE`).

### obsidian-update

Nightly updater for the Obsidian CLI (`obsidian-headless`, `ob`) via mise or npm and global `obsidianmd/obsidian-skills`.

### orca-uninstall

Remove retired Orca components from the machine while keeping shared `agent-alert` config and user config unless `--purge`.

### ostreew

Native `rpm-ostree` wrapper that tracks package layers and machine-local manifest sync via `package_layers.py`.

### package-plan

Inspect layered package selections and previews without installing anything (Windows PowerShell wrapper: `package-plan.ps1`).

### pacmanw

Native `pacman` wrapper that tracks package layers and machine-local manifest sync via `package_layers.py`.

### paseo-ct-new

Create a Paseo container (Proxmox LXC) end to end from any tailnet machine: `pct create`, day 0
(`pct-bootstrap`), a one-time Tailscale key, day 1 (`scripts/bootstrap-paseo-ct.sh`). Runs locally when
`pct` exists, else over SSH (`--pve <host>`). Idempotent by name; the key travels on stdin only.
Migrated to `jsoyer/homelab` (`paseo/bin/paseo-ct-new`, `paseo/ct-bootstrap.md`, HLAB-7).

```bash
paseo-ct-new paseo-claude-1 --flavor claude --pve pve1 --ssh-key ~/.ssh/id_ed25519.pub [--dry-run]
paseo-ct-new paseo-claude-1 --flavor claude --pve pve1 --store-password [--purge-password-copy]   # admin 1Password session only
```

### paseo-hub

Link, inspect, or disconnect this machine's Paseo daemon from a Paseo Hub (`status`, `connect`, `disconnect`).

### paseo-pair

Interactive pass-through to `paseo daemon pair` (`--relay` supported) run as the Paseo service user.

### paseo-setup

Idempotently configure a Linux host as an always-on, tailnet-only Paseo server (`config.json`, `paseo-firewall.service`, `paseo.service`, `paseo-health.timer`).

### paseo-uninstall

Remove Paseo systemd units, nftables firewall guard, and `/usr/local/sbin/paseo-health` on Linux (or note macOS cask), optionally purging `~/.paseo`.

### paseo-version

Read-only display of the installed Paseo CLI version, its install origin (npm -g or legacy mise), and latest published `@getpaseo/cli`.

### pkgw

Native FreeBSD `pkg` wrapper that tracks successful package changes in this machine's layer via `package_layers.py`.

### proxmox-mcp-add

Thin wrapper around `mcp-add` that registers the tailnet `proxmox` MCP server across all AI agent configs in `$HOME`.

### retire-agent-stacks

Remove retired `cursor-agent`/`cursor-worker`, Orca, and Happy artifacts from Linux and macOS hosts (run on apply via `run_onchange_after_20-retire-agent-stacks`).

### scoopw

Unix launcher for `scoopw.ps1`, the Scoop wrapper that tracks changes in the machine's layer.

### secret-age

Check the age of SSH keys, age keys, and tokens and warn when older than threshold (`--days N`, default 90).

### secret-read

Single 1Password read entry point for automation (`connect`, `cloud`, or `auto` backends), refusing the admin vault and never printing values to argv/journal.

### snapw

Native `snap` wrapper that tracks package layers and machine-local manifest sync via `package_layers.py`.

### sysup

Unified system updater (OS packages, Flatpak, Homebrew, OMZ, AI CLIs, mise, herdr) ending with `sysup-os-check` (`--reboot` optional).

### sysup-os-check

Notify-only check for a newer OS major/feature release called at the end of `sysup`; never installs or prompts (Windows counterpart: `sysup-os-check.ps1`).

### t3-connect

Enable or inspect (`--status`, `--unlink`) the upstream T3 Connect link (`t3 up --connect`) for a T3 Code host.

### t3-health

Watch user-scope `t3code.service`, `t3 status`, listening port, and restart deltas, pushing failures via `agent-alert`.

### t3-install

Install only the upstream T3 Code CLI in `~/.local/bin` without creating the service or linking T3 Connect (`--dry-run` supported).

### t3-pair

Interactive pass-through to `t3 pair` (`--tailscale`, `--status`) for pairing clients with the local T3 Code server.

### t3-setup

Configure T3 Code as a headless systemd user service (`~/.t3/service.env`, linger, `t3-health.timer`, `zz-user-path.conf`, OpenCode v2 binary path).

### t3-uninstall

Remove T3 Code monitoring/updater units, `t3 service uninstall`, and `t3 uninstall` on Linux (keeping `~/.t3` unless `--purge`).

### t3-version

Read-only display of the installed T3 Code version, running service version, and whether a restart is pending.

### tldoctor

Read-only health check for the local TeX Live installation.

### update-moshi

Update `moshi-hook` (`moshi-hook update` or `brew upgrade`), verify it responds, restart the service on version change, and roll back on failure.

### update-paseo

Thin wrapper over `agents-update` that adds `--restart-on paseo=paseo.service` for manual Paseo CLI updates.

### update-t3

Update T3 Code via `t3 update --yes`, restart `t3code.service` if the version changed, and smoke-test with `t3-health`.

### vault-git-backup

Commit-only GitHub backup of a LiveSync vault (`init`, `run`, `--install-timer`, `--readonly-clone`) that never writes to the vault directory.

### vault-reorg

Safely reorganize a Git-tracked Obsidian vault on a branch (`start`, `mv`, `check`, `status`, `abort`, `finish`), rewriting broken links on `mv`.

### yayw

Native `yay` (AUR) wrapper that tracks package layers and machine-local manifest sync via `package_layers.py`.

### zsh-profiler

Measure per-file startup time for zsh configuration files.

## Related Documentation

- [RUNBOOK.md](../../docs/RUNBOOK.md#script-reference) — Script reference
- [ARCHITECTURE.md](../../docs/ARCHITECTURE.md#package-management) — Package management system
- [ONBOARDING.md](../../docs/ONBOARDING.md#working-with-ai-agents-and-skills) — Adding custom agents and skills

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
