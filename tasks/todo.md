# Plan: Add .codex, .agents, .qwen, .kiro, .mistralcode, .vibe to chezmoi

## Analysis

### ~/.codex/ — OpenAI Codex CLI
**Track (config):**
- `config.toml` — model, personality, projects trust (potential template)

**Ignore (state/cache/runtime):**
- `auth.json` — OAuth tokens (secret)
- `history.jsonl` — command history
- `models_cache.json` — models cache
- `state_5.sqlite` — local DB
- `.codex-global-state.json` — Electron/workspace state
- `.personality_migration` — migration flag
- `version.json` — version check cache
- `log/`, `sessions/`, `shell_snapshots/`, `sqlite/`, `tmp/`, `vendor_imports/` — runtime
- `skills/` — system skills (.system/)

### ~/.agents/ — Universal agent (multi-agent skills)
**Track:**
- `skills/find-skills/SKILL.md` — find-skills skill (vercel-labs)
- `skills/frontend-design/SKILL.md` + `LICENSE.txt` — frontend-design skill (anthropics)
- `.skill-lock.json` — installed skills lockfile

### ~/.qwen/ — Qwen Code CLI
**Track:** nothing specific — skills are **symlinks to `~/.agents/skills/`**
- `skills/find-skills` -> `../../.agents/skills/find-skills`
- `skills/frontend-design` -> `../../.agents/skills/frontend-design`

**Implication:** if `.agents/` is managed, `.qwen/skills/` resolves automatically.
Just recreate the symlinks.

### ~/.kiro/ — Kiro IDE (AWS, VS Code fork)
**Track (config):**
- `argv.json` — VS Code args (crash-reporter, hardware accel)

**Ignore:**
- `extensions/extensions.json` — extensions list (empty, runtime)
- `argv.json` contains a unique `crash-reporter-id` per machine -> template or ignore

**Decision:** `argv.json` contains a unique UUID -> probably best to ignore it too.
If we want to track flags (`enable-crash-reporter`, `disable-hardware-acceleration`), a template is needed.

### ~/.mistralcode/ — Mistral Code CLI
**Track (config):**
- `config.json` — console domain, models list
- `.mistralcoderc.json` — settings (disableIndexing)

**Ignore (runtime):**
- `dev_data/` — autocomplete.jsonl, chat.jsonl, nextEdit.jsonl, quickEdit.jsonl, tokens_generated.jsonl
- `index/` — local index
- `sessions/` — autocompleteCache.sqlite, sessions.json

### ~/.vibe/ — Vibe CLI (Mistral devstral)
**Track (config):**
- `config.toml` — active model, providers, models, tools permissions, theme (catppuccin-mocha)
- `trusted_folders.toml` — trusted folders (potential template, varies per machine)
- `instructions.md` — custom instructions (empty for now)

**Ignore (secrets):**
- `.env` — plaintext MISTRAL_API_KEY -> NEVER commit, manage via 1Password or env var

**Ignore (runtime):**
- `vibe.log` — logs
- `vibehistory` — command history
- `update_cache.json` — version check cache
- `logs/` — session logs
- `session/` — JSON sessions
- `skills/` — symlinks to `~/.agents/skills/` (same pattern as .qwen)

## Implementation Plan

### Step 1: .codex — config.toml
- [ ] Create `dot_codex/config.toml.tmpl` with template for per-machine `trust_level`
- [ ] `[projects]` section varies per machine -> conditional template
- [ ] Alternative: static `config.toml` if config is identical everywhere

### Step 2: .mistralcode — configs
- [ ] Create `dot_mistralcode/config.json` (static — domain + models)
- [ ] Create `dot_mistralcode/dot_mistralcoderc.json` (static — settings)

### Step 3: .vibe — configs
- [ ] Create `dot_vibe/config.toml` (static — providers, models, tools, theme)
- [ ] Create `dot_vibe/trusted_folders.toml.tmpl` (template — varies per machine)
- [ ] Create `dot_vibe/instructions.md` (static — custom instructions)
- [ ] DO NOT track `.env` (MISTRAL_API_KEY secret)
- [ ] Note: `session_logging.save_dir` in config.toml contains an absolute path
  -> `.tmpl` template with `{{ .chezmoi.homeDir }}/.vibe/logs/session`

### Step 4: .agents — skills
- [ ] **Option A (recommended)**: `.chezmoiexternal.toml` to pull skills from GitHub
  ```toml
  [".agents/skills/find-skills"]
  type = "git-repo"
  url = "https://github.com/vercel-labs/skills.git"
  # extract only skills/find-skills/

  [".agents/skills/frontend-design"]
  type = "git-repo"
  url = "https://github.com/anthropics/skills.git"
  # extract only skills/frontend-design/
  ```
- [ ] **Option B**: static copy of SKILL.md + LICENSE.txt
- [ ] Track `.skill-lock.json` statically (reflects desired state)

### Step 5: .qwen + .vibe — symlinks to .agents
- [ ] Create `dot_qwen/skills/` with chezmoi symlinks:
  ```
  dot_qwen/skills/symlink_find-skills       -> contains "../../.agents/skills/find-skills"
  dot_qwen/skills/symlink_frontend-design   -> contains "../../.agents/skills/frontend-design"
  ```
- [ ] Create `dot_vibe/skills/` with the same symlinks:
  ```
  dot_vibe/skills/symlink_agent-browser     -> contains "../../.agents/skills/agent-browser"
  dot_vibe/skills/symlink_find-skills       -> contains "../../.agents/skills/find-skills"
  dot_vibe/skills/symlink_frontend-design   -> contains "../../.agents/skills/frontend-design"
  ```
- [ ] Note: `.vibe` has an extra skill `agent-browser` -> check if it exists in `.agents/`

### Step 6: .kiro — decision
- [ ] **Option A (recommended)**: ignore completely (unique UUID, trivial config)
- [ ] **Option B**: `argv.json.tmpl` template for flags without crash-reporter-id

### Step 7: .chezmoiignore.tmpl — global exclusions
- [ ] Add runtime exclusions:
  ```
  # .codex runtime
  .codex/auth.json
  .codex/history.jsonl
  .codex/models_cache.json
  .codex/state_5.sqlite
  .codex/.codex-global-state.json
  .codex/.personality_migration
  .codex/version.json
  .codex/log/**
  .codex/sessions/**
  .codex/shell_snapshots/**
  .codex/sqlite/**
  .codex/tmp/**
  .codex/vendor_imports/**
  .codex/skills/**

  # .mistralcode runtime
  .mistralcode/dev_data/**
  .mistralcode/index/**
  .mistralcode/sessions/**

  # .vibe runtime + secrets
  .vibe/.env
  .vibe/vibe.log
  .vibe/vibehistory
  .vibe/update_cache.json
  .vibe/logs/**
  .vibe/session/**
  .vibe/skills/**

  # .kiro (ignore all)
  .kiro/**
  ```

### Step 8: Windows conditional
- [ ] Add in `.chezmoiignore.tmpl`:
  ```
  {{- if eq .chezmoi.os "windows" }}
  .codex/**
  .agents/**
  .qwen/**
  .kiro/**
  .mistralcode/**
  .vibe/**
  {{- end }}
  ```

### Step 9: Verification
- [ ] `chezmoi diff` to check tracked files
- [ ] `chezmoi apply ~/.codex ~/.agents ~/.qwen ~/.mistralcode ~/.vibe` to test
- [ ] Verify .qwen and .vibe symlinks work
- [ ] Verify `.vibe/.env` (secret) is NOT included
- [ ] Verify runtime files are not included

## Decisions to Make

1. **`.codex/config.toml`**: template or static?
   - `[projects]` trust levels vary per machine -> template recommended

2. **`.agents/skills`**: `.chezmoiexternal.toml` (auto-update) or static copy?
   - External = consistent with the oh-my-zsh/powerlevel10k pattern
   - Static = simpler, no network deps

3. **`.kiro/`**: ignore completely or template argv.json?
   - Ignoring makes the most sense (trivial config, unique UUID)

4. **`.mistralcode/config.json`**: static or template?
   - Static looks fine (same domain everywhere)

5. **`.vibe/config.toml`**: static or template?
   - Contains `save_dir` with absolute path -> template recommended (`.chezmoi.homeDir`)
   - The rest (providers, models, tools) is likely identical everywhere

6. **`.vibe/.env`**: how to manage MISTRAL_API_KEY?
   - Option A: do not track, set manually per machine
   - Option B: template with 1Password (`op read`)
   - Option C: reference from `~/.zsh/00-env.zsh` (already managed?)

7. **Windows**: ignore all 6 dirs?

## Visual Summary

| Dir | Track | Method | Ignore |
|-----|-------|--------|--------|
| `.codex/` | `config.toml` | `.tmpl` template | auth, cache, sessions, DB, skills |
| `.agents/` | `skills/*`, `.skill-lock.json` | external or static | - |
| `.qwen/` | `skills/*` (symlinks) | chezmoi `symlink_` | - |
| `.kiro/` | nothing | ignore all | argv.json (UUID), extensions |
| `.mistralcode/` | `config.json`, `.mistralcoderc.json` | static | dev_data, index, sessions |
| `.vibe/` | `config.toml`, `trusted_folders.toml`, `instructions.md` | template (abs path) | .env (secret!), logs, sessions, skills (symlinks) |
