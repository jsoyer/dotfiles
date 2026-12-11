# Onboarding Guide

This guide picks up where the [README Quick Start](../README.md#-quick-start) leaves off. It covers understanding, customizing, and extending the dotfiles system after your initial setup.

## Understanding Your Profile

Your `machine_profile` selects technical configuration. `package_profile` selects base, optional usage and this machine's package additions. See [Package layers](PACKAGE_LAYERS.md) for setup and migration.

```bash
# Check your current profile
chezmoi data | grep machine_profile

# Check all resolved template data
chezmoi data
```

To change your technical profile, edit `~/.config/chezmoi/chezmoi.toml` and update the `machine_profile` value, then re-apply:

```bash
chezmoi apply -v
```

### 1Password backend (`op_backend`)

`chezmoi init` asks which backend automation uses to read secrets (`auto`, `connect` or `cloud`; the default depends on the profile) and, when relevant, the Connect URL and whether to fall back to a read-only service account. Existing hosts do not re-run init: edit `[data]` in `~/.config/chezmoi/chezmoi.toml` and run `chezmoi apply -v`. Details, travel hosts and token installation: [SECRETS.md](SECRETS.md).

See [ARCHITECTURE.md Profile Detection](ARCHITECTURE.md#profile-detection) for the full decision tree.

For package scope, preview first and migrate existing machines with the commands
in [Package layers](PACKAGE_LAYERS.md#migrate-an-existing-machine). Fresh machines
default to `base`; existing ones retain `legacy` until migrated. A package scope
change does not remove installed software.

## Adding a New Tool Configuration

**Step 1: Configure the tool locally**

```bash
mkdir -p ~/.config/newtool
vim ~/.config/newtool/config.toml
```

**Step 2: Test that it works**

Make sure the config is correct before adding it to chezmoi.

**Step 3: Add to chezmoi**

```bash
chezmoi add ~/.config/newtool/config.toml
```

This copies the file to `dot_config/newtool/config.toml` in the source directory. Commit explicitly unless you intentionally rendered chezmoi config with `CHEZMOI_AUTO_GIT=1`.

**Step 4: Make it a template (if needed)**

If the config needs platform-specific values or secrets:

```bash
# Rename to .tmpl in the source directory
cd ~/.local/share/chezmoi
mv dot_config/newtool/config.toml dot_config/newtool/config.toml.tmpl
```

Then add template logic:

```toml
# dot_config/newtool/config.toml.tmpl
[settings]
{{- if eq .chezmoi.os "darwin" }}
font = "JetBrainsMono Nerd Font"
{{- else }}
font = "JetBrains Mono NF"
{{- end }}
```

Test with:

```bash
chezmoi execute-template < dot_config/newtool/config.toml.tmpl
chezmoi diff
```

## Adding a Package

Use the wrapper scripts -- they install the package **and** update the tracked manifest automatically.

| Platform | Command | What happens |
|----------|---------|-------------|
| macOS | `brew install foo` | `breww` installs + updates `Brewfile_*` + pushes wrapper-owned manifest changes |
| Debian/Ubuntu | `apt install foo` | `aptw` installs + updates `Aptfile_*` + pushes wrapper-owned manifest changes |
| Fedora | `dnf install foo` | `dnfw` installs + updates `Dnffile_*` + pushes wrapper-owned manifest changes |
| Arch | `pacman -S foo` | `pacmanw` installs + updates `Pacfile_*` + pushes wrapper-owned manifest changes |
| Arch (AUR) | `yay -S foo` | `yayw` installs + updates `Pacfile_aur_*` + pushes wrapper-owned manifest changes |
| Windows | `scoop install foo` | `scoopw` installs + updates `Scoopfile.json` + pushes wrapper-owned manifest changes |

The wrapper aliases are set up in `~/.zsh/10-aliases.zsh`.

## Understanding Templates

### Key template functions

| Function | Example | Purpose |
|----------|---------|---------|
| `eq` | `{{ if eq .chezmoi.os "darwin" }}` | Equality check |
| `lookPath` | `{{ if lookPath "op" }}` | Check if binary exists in PATH |
| `env` | `{{ if env "TOOLBOX_PATH" }}` | Check environment variable |
| `stat` | `{{ if stat "/proc/device-tree/model" }}` | Check if file exists |
| `onepasswordRead` | `{{ onepasswordRead "op://vault/item/field" }}` | Read secret from 1Password |

### Testing and debugging

```bash
# Render a template without applying
chezmoi execute-template < file.tmpl

# Preview all pending changes
chezmoi diff

# Show the rendered version of a managed file
chezmoi cat ~/.config/tool/config.toml

# Validate all templates
chezmoi verify
```

### Available template data

```bash
# List all available data
chezmoi data

# Common variables:
# .chezmoi.os          -> "darwin", "linux", "windows", "freebsd"
# .chezmoi.arch        -> "amd64", "arm64"
# .chezmoi.hostname    -> machine hostname
# .chezmoi.homeDir     -> home directory path
# .machine_profile     -> resolved profile name
# .github_user         -> "jsoyer"
# .name / .email       -> user identity
# .xdgConfigDir        -> XDG config path
```

## Adding a New Platform Profile

1. **Add detection logic** in `.chezmoi.toml.tmpl`:

```go
{{- else if eq .chezmoi.osRelease.id "nixos" -}}nixos
```

2. **Add ignore rules** in `.chezmoiignore.tmpl` to exclude files that don't apply to the new profile.

3. **Create a package manifest** in `dot_private/`:

```bash
# e.g., for NixOS
touch dot_private/Nixfile_desktop
```

4. **Add install logic** in `.chezmoiscripts/02-install/` scripts (or create a new one).

5. **Add the profile to desktop/server lists** in existing scripts if applicable.

6. **Test**:

```bash
chezmoi apply --dry-run -v   # preview without applying
chezmoi diff                  # see what would change
chezmoi apply -v              # apply for real
```

## Working with AI Agents and Skills

### Adding a custom Claude Code agent

Create a markdown file in `dot_claude/agents/`:

```bash
vim ~/.local/share/chezmoi/dot_claude/agents/my-agent.md
```

The agent definition follows this pattern:

```markdown
---
model: sonnet
---

Description of the agent's role and capabilities.
When to use this agent.
What tools it has access to.
```

### Adding a skill

Shared skills live in the external repository [`jsoyer/aictx`](https://github.com/jsoyer/aictx), pulled opt-in to `~/.aictx/` as a pinned archive external (`v1.0.0`, SHA-256 `836121c6a0938e1a6bff6433b5aa7036c5742da5803c81140cc9cf55e48de27c` in `.chezmoiexternal.toml.tmpl`; `install_aictx = false` by default). Add a directory under `skills/` in `jsoyer/aictx`:

```bash
mkdir -p skills/my-skill
vim skills/my-skill/SKILL.md
```

Tag a release in `jsoyer/aictx`, bump the version tag and SHA-256 checksum in `.chezmoiexternal.toml.tmpl`, then apply dotfiles (with `install_aictx = true` in `chezmoi.toml`) to update `~/.aictx/` and refresh CLI symlinks:

```bash
chezmoi apply
```

> On hosts with `install_aictx = true`, `run_after_sync-aictx.sh` runs after `chezmoi apply` (`aictx apply` manages symlinks).

### Installing and updating AI CLIs (`install-ai` & `agent-host-setup`)

Seven AI CLIs are owned by `install-ai` (check with `install-ai --list-owned`:
`claude`, `copilot`, `codex`, `grok`, `pi`, `omp`, `agy`), installed via each
tool's official channel so they never conflict with Homebrew/mise duplicates
(`install-ai --status`, `install-ai --only <cli>`, upgraded by `update-ai` /
`sysup`). On headless Linux agent hosts, `agent-host-setup` installs the
separate mise toolset (`dot_local/share/agent-host/mise-agents.toml`: Node, Bun,
uv, OpenCode v1/v2, Cline, Obsidian Headless, Gemini CLI, Mistral Vibe, RTK,
plus optional `--paseo`), runs `install-ai`, and cleans up any legacy mise copies
of `install-ai`-owned CLIs (headless agent setup not verified on macOS/Windows).

### Updating agents from upstream

```bash
update-claude-agents            # pull latest from VoltAgent + msitarzewski
update-claude-agents --dry-run  # preview changes
update-claude-skills            # pull latest skills
```

## Working with Secrets

Shell secrets are generated by `dotfiles-generated-config secrets` from the
1Password `Private` vault item `Shell Secrets`. The generator reads the item
once, validates it, then updates `~/.zsh/secrets.zsh` and, when `~/.bash`
exists, `~/.bash/secrets.bash` as one recoverable operation. A failed read or
validation leaves the current files intact. To refresh manually after changing
the vault item, run:

```sh
dotfiles-generated-config secrets
```

SSH behavior differs by platform: Linux keeps the existing `~/.ssh/config` and
adds a chezmoi-owned `config.d/chezmoi.conf` include; macOS treats the
1Password SSH document as the generated config. Both paths validate before
publishing and retain private backups when replacing existing content. See
[generated config recovery](GENERATED_CONFIG.md) for paths and recovery steps.

### 1Password CLI

Most secrets are fetched via `op read` at template evaluation time:

```go
{{ onepasswordRead "op://Private/My Secret/password" }}
```

If 1Password is unavailable, templates with `op` calls are skipped (see `.chezmoiignore.tmpl`).

### Age encryption

For files that should be encrypted at rest in the git repo:

```bash
chezmoi add --encrypt ~/.config/sensitive/config.toml
```

This encrypts with age using the key configured in `.chezmoi.toml.tmpl`. The identity file is at `~/.config/chezmoi/key.txt`.

### What happens without 1Password?

Scripts gracefully degrade:
- SSH config falls back to a minimal config
- GPG import is skipped
- Encrypted files are still decrypted via age (separate key)
- Package installation works normally

## Quick Reference

| I want to... | Do this |
|-------------|---------|
| Apply dotfiles | `ca` (wrapper for `chezmoi apply -v` that flags warnings) |
| Sync from git + apply | `cu` (alias for `chezmoi update -v`) |
| Update everything | `cup` (update + `sysup` + docker update) or `cmupgrade` (`sysup` wrapper) |
| Add a file to chezmoi | `chezmoi add ~/.config/tool/config` |
| Re-sync a changed file | `chezmoi re-add ~/.config/tool/config` |
| Preview changes | `chezmoi diff` |
| Check for issues | `chezmoi doctor` |
| Debug a template | `chezmoi execute-template < file.tmpl` |
| Install a brew package | `brew install foo` (wrapper handles the rest) |
| Update Claude agents | `update-claude-agents` |
| Sync MCP servers | `sync-mcp-servers` |
| Re-run a run_once script | `chezmoi state delete-bucket --bucket=scriptState` then `chezmoi apply` |
| Check your profile | `chezmoi data \| grep machine_profile` |
| Apply only one path | `chezmoi apply ~/.config/sketchybar` |
