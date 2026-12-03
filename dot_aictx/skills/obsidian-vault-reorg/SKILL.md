---
name: obsidian-vault-reorg
description: Reorganise an Obsidian vault kept in Git (move folders, rename or archive many notes) without breaking links, with the `vault-reorg` tool. Use when asked to restructure, reorganise, archive, rename or move notes/folders of an Obsidian vault in bulk. Not for creating or editing a few notes (use the Obsidian MCP server for that).
---

# Obsidian vault reorganisation

Bulk moves go through a **separate Git clone** of the vault and the `vault-reorg` tool,
never through the live vault (LiveSync folder, MCP server) and never with plain `mv`,
`git mv` or the MCP `move_note` tool: those do not fix `[[links]]`.

## Steps

1. Read the vault's `NAVIGATION.md` (folder roles, write rules) if present.
2. In the clone: `vault-reorg start <short-slug>` (creates `reorg/<date>-<slug>`).
3. Plan the moves. For each one:
   - `vault-reorg mv --dry-run "<src>" "<dst>"` and read the rewrites it shows;
   - `vault-reorg mv "<src>" "<dst>"` — moves, rewrites the links, verifies, commits.
   Paths are relative to the vault root, quoted (they often contain spaces).
4. Content edits (frontmatter, merging notes) are allowed on the branch: edit, then
   `git add -A && git commit -m "..."`, then `vault-reorg check` (must print 0).
5. `vault-reorg finish` and report its summary plus `git diff -M --stat <base>` to the user.
6. **Stop there.** Only run `vault-reorg finish --merge` if the user explicitly asked
   you to merge; after it, tell the user to run the LiveSync sync now
   (`sudo systemctl start vault-git-sync@<vault>` on the sync host) and not to edit in
   Obsidian until it ends.

## Rules

- Never touch hidden paths (`.obsidian`, `.git`, `.trash`); the tool refuses them anyway.
- Never use `--force`-like workarounds: if `vault-reorg` refuses or rolls back, report the
  message to the user instead of moving files by hand.
- One reorganisation at a time; `vault-reorg status` shows the current one;
  `vault-reorg abort --yes` drops it (main is never touched before `finish --merge`).
- Bots write only in their own `Bots/Dedicated/<bot>/` folder unless asked otherwise.

Docs: `docs/VAULT_REORG.md` in the dotfiles repository.
