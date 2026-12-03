# Reorganising an Obsidian vault (with or without an AI agent)

The vaults are synchronised two ways: **Self-hosted LiveSync** (CouchDB) between the
devices, and a **nightly LiveSync ⇄ Git sync** (`vault-git-sync` on the sync host)
that gives each vault a Git history. Agents also read and write notes live through
the Obsidian MCP server.

That is fine for everyday edits. A **reorganisation** (moving folders, renaming many
notes, splitting an area) is different: hundreds of moves must land at once, and every
link to a moved note must be rewritten. Obsidian does that itself when you move a note
in the app; nothing else does. So:

| Change | Path |
|---|---|
| Create / edit / tag a few notes, move one or two | the app, or the MCP server (`write_note`, `move_note`…) — the MCP does **not** fix links |
| Move folders, rename many notes, restructure | **Git + `vault-reorg`**, as below |
| Never | an agent moving files inside a folder that LiveSync is syncing live (desktop vault, the MCP host): the moves reach the other devices out of order and create conflicts |

## The workflow

Work in a **separate clone** of the vault repository (on an agent host or a laptop),
never in the live LiveSync folder nor in the sync work tree — `vault-reorg` refuses both.

```bash
git clone git@github.com:<owner>/<vault-repo>.git ~/work/vault && cd ~/work/vault

vault-reorg start archive-hivepilot          # branch reorg/<date>-archive-hivepilot
vault-reorg mv --dry-run "Projects/HivePilot" "Archive/HivePilot"   # exact rewrites, nothing changed
vault-reorg mv "Projects/HivePilot" "Archive/HivePilot"             # move + links + commit
vault-reorg mv "Inbox/old idea.md" "Areas/Ideas/old idea.md"
vault-reorg status                           # what changed, links broken so far
vault-reorg finish                           # summary, refuses if anything is wrong
git diff -M --stat <base>                    # review (base printed by start/status)
vault-reorg finish --merge --sync-name jsoyer   # merge into main, push, then sync now
```

Then start the LiveSync ⇄ Git sync immediately instead of waiting for the night
(`finish` prints the command; `--sync-ssh <host>` runs it when you have SSH access):

```bash
sudo systemctl start vault-git-sync@<vault>      # on the sync host
```

**Do not edit in Obsidian between the merge and the end of that run** (a few minutes):
the run applies the moves to CouchDB, and the devices receive them through LiveSync.
An edit made meanwhile is not lost (Git merges it, following renames), but keeping
quiet avoids LiveSync conflicts.

Gave up? `vault-reorg abort --yes` returns to `main` and deletes the branch; `main` was
never touched.

## What `vault-reorg mv` rewrites

Links are resolved like Obsidian (case-insensitive; path from the vault root, then
relative to the note, then by file name — same folder first, then the shortest path):

- `[[Note]]`, `[[Note|alias]]`, `[[Note#Heading]]`, `[[Note#^block]]`, embeds `![[image.png]]`;
- Markdown links `[text](../Folder/Note.md)`, `[t](/Folder/Note.md)`, `%20`-encoded or `<…>`;
- links **inside** moved notes (relative Markdown links are recomputed from their new place);
- links that a move makes **ambiguous** (another note with the same name elsewhere) get an
  explicit path, so the result does not depend on Obsidian's pick.

Only links that would break are touched; a `[[Note]]` that still resolves stays as is.
Links already unresolved before `start` (notes not written yet) are left alone and not
reported. Code blocks and inline code are never rewritten.

## Safety rails

- refuses the **live LiveSync folder** (a configured `obsidian-livesync` plug-in) and the
  **vault-git-sync work tree** (remote `github-vault-*`);
- refuses hidden paths (`.obsidian`, `.git`…), paths outside the vault, the vault root, a
  destination that already exists (also with another case) or inside the source;
- one reorganisation at a time, on its own branch; `mv` requires a clean tree;
- each `mv` is **one commit**; if anything fails, or if **any link would break**, the move
  is rolled back to the previous commit automatically;
- files are rewritten only where a link changes, byte for byte otherwise (CRLF kept);
  notes that are not UTF-8 are never rewritten;
- `finish` refuses uncommitted changes and newly broken links; `finish --merge` checks the
  links **again on the merged result** (notes added on `main` meanwhile) and undoes the
  merge — nothing pushed — on a conflict, a broken link or a refused push.

## Asking an agent to do it

Agents get the `obsidian-vault-reorg` skill (`~/.aictx/skills`). A good request:

> Reorganise the vault in `~/work/vault` following NAVIGATION.md: archive the finished
> projects of `Projects/` into `Archive/`. Use the obsidian-vault-reorg skill: `vault-reorg
> start`, a `--dry-run` before each `mv`, never a plain `mv`/`git mv`, no edit to
> `.obsidian`. Stop before `finish --merge` and show me the summary.

Review the branch (`git diff -M --stat`, a few notes), then run `finish --merge` yourself.

## Recovering

- after the merge, a mistake is undone like any commit: `git revert -m 1 <merge>` then
  push, and run the sync again;
- the sync host never merges conflicting lines: on a conflict it pushes a
  `livesync/conflict-<date>` branch and alerts, nothing is lost.
