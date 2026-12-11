# Provenance

This file documents tracked third-party or generated content that is not authored primarily in this repository.

## AI Resources

### `dot_claude/`

- Purpose: vendored Claude Workflow System deployed to `~/.claude/` by chezmoi.
- Upstream: https://github.com/vinicius91carvalho/.claude
- Pinned revision: `59f35666` (see `docs/CLAUDE_UPSTREAM.json` and `CLAUDE.md`).
- Metadata: `docs/CLAUDE_UPSTREAM.json`.
- Update command: `update-claude-upstream --check`, then `update-claude-upstream --update --dry-run`, then `update-claude-upstream --update` when ready.
- Local patches: repository-specific RTK, Beads, and personal workflow instructions are tracked as normal commits under `dot_claude/`; see `docs/CLAUDE_LOCAL_PATCHES.md`.

### `~/.aictx/` (`jsoyer/aictx`)

- Purpose: AI resource cache pulled opt-in (`install_aictx = true`, default `false`, non-Windows) as a pinned release archive from https://github.com/jsoyer/aictx into `~/.aictx/` and linked into AI CLI config directories by `tools/aictx`.
- Pinned external (`.chezmoiexternal.toml.tmpl`): tag `v1.0.0` (`https://github.com/jsoyer/aictx/archive/refs/tags/v1.0.0.tar.gz`, SHA-256 `836121c6a0938e1a6bff6433b5aa7036c5742da5803c81140cc9cf55e48de27c`).
- Primary provenance index: `~/.aictx/.skill-lock.json` in `jsoyer/aictx` contains per-skill source names, source URLs, source types, install timestamps, and folder hashes where available.
- Update command: update skills/resources in `jsoyer/aictx`, tag a release, and bump the pinned tag and SHA-256 checksum in `.chezmoiexternal.toml.tmpl`.
- Local patches: curated local rules, commands, and workflow resources live in `jsoyer/aictx`; changes reach hosts only when the pinned tag in `.chezmoiexternal.toml.tmpl` is bumped.

## Binary Artifacts

Tracked binary artifacts are allowed only when they are runtime inputs and have documented source and checksum. Zellij plugin versions are pinned in `dot_config/zellij/plugins/plugins.lock.json` and managed with `update-zellij-plugins`.

| Path | Source | Update command | SHA-256 |
| --- | --- | --- | --- |
| `dot_config/zellij/plugins/zjstatus.wasm` | https://github.com/dj95/zjstatus releases | `update-zellij-plugins --bump zjstatus` | See `plugins.lock.json` |
| `dot_config/zellij/plugins/zellij-datetime.wasm` | https://github.com/h1romas4/zellij-datetime releases | `update-zellij-plugins --bump zellij-datetime` | See `plugins.lock.json` |
| `dot_config/zellij/plugins/empty_zellij-sessionizer.wasm` | Local empty placeholder for disabled/sessionizer-compatible layouts | Recreate with `: > dot_config/zellij/plugins/empty_zellij-sessionizer.wasm` when needed | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |

Routine commands:

```bash
update-zellij-plugins          # verify/reinstall pinned files
update-zellij-plugins --check  # report newer GitHub releases
update-zellij-plugins --bump zjstatus
```
