# Operational Runbook

Day-to-day operations, troubleshooting, and disaster recovery for the chezmoi dotfiles system.

## Daily Operations

### Sync all machines

On a secondary machine, pull latest changes and apply:

```bash
cu    # chezmoi update -v (git pull + apply)
```

On the master machine, apply after editing configs:

```bash
ca    # chezmoi apply -v
```

Full update (dotfiles + packages):

```bash
cup   # chezmoi update + brew upgrade/apt upgrade/dnf upgrade
```

### Edit and re-sync a config

```bash
vim ~/.config/starship/starship-desktop.toml          # edit locally
chezmoi re-add ~/.config/starship/starship-desktop.toml  # update source tree; commit explicitly unless CHEZMOI_AUTO_GIT=1
```

### Check for drift

```bash
chezmoi diff      # show pending changes
chezmoi verify    # validate all managed files match
chezmoi doctor    # full health check
```

## Common Tasks

### Install a new package

Just use your package manager normally -- aliases intercept and track the manifest:

```bash
brew install ripgrep   # macOS/Linux: breww handles Brewfile sync
apt install ripgrep    # Debian/Ubuntu: aptw handles Aptfile sync
dnf install ripgrep    # Fedora: dnfw handles Dnffile sync
```

### Add a new dotfile

```bash
chezmoi add ~/.config/tool/config.toml
# Commit explicitly; broad chezmoi Git automation is opt-in via CHEZMOI_AUTO_GIT=1
```

### Convert a file to a template

```bash
cd ~/.local/share/chezmoi
mv dot_config/tool/config.toml dot_config/tool/config.toml.tmpl
# Edit to add template logic, then:
chezmoi execute-template < dot_config/tool/config.toml.tmpl  # test
chezmoi diff  # verify
chezmoi apply -v
```

### Re-run a run_once script

chezmoi tracks `run_once_` scripts by content hash. To re-run one:

```bash
chezmoi state delete-bucket --bucket=scriptState
chezmoi apply -v
```

This re-runs **all** `run_once_` scripts. To be more selective, modify the script content (e.g., add a comment) so its hash changes.

### Update Claude Code agents from upstream

```bash
update-claude-agents            # pulls from VoltAgent + msitarzewski
update-claude-agents --dry-run  # preview only
```

### Update skills from upstream

```bash
update-claude-skills            # pulls from skill sources
update-claude-skills --dry-run  # preview only
```

### Add a new MCP server

Edit `dot_claude/private_settings.json` (vendored Claude Workflow System), add the server config under `mcpServers`, then:

```bash
chezmoi apply ~/.claude/settings.json
sync-mcp-servers  # propagate to OpenCode config
```

### RTK hook health check

The native `rtk hook claude` command, wired as a PreToolUse block in `dot_claude/private_settings.json`,
ensures every Bash command flows through RTK automatically. rtk >= 0.43 provides the hook natively
(the legacy vendored `rtk-rewrite.sh` script was retired). If the wiring is lost, re-run:

```bash
rtk init --global        # re-registers `rtk hook claude` in ~/.claude/settings.json
chezmoi re-add ~/.claude/settings.json
```

Then restart Claude Code to pick up the hook (verify with `jq '.hooks.PreToolUse[] | select(.hooks[].command | contains("rtk"))' ~/.claude/settings.json`).

### Refresh Claude workflow after pulling upstream

```bash
aictx apply --auto --yes   # relink agents/skills + apply profile overrides
sync-mcp-servers           # render ~/.config/opencode/opencode.json from chezmoi
chezmoi apply ~/.claude    # ensure the vendored snapshot is on disk
```

### Force-refresh external dependencies

Oh-My-Zsh, zsh plugins, and TPM auto-refresh weekly. To force:

```bash
chezmoi update --apply=false  # pull git changes
rm -rf ~/.oh-my-zsh            # remove cached clone
chezmoi apply -v               # re-clone
```

## Troubleshooting

### `chezmoi apply` hangs

**Cause**: 1Password CLI (`op`) timeout during template evaluation.

**Fix**: Apply specific paths instead of everything:

```bash
chezmoi apply ~/.config/sketchybar ~/.config/aerospace
chezmoi apply ~/.claude/settings.json
```

### Template error on apply

**Diagnose**:

```bash
chezmoi execute-template < dot_config/tool/config.toml.tmpl
```

**Common causes**:
- Missing closing `{{ end }}`
- Referencing undefined template data
- 1Password item not found (check `op item get <id>`)

### Wrong profile detected

**Check**:

```bash
chezmoi data | grep machine_profile
```

**Fix**: Edit `~/.config/chezmoi/chezmoi.toml` and set `machine_profile` manually, then `chezmoi apply -v`.

### Brew bundle fails

**Common causes**:
- Missing cask tap: `brew tap homebrew/cask`
- Rosetta not installed (Apple Silicon): `softwareupdate --install-rosetta`
- Stale formula: `brew update` then retry

### Skill symlinks broken

**Symptom**: `~/.claude/skills/` or other AI CLI skill directories have dangling symlinks (on hosts with `install_aictx = true`).

**Fix**: Refresh the `~/.aictx/` archive external (if needed) and re-run `aictx apply`:

```bash
chezmoi apply -v
aictx apply --yes
```

### SSH config not generated

**Cause**: 1Password desktop app not running or not authenticated.

**macOS**: Open 1Password, authenticate, then:

```bash
chezmoi apply ~/.ssh/config
```

**Linux**: A minimal config is generated automatically. For full config, install 1Password CLI and authenticate.

### Auto-update fails with SSH "Permission denied" on headless machines

**Cause**: No SSH key for GitHub on this machine (common on RPi/servers).

The auto-update script auto-heals this by switching the git remote from SSH to HTTPS. HTTPS works without auth for public repos. After the next run, the status should turn green.

**Manual fix** (if auto-heal hasn't run yet):
```bash
cd ~/.local/share/chezmoi
git remote set-url origin https://github.com/jsoyer/dotfiles.git
chezmoi-autoupdate
```

**To set up SSH properly instead** (optional, enables push from this machine):
```bash
ssh-keygen -t ed25519 -C "$(hostname)" -f ~/.ssh/id_ed25519 -N ""
ssh-keyscan github.com >> ~/.ssh/known_hosts
cat ~/.ssh/id_ed25519.pub
# Add the public key to GitHub: Settings → SSH and GPG keys → New SSH key
# Then switch back to SSH:
cd ~/.local/share/chezmoi
git remote set-url origin git@github.com:jsoyer/dotfiles.git
```

### Git conflicts on secondary machine

```bash
cd ~/.local/share/chezmoi
git stash             # save local changes
git pull --rebase     # pull latest
git stash pop         # restore local changes (resolve conflicts if any)
chezmoi apply -v
```

### Chezmoi doctor warnings

Run `chezmoi doctor` and check each warning:

| Warning | Fix |
|---------|-----|
| `age` not found | `brew install age` |
| `op` not found | Install 1Password CLI |
| source dir not a git repo | `cd ~/.local/share/chezmoi && git init` |
| config file not found | `chezmoi init jsoyer` |

## Disaster Recovery

### Fresh machine from scratch

One command:

```bash
# macOS / Linux
curl -sL https://raw.githubusercontent.com/jsoyer/dotfiles/main/scripts/bootstrap.sh | bash

# Windows
irm https://raw.githubusercontent.com/jsoyer/dotfiles/main/scripts/bootstrap.ps1 | iex
```

### Restore from existing GitHub repo

```bash
chezmoi init --apply jsoyer
```

### Partial recovery (apply only shell configs)

```bash
chezmoi apply ~/.zshrc ~/.zsh/ ~/.bashrc ~/.bash/
```

### Partial recovery (only a specific tool)

```bash
chezmoi apply ~/.config/starship/starship-desktop.toml
chezmoi apply ~/.config/tmux/
```

### Rollback a bad change

```bash
cd ~/.local/share/chezmoi
git log --oneline -10          # find the commit to revert
git revert <commit-sha>        # create a revert commit
chezmoi apply -v               # apply the rollback
```

### Lost age encryption key

1. Generate a new age identity:

```bash
age-keygen -o ~/.config/chezmoi/key.txt
```

2. Update the public key in 1Password (or `.chezmoi.toml`).

3. Re-encrypt all encrypted files:

```bash
chezmoi re-add --encrypt <each encrypted file>
```

## Maintenance Calendar

| Frequency | Task | Command |
|-----------|------|---------|
| **Weekly** | External deps auto-refresh | Automatic (168h interval) |
| **Monthly** | Full sync on all machines | `cup` on each machine |
| **Monthly** | Health check | `chezmoi doctor` |
| **Quarterly** | Audit Brewfiles for unused packages | Review `Brewfile_*` manually |
| **Quarterly** | Update agent sources | `update-claude-agents` |
| **Quarterly** | Review skill inventory | `update-claude-skills` |

## Script Reference

### Lifecycle Scripts (`.chezmoiscripts/`)

See [CHEZMOISCRIPTS.md](CHEZMOISCRIPTS.md) for the complete reference across stages (`01-setup`, `02-install`, `03-configure`, `04-update`, `99-retry`).

### Key Utility Scripts (`~/.local/bin/`)

See [dot_local/bin/README.md](../dot_local/bin/README.md) for the full catalog of all utility scripts. Highlights:

| Script | Purpose | Usage |
|--------|---------|-------|
| `breww`, `aptw`, `dnfw`, `pacmanw`, `yayw`, `ostreew`, `scoopw`, `apkw`, `pkgw`, `flatpakw`, `masw` | Package manager wrappers tracking host manifests | `brew install foo` (aliased) |
| `sysup` / `cmupgrade` | Unified system updater (`cmupgrade` wraps `sysup`) | `sysup [--reboot]` / `cmupgrade [--dry-run]` |
| `install-ai` / `update-ai` | Official installers/updaters for `claude`, `copilot`, `codex`, `grok`, `pi`, `omp`, `agy` | `install-ai [--status\|--list-owned]` |
| `livesync` / `livesync-setup` / `livesync-update` / `livesync-settings` | Self-hosted LiveSync CLI wrapper, setup, builder, and settings | `livesync [--instance N] status\|sync` |
| `fleet` | Tailnet fleet orchestrator (`ping`, `check`, `up`, `reboot`, `packages`, `bootstrap`) | `fleet check` / `fleet up` |
| `mcp-add` / `proxmox-mcp-add` | Register tailnet MCP servers (`MCP_<NAME>_TOKEN` env refs) | `mcp-add [--check]` |
| `dotfiles-generated-config` | Atomic SSH, shell secrets, and `agent-alert` generator | `dotfiles-generated-config ssh [--if-changed]\|secrets\|alert` |
| `agent-alert` | Telegram-only remote alerts with classified logging | `agent-alert --test` |
| `chezmoi-autoupdate` | Central auto-update + auto-heal daemon | `chezmoi-autoupdate [--dry-run] [--rollback]` |
| `cmhealth` / `cmstatus` / `cmlog` / `cmrollback` / `cminventory` | Health, auto-update status, logs, rollback | `cmhealth` |

---

## Auto-Update System Troubleshooting

### Check Timer Status

**Linux (systemd):**
```bash
# View timer
systemctl --user list-timers chezmoi-autoupdate.timer

# View service status
systemctl --user status chezmoi-autoupdate.service

# View logs (last 50 lines, follow in real-time)
journalctl --user -u chezmoi-autoupdate -n 50 -f

# Check timer enabled
systemctl --user is-enabled chezmoi-autoupdate.timer
```

**macOS (launchd):**
```bash
# View agent
launchctl list | grep chezmoi

# Check if running
launchctl list com.jsoyer.chezmoi-autoupdate

# View logs
log stream --predicate 'process == "chezmoi-autoupdate"'

# Manually trigger
launchctl start com.jsoyer.chezmoi-autoupdate
```

**Windows (Task Scheduler):**
```powershell
# View task
Get-ScheduledTask -TaskName "ChezmoidAutoupdate" | fl

# View recent runs
Get-ScheduledTaskInfo -TaskName "ChezmoidAutoupdate"

# Manually trigger
Start-ScheduledTask -TaskName "ChezmoidAutoupdate"
```

### View Auto-Update Status

```bash
# Last run status (JSON)
cmstatus

# Full execution log
cmlog

# Human-readable health check
cmhealth

# Recent changes
cmchangelog
```

### Disable Auto-Update

**Temporarily** (until next system reboot):
```bash
# Linux
systemctl --user stop chezmoi-autoupdate.timer

# macOS
launchctl stop com.jsoyer.chezmoi-autoupdate
```

**Permanently**:
```bash
# Linux
systemctl --user disable chezmoi-autoupdate.timer

# macOS
launchctl unload ~/Library/LaunchAgents/com.jsoyer.chezmoi-autoupdate.plist

# Windows (in PowerShell as admin)
Disable-ScheduledTask -TaskName "ChezmoidAutoupdate"
```

### Force Manual Update

```bash
# Run once immediately
chezmoi-autoupdate

# Preview what would happen
chezmoi-autoupdate --dry-run

# Force rollback to previous commit
chezmoi-autoupdate --rollback
```

### Debug Notification Failures

**Remote alerts are Telegram-only via `agent-alert`** (no `ntfy`; failures are classified and logged via `alert result=ok|fail backend=<name> reason=<class>`, never silently discarded):
```bash
agent-alert --test                          # reports backend + config file, exits 1 on failure
dotfiles-generated-config alert             # regenerate ~/.config/agent-alert.conf from 1Password
agent-alert --configure                     # hosts without op (root: sudo agent-alert --configure --system)
```

`chezmoi-autoupdate` sends one message per error signature and per 24 h to the
`chezmoi` topic (`agent-alert --category chezmoi`); a successful run resets the
limiter (`~/.cache/chezmoi-autoupdate/last-alert`). There is no success heartbeat.

**Test notification manually:**
```bash
# Test desktop notification
notify-send "Test" "This is a test notification"

# Test the remote alert path (Telegram)
agent-alert --category chezmoi --test
```

### LiveSync CLI Diagnostics (`livesync status`, `--reset-partial`)

Inspect a Self-hosted LiveSync CLI instance without touching the database or taking a lock:
```bash
livesync --instance <name> status
# Prints: instance=, mode=, unit=, last_exit=, last_alert=,
#         state_log=~/.local/state/livesync-cli/<name>.log, journal=ok|empty
```
If an initial daemon bootstrap sync was interrupted (marker `~/.local/state/livesync-cli/<name>.bootstrap-partial`), recover cleanly before retrying setup:
```bash
livesync-setup --reset-partial <name> [--dry-run]
livesync-setup --instance <name> --mode daemon
```

A daemon can stall silently (process alive, 0% CPU, no incoming changes, no log). `livesync-mirror@.service` therefore carries `RuntimeMaxSec=6h`: systemd stops the daemon every 6 hours (`SERVICE_RESULT=timeout`) and `Restart=on-failure` starts it again, which re-runs the startup replication (about 4-5 minutes on a Raspberry Pi; the 5 min `StartLimitIntervalSec` window is not affected). `livesync --alert-on-exit` logs this stop in `~/.local/state/livesync-cli/<name>.log` but sends no agent-alert; a stop timeout ended by SIGKILL and any other failure still alert. Alternative, not the default: `LIVESYNC_INTERVAL=<seconds>` in `instance.env` makes the daemon poll instead of using the CouchDB `_changes` feed.

### Rollback a Bad Update

```bash
# Interactive: choose from last 5 commits
cmrollback

# Or manually:
cd ~/.local/share/chezmoi
git log --oneline -5          # find commit to revert
git reset --hard <commit>     # go back to that state
chezmoi apply -v              # re-apply configuration
```

### Auto-Heal Not Working

**Check git status:**
```bash
cd ~/.local/share/chezmoi
git status                     # should be clean
git log -1 --oneline          # should be recent
```

**Manually trigger auto-heal:**
```bash
chezmoi-autoupdate --dry-run  # preview what would be fixed
chezmoi-autoupdate            # actually fix it
```

**Common auto-heal issues:**
- **Merge conflicts**: Auto-resolved via `rebase --abort` + `reset --hard origin/main`
- **Stale brew locks**: Removed if > 30 minutes old
- **SSH permissions**: Fixed to 700 (dirs) / 600 (files)
- **Deprecated packages**: Auto-uninstalled if in `Brewfile_blacklist`
- **Missing TPM plugins**: Installed via `~/.tmux/plugins/tpm/bin/install_plugins`

### Test Validation

After update, auto-validation tests:
```bash
# Manually test what auto-update validates
zsh -i -c 'exit 0'           # Shell starts?
starship --version           # Prompt works?
tmux -c 'exit'               # Tmux launches?
```

If any fails, auto-update auto-rolls back with notification.

### Fleet Monitoring

Failures reach Telegram through `agent-alert` (no success heartbeat). Check
machines with:
```bash
cminventory                   # Show all machines' last update time
```
