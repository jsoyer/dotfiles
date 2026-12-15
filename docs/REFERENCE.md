# Reference Guide

Extended reference material moved out of the top-level [README](../README.md): tool inventory, repository layout, manual installation steps, shell parity, Catppuccin Mocha palette, and common `chezmoi` commands.

## What's Included

### Shells

- **Zsh** — Primary shell with minimal Oh-My-Zsh plugins and cached tool init (`_cache_eval`)
- **Bash** — Universal fallback shell with matching aliases, functions, and Starship prompt
- **Nushell** — Structured data shell
- **Fish** — Interactive backup shell

### Terminal Emulators & Multiplexers

- **Terminals**: WezTerm (primary), Ghostty, Alacritty, Kitty
- **Multiplexers**: Zellij (Rust-based), Tmux

### Modern CLI Replacements

| Traditional | Modern | Purpose |
|-------------|--------|---------|
| `ls` | `eza` | File listings with icons and git status |
| `cat` | `bat` | Syntax-highlighted file viewer |
| `cd` | `zoxide` | Smart directory jumping |
| `find` | `fd` | Fast file search |
| `grep` | `ripgrep` | Fast regex search |
| `vim` | `neovim` | Primary editor (LazyVim); plain `vim` on servers |
| `diff` | `delta` | Syntax-highlighted git diffs |

### Desktop, Email & AI

- **macOS Desktop**: Aerospace (tiling WM), Sketchybar (Catppuccin Mocha status bar)
- **Email**: NeoMutt, mbsync (`isync`), msmtp, notmuch
- **AI Tools**:
  - **Claude Code** — Vendored workflow system (`dot_claude/`) plus opt-in shared resources ([`jsoyer/aictx`](https://github.com/jsoyer/aictx) pulled to `~/.aictx/` when `install_aictx = true`, managed by `aictx` in `tools/aictx/`)
  - **CLI AI Tools** — `claude`, `copilot`, `codex`, `grok`, `pi`, `omp`, `agy` managed by `install-ai` (`install-ai --list-owned`)
  - **OpenCode** — Optional desktop profile installation (`install_ocx`)
  - **RTK** — Token optimization proxy (`rtk hook claude`)
  - **Neovim AI** — `codecompanion.nvim`

## Repository Structure

```text
~/.local/share/chezmoi/
├── .chezmoiscripts/          # 4-phase lifecycle scripts
│   ├── 01-setup/             # Prerequisites (sudo preflight, OS setup)
│   ├── 02-install/           # Package managers, layered packages
│   ├── 03-configure/         # Post-install (SSH, secrets, mise, aictx, fleet, autoupdate)
│   ├── 04-update/            # Package updates
│   └── 99-retry/             # Deferred retry runner for guarded scripts
├── .chezmoitemplates/        # Shared Go template helpers & script-guard.sh
├── .github/workflows/        # CI validation & container install smoke tests
├── docs/                     # Full documentation (indexed in docs/README.md)
├── dot_bash/                 # Modular Bash configuration
├── dot_claude/               # Vendored Claude Code workflow system
├── dot_config/               # App configs (~/.config/*); see CONFIGURATION_INDEX.md
├── dot_local/bin/            # Wrappers & utilities; cataloged in dot_local/bin/README.md
├── dot_private/              # Package manifests (Brewfile_*, Aptfile_*, Dnffile_*, ...)
├── dot_ssh/                  # SSH config templates
├── dot_zsh/                  # Modular Zsh configuration (00-env through 99-integrations)
├── scripts/                  # Bootstrap scripts & repository tests
├── tools/aictx/              # Rust CLI managing cross-CLI AI resource symlinks
├── .chezmoi.toml.tmpl        # Config template (profiles, 1Password backend, age)
├── .chezmoiexternal.toml.tmpl# External repos (Oh-My-Zsh, TPM, wallpapers, opt-in aictx)
└── .chezmoiignore.tmpl       # Platform & conditional file exclusions
```

## Manual Installation (Step-by-Step)

If you prefer not to use `scripts/bootstrap.sh`:

1. Install `git` and [`chezmoi`](https://www.chezmoi.io/install/) using your OS package manager or `sh -c "$(curl -fsLS get.chezmoi.io)" -- -b ~/.local/bin`.
2. Initialize and preview before applying:

```bash
DOTFILES_PACKAGE_PROFILE=base chezmoi init https://github.com/jsoyer/dotfiles.git
chezmoi diff
chezmoi managed
```

3. Apply configurations:

```bash
chezmoi apply -v
```

For macOS or Linuxbrew details on a fresh Mac (for example, MacBook Neo), see [PACKAGE_LAYERS.md](PACKAGE_LAYERS.md#new-macbook-neo).

## Bash and Zsh Parity

Bash (`~/.bashrc` + `~/.bash/`) mirrors `~/.zshrc` + `~/.zsh/` for minimal servers, containers, and recovery environments:

| Zsh Feature | Bash Equivalent |
|-------------|-----------------|
| Oh-My-Zsh plugins | `bash-completion` + manual sources |
| `typeset -U path` | `path_prepend` / `path_append` helpers |
| `unfunction` | `unset -f` |
| `zsh-autosuggestions` | `atuin` history search |
| Starship prompt | Starship prompt |

See [../dot_zsh/README.md](../dot_zsh/README.md) and [../dot_bash/README.md](../dot_bash/README.md) for details.

## Catppuccin Mocha Palette

Desktop profiles use **Catppuccin Mocha** (servers and containers use **Snazzy**):

| Color | Hex | Usage |
|-------|-----|-------|
| Rosewater | `#f5e0dc` | Accent |
| Flamingo | `#f2cdcd` | Accent |
| Pink | `#f5c2e7` | Magenta |
| Mauve | `#cba6f7` | Purple |
| Red | `#f38ba8` | Errors |
| Maroon | `#eba0ac` | Accent |
| Peach | `#fab387` | Orange |
| Yellow | `#f9e2af` | Warnings |
| Green | `#a6e3a1` | Success |
| Teal | `#94e2d5` | Cyan |
| Sky | `#89dceb` | Accent |
| Sapphire | `#74c7ec` | Accent |
| Blue | `#89b4fa` | Info |
| Lavender | `#b4befe` | Accent |
| Text | `#cdd6f4` | Foreground |
| Base | `#1e1e2e` | Background |

## Useful Chezmoi Commands

```bash
chezmoi init <repo>          # Initialize from repository
chezmoi apply -v             # Apply changes verbosely
chezmoi apply --dry-run -v   # Preview without writing
chezmoi update               # Pull latest git changes and apply
chezmoi diff                 # Show pending differences
chezmoi status               # Show changed targets
chezmoi managed              # List managed files
chezmoi verify               # Verify destination matches target state
chezmoi doctor               # Check installation health
chezmoi add <file>           # Track a new file
chezmoi re-add <file>        # Sync local edits back to source
chezmoi edit <file>          # Edit source file directly
```

Broad Git automation (`autoAdd`, `autoCommit`, `autoPush`) is disabled by default; opt in at init time with `CHEZMOI_AUTO_GIT=1`. Package wrappers (`breww`, `aptw`, `dnfw`, `pacmanw`, `yayw`, `scoopw`) commit and push only their own manifests.
