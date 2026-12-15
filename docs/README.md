# Documentation Index

Reference index for understanding, operating, and extending this chezmoi dotfiles repository.

## Getting Started

- **[ONBOARDING.md](ONBOARDING.md)** — Post-bootstrap setup, templates, profiles, AI skills (`jsoyer/aictx`), and secrets
- **[QUICKREF.md](QUICKREF.md)** — Compact daily command cheat sheet
- **[ALIASES.md](ALIASES.md)** — Full command aliases reference across shells
- **[REFERENCE.md](REFERENCE.md)** — Extended reference: tool inventory, repository layout, manual install, shell parity, Catppuccin palette, and `chezmoi` commands

## Architecture & Systems

- **[ARCHITECTURE.md](ARCHITECTURE.md)** — System overview, profile detection, 4-phase lifecycle, package wrappers, AI ecosystem
- **[CHEZMOISCRIPTS.md](CHEZMOISCRIPTS.md)** — Lifecycle scripts reference (`01-setup` through `04-update`)
- **[PACKAGE_LAYERS.md](PACKAGE_LAYERS.md)** — Layered package model (`base` / `personal` / `professional` / `server` / `legacy`), previews, and host migration
- **[PACKAGE_MANIFEST_INVENTORY.md](PACKAGE_MANIFEST_INVENTORY.md)** — Inventory of tracked manifests in `dot_private/`
- **[GENERATED_CONFIG.md](GENERATED_CONFIG.md)** — Ownership and atomic regeneration of SSH config and 1Password shell secrets
- **[SECRETS.md](SECRETS.md)** — 1Password vaults, Connect, and `secret-read` unattended access
- **[MISE.md](MISE.md)** — `mise` installation, managed tool templates, and update workflows
- **[MCP_SERVERS.md](MCP_SERVERS.md)** — Tailnet MCP servers registered across agents via `mcp-add`
- **[FLEET.md](FLEET.md)** — `fleet` tailnet updater (Linux hosts, appliances, workstations, pull mode, invariants in [`../INVARIANTS.md`](../INVARIANTS.md))
- **[PROXMOX_MCP.md](PROXMOX_MCP.md)** — Tailnet Proxmox MCP server: add it to every agent of a host with `proxmox-mcp-add`
- **[PASEO_CT_BOOTSTRAP.md](PASEO_CT_BOOTSTRAP.md)** — Day-1 bootstrap of a Paseo LXC container (`bootstrap-paseo-ct.sh` one-liner, orchestrator contract, pinning, Tailscale/LXC requirements)

## Operations & Maintenance

- **[RUNBOOK.md](RUNBOOK.md)** — Day-to-day operations, troubleshooting, and disaster recovery
- **[MAINTENANCE.md](MAINTENANCE.md)** — Periodic hygiene and update routines
- **[PACKAGE_ROLLOUT.md](PACKAGE_ROLLOUT.md)** — Host-by-host rollout runbook for layered packages (`legacy` → `base` + usage + machine)
- **[VAULT_REORG.md](VAULT_REORG.md)** — Git-branch Obsidian vault reorganization workflow (`vault-reorg`)
- **[PROFILE-MIGRATION.md](PROFILE-MIGRATION.md)** — Changing machine profiles (server ↔ desktop, distro changes, OmArchy)
- **[PROVENANCE.md](PROVENANCE.md)** — Provenance of vendored components
- **[CLAUDE_LOCAL_PATCHES.md](CLAUDE_LOCAL_PATCHES.md)** — Local patches applied on top of vendored `dot_claude/`

## Work-in-Progress & Archive

- **Task specs** — Active multi-sprint PRDs and task plans live in the private `dotfiles-notes` repository
- **[archive/](archive/)** — Completed audits, historical migration plans, and merged handoffs

## Related Guides Outside `docs/`

- **[../README.md](../README.md)** — Project overview and bootstrap quickstart
- **[../CLAUDE.md](../CLAUDE.md)** — AI assistant instructions for this repository
- **[../INVARIANTS.md](../INVARIANTS.md)** — Verifiable contracts for `fleet`
- **[../dot_local/bin/README.md](../dot_local/bin/README.md)** — Utility scripts, wrappers, and self-hosted agent stacks
- **[../dot_config/CONFIGURATION_INDEX.md](../dot_config/CONFIGURATION_INDEX.md)** — Tool configurations index
- **[../dot_config/systemd/README.md](../dot_config/systemd/README.md)** — User systemd units
- **[../dot_zsh/README.md](../dot_zsh/README.md)** & **[../dot_bash/README.md](../dot_bash/README.md)** — Modular shell configuration
- **[../scripts/README.md](../scripts/README.md)** — Bootstrap scripts reference

## Key Concepts

### 4-Phase Lifecycle

Scripts in `.chezmoiscripts/` run in numbered order:

1. **01-setup** — Prerequisites (sudo preflight, OS setup)
2. **02-install** — Package managers, layered packages, one-time cleanup migrations
3. **03-configure** — Post-install configuration (SSH, 1Password secrets, `aictx`, `mise`, `fleet-agent`, autoupdate)
4. **04-update** — Package updates

See [CHEZMOISCRIPTS.md](CHEZMOISCRIPTS.md) and [ARCHITECTURE.md#4-phase-lifecycle](ARCHITECTURE.md#4-phase-lifecycle).

### Package Layers & Wrappers

Package scope (`package_profile`) is independent of `machine_profile`. Shell aliases route package commands (`brew`, `apt`, `dnf`, `pacman`, `yay`, `rpm-ostree`, `flatpak`, `snap`, `apk`, `pkg`, `scoop`, `mise`) through wrappers in `dot_local/bin/` that update the host overlay manifest. See [PACKAGE_LAYERS.md](PACKAGE_LAYERS.md).

### AI Resources (`jsoyer/aictx` & `dot_claude/`)

Shared skills, agents, commands, rules, and hooks live in the external repo [`jsoyer/aictx`](https://github.com/jsoyer/aictx) (pulled opt-in to `~/.aictx/` via `.chezmoiexternal.toml.tmpl` when `install_aictx = true`) alongside Claude-specific files in `dot_claude/`. The Rust CLI `aictx` (`tools/aictx/`) manages per-CLI symlinks and runs after `chezmoi apply` via `run_after_sync-aictx.sh` when `install_aictx = true`.
