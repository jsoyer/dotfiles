# Maintenance Plan

This repository is the source of truth for chezmoi-managed dotfiles. Keep it focused on declarative configuration and small source tools. Generated, downloaded, compiled, and runtime state should either be ignored or have explicit provenance.

## Error messages

Write failures to stderr as `<tool>: <what>: <cause>. Next: <command>`.
Name the affected item and a command the operator can run to diagnose or fix it.
When the evidence is inconclusive, say so and give the diagnostic command.

The Brew bundle installer (`.chezmoiscripts/02-install/run_onchange_03-brew-bundle.sh.tmpl`)
classifies failures through `dot_local/bin/brew-bundle-classify.py`:
- When a `brew` formula no longer exists upstream (`upstream-removed`), it names
  the owning manifest in `dot_private/` (`Next: ${EDITOR:-vi} <manifest>`).
- If other entries in a failed batch remain, `--retry-file` prunes the removed
  formula and retries the rest; if every failure in the batch is `upstream-removed`,
  the script exits 0 so `chezmoi apply` is not blocked.
- Any other or unrecognized failure exits 1 so `script-guard` keeps the apply
  pending for retry. `sysup` continues independent updates and returns a
  failing status after a failed upgrade.

Remote alerts are **Telegram-only** (`ALERT_BACKEND="telegram"` in
`~/.config/agent-alert.conf`; `ntfy` was removed). Capture alert diagnostics in
memory and never silently discard a failure: callers write
`alert result=ok|fail backend=<name> reason=<class>` to their log or journal.
Failure classes are `network`, `http-<code>`, `no-backend`, `config-unreadable`,
and `unknown` (successful delivery uses `reason=-`). Raw diagnostics can contain
credentials and are kept out of logs. Run `agent-alert --test` to check delivery.

## Repository Layers

- Dotfiles: shell, terminal, editor, tmux, zellij, OS-specific config.
- Automation: `.chezmoiscripts`, package manifests, wrappers, autoupdate.
- AI context: `~/.aictx` (opt-in from [`jsoyer/aictx`](https://github.com/jsoyer/aictx) via `install_aictx = true`), `dot_claude`, `dot_config/aictx`, and related symlink management.
- Source tools: `tools/aictx` and any other maintained helper source.
- Generated state: build outputs, caches, runtime databases, downloaded artifacts.

## Rules

- Do not track Rust `target/` directories or other build outputs.
- Do not rely on unattended jobs for destructive Git recovery.
- Keep system/package upgrades separate from lightweight dotfile sync.
- Prefer manifests over hardcoded package lists.
- Any vendored upstream content needs provenance: source URL, commit/version, update command, and local patches.
- Any tracked binary artifact needs source and checksum documentation.
- Binary upgrades should be reproducible: pin source, release/version, asset URL, and SHA-256 before replacing tracked binaries.
- Keep provenance in `docs/PROVENANCE.md` when adding or updating vendored resources or binary artifacts.
- Audit tracked file size with `docs/LARGE_FILES.md` before adding new binaries or large vendored assets.
- Use `cmupgrade` (a thin wrapper around `sysup` accepting `--dry-run`/`-n`, `--yes`/`-y`, and `sysup` options such as `--reboot`; not called by `chezmoi-autoupdate`) for manual package upgrades; unattended autoupdate must stay lightweight.
- Use `chezmoi-test-scripts` before changing `.chezmoiscripts/` behavior.
- Use `ai-resource-dedup-report` before removing duplicated `dot_claude` or `~/.aictx` (`jsoyer/aictx`) resources.
- Review `.chezmoi.toml.tmpl` auto-commit behavior with `docs/CHEZMOI_AUTOCOMMIT_PLAN.md` before changing defaults.
- Keep broad chezmoi Git automation opt-in via `CHEZMOI_AUTO_GIT=1`; wrappers should commit only their owned manifests explicitly.
- Update vendored `dot_claude/` only through `update-claude-upstream` so upstream provenance and local patches remain tracked.

## Current Priorities

1. Repo hygiene
   Remove tracked build artifacts, keep global ignores for `target/`, and keep compiled tools rebuilt locally.

2. Safer autoupdate
   Make `chezmoi-autoupdate` stop on conflicts or dirty state instead of resetting hard. Do not mutate Git remotes automatically. Split dotfile sync from package upgrades.

   Unattended autoupdate sets `CHEZMOI_AUTOUPDATE=1`. Package upgrade scripts must skip in that mode unless `CHEZMOI_AUTOUPDATE_UPGRADES=1` is explicitly set. Manual `chezmoi apply` or direct script execution can still run upgrades.

   `chezmoi-autoupdate` must never wait for prompts. It runs source pull and apply as separate phases with stdin closed and `CHEZMOI_AUTOUPDATE_TIMEOUT` guarding each phase. When `.chezmoi.toml.tmpl` changed in the pulled commits (phase B1.5), it runs `chezmoi init --no-tty --promptDefaults` before `chezmoi apply` so new or updated config template defaults take effect automatically, and phase B2.5 calls `dotfiles-generated-config ssh --if-changed`.

   For Self-hosted LiveSync CLI diagnostics on a host, use `livesync --instance <name> status` (prints `last_exit`, `last_alert`, `state_log` at `~/.local/state/livesync-cli/<instance>.log`, and `journal=ok|empty`) and `livesync-setup --reset-partial <name>` to recover an interrupted initial sync.

3. Package automation cleanup
   Keep evolving package lists in manifests or `run_onchange` scripts. Windows consumes `dot_private/Scoopfile.json`.

4. aictx correctness
   Align docs, CLI, and config. Either implement or remove documented commands like `enable` and `disable`. Make `--auto` meaningful or remove it. Only remove symlinks owned by `aictx`.

5. Vendor provenance
    Keep `docs/PROVENANCE.md` current for `jsoyer/aictx`, `dot_claude`, and binary zellij plugins.

6. Zellij plugin updates
   Use the pinned Zellij plugin manifest and `update-zellij-plugins` command so WASM upgrades download to a temporary file, verify SHA-256, then replace tracked binaries only on checksum match.


## History rewrite recovery

`chezmoi-autoupdate` probes the upstream of the current branch before committing
manifests or repairing conflicts. The Windows scheduled task uses the same
entry point through Git Bash. An upstream rewrite requires a higher
`.history-epoch`, a clean source tree and a local HEAD that matches the
pre-fetch tracking ref. Recovery creates a fresh checkout beside the existing
one and checks the fetched commit before swapping it in. Normal updates fast-forward only
to the commit checked by the probe.

The first apply after the swap lets Chezmoi refuse changes to locally modified
targets. The previous checkout is kept as `<source>.pre-epoch-<n>`, with mode
`0700` on Unix and the user directory's inherited ACL on Windows. The updater
removes its own backups after 14 days. The applied epoch is recorded in
`${XDG_STATE_HOME:-$HOME/.local/state}/chezmoi-autoupdate/history-epoch`.

When recovery stops, start with `chezmoi git -- status --short --branch`. Preserve
local edits and commits before clearing the checkout for another attempt. Review
the log in `~/.cache/chezmoi-autoupdate/last-run.log` for the failed operation.
Before rewriting shared history, use `fleet check` to confirm that every
reachable Chezmoi host reports the current `history_epoch`.

### History rewrite log

#### 2026-12-12: epoch 2

The repository history was rewritten on 2026-12-12 and `.history-epoch` moved
from 1 to 2. The rewrite purged a private fleet inventory file and three legacy
paths: the legacy aictx tree, an internal context tool, the old inventory file
and one local-secrets file.

- Tags were republished as `<name>-e2`. The old names were deleted and never
  re-pointed.
- Hosts still at epoch 1 recover through `chezmoi-autoupdate` as described
  above. Each keeps its previous checkout as `<source>.pre-epoch-<n>` for 14
  days, then the updater removes it.
- Machines outside the fleet need a manual re-clone. Move local edits aside
  first.
- Residual risks: GitHub may keep cached `refs/pull/*` objects, there were no
  forks at the time, and the host-local `.pre-epoch-<n>` backups still hold the
  old history until they expire.
- Rule: never move a pushed tag. A moved tag breaks `chezmoi update` on every
  host that already fetched it. Publish a new tag name instead.

## Follow-up Work Items

- Add tests around `aictx apply` symlink behavior and cleanup ownership.
- Add a safe mode to `chezmoi-autoupdate` and make it the default.
- Keep `.chezmoi.toml.tmpl` Git automation opt-in and wrapper-owned manifest sync explicit.
- For Zellij WASM upgrades, run `update-zellij-plugins --check`, then bump individual plugins intentionally.
