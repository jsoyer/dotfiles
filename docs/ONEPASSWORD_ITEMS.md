# 1Password items expected by the dotfiles

This page lists every 1Password item and field the dotfiles read on their own, in
which vault, with which format, and what happens when one is missing. It is the
checklist for the `Private` → `Infra` move (onepassword-connect plan, Sprint 0).

- **`Infra`**: machine secrets, readable by every host (Connect token per host,
  service account, or the desktop app). Read-only for machines.
- **`Infra-Admin`**: admin credentials. Never granted to Connect, a token or a
  service account. The dotfiles read nothing from it.
- **`Private`**: personal secrets, read only on desktops with the 1Password app
  (`OP_CLOUD_MODE=desktop`).

All fields are **top-level custom fields** (no section) and their **label is the
name below, exactly** (case-sensitive). A label must appear once per item.
Secrets are `CONCEALED` (type "password"); identifiers may be `STRING` (type
"text").

Ready-to-fill templates for `op item create` are in [`onepassword/`](onepassword/)
(see [Create an item from a template](#create-an-item-from-a-template)).

## `Infra` vault

### `Infra/Shell Secrets`

Read by `dotfiles-generated-config secrets` (chezmoi script
`run_onchange_after_generate-secrets`) on every host with `op` or a Connect host.
Written to `~/.zsh/secrets.zsh` and `~/.bash/secrets.bash`.

| Label | Type | Notes |
|---|---|---|
| `GITHUB_TOKEN` | CONCEALED | fine-grained token dedicated to machines recommended; also exported as `HOMEBREW_GITHUB_API_TOKEN` |
| `TELEGRAM_BOT_TOKEN` | CONCEALED | env fallback for `media_automation` |
| `TELEGRAM_CHAT_ID` | STRING | idem |
| `DISCORD_WEBHOOK_URL` | CONCEALED | agent notifications |
| `SLACK_BOT_TOKEN` | CONCEALED | agent notifications |
| `SLACK_TEAM_ID` | STRING | agent notifications |
| `BRAVE_API_KEY` | CONCEALED | headless agent MCP |
| `OBSIDIAN_API_KEY` | CONCEALED | headless agent MCP |

Rules:

- An empty field is skipped (not exported). At least **one** of the labels above
  must have a value, otherwise the item counts as unusable.
- Other labels in the item are ignored.
- **A label with a value in both `Infra/Shell Secrets` and `Private/Shell
  Secrets` is an error: nothing is published.** Remove the machine labels from
  `Private/Shell Secrets` once they are in `Infra` (see [Migration order](#migration-order)).

### `Infra/Telegram`

Read by `dotfiles-generated-config alert` (→ `~/.config/agent-alert.conf`), by
`fleet` (channel of the fleet reports) and by hand to provision
`TELEGRAM_TOKEN_FILE` on Windows (see [FLEET.md](FLEET.md)).

| Label | Type | Required | Format |
|---|---|---|---|
| `bot-token` | **CONCEALED** | yes | `<digits>:<30+ chars>` (BotFather token) |
| `chat-id` | STRING | yes | `-100` followed by digits (forum group) |
| `thread-fleet` | STRING | no | topic id, 1-10 digits |
| `thread-agents` | STRING | no | idem |
| `thread-chezmoi` | STRING | no | idem |
| `thread-media` | STRING | no | idem |
| `thread-livesync` | STRING | no | idem; LiveSync alerts, falls back to the `thread-agents` topic when unset |

`bot-token` must really be a concealed field: a custom field added by hand in
the app defaults to text.

### `Infra/Fleet`

Read by the fleet runner on the masters (one `secret-read --batch` per run), by
the chezmoi script `run_onchange_after_install-fleet-agent` (agent `authorized_keys`)
and by `fleet bootstrap`. References are listed in
`dot_local/share/fleet/fleet.yml`.

| Label | Type | Used by | Format |
|---|---|---|---|
| `public-key-REDACTED-HOST` | STRING | agent `authorized_keys` on every fleet host | one `ssh-ed25519 <base64>` line, comment optional |
| `public-key-REDACTED-HOST` | STRING | idem | idem |
| `opnsense-api-key` | CONCEALED | fleet → OPNsense | key of the API user restricted to updates (the admin login goes to `Infra-Admin`) |
| `opnsense-api-secret` | CONCEALED | idem | its secret |
| `REDACTED-HOST-token` | CONCEALED | fleet → Home Assistant | long-lived token of a dedicated non-owner user |
| `REDACTED-HOST-token` | CONCEALED | idem | idem |
| `REDACTED-HOST-token` | CONCEALED | idem | idem |

One `public-key-<master>` per entry of `masters:` in `fleet.yml` (and of
`MASTERS` in the install script).

### `Infra/LiveSync-Noxys`, `Infra/LiveSync-Jsoyer`

Read by `livesync-setup` / `livesync-settings render` (one item per vault).
`LiveSync-Varonis` stays in `Private`, same fields.

| Label | Type | Format |
|---|---|---|
| `uri` | STRING | `http(s)://…` CouchDB URL reachable over the tailnet |
| `user` | STRING | CouchDB user of that vault |
| `password` | CONCEALED | its password |
| `dbname` | STRING | CouchDB database |
| `passphrase` | CONCEALED | LiveSync end-to-end encryption passphrase |

`livesync-settings render --from-op` reads these items from `Infra` through
`secret-read --batch`. The `Private` copy of an item is no longer read.

### Outside the repo

The four `Vigil-<router>` bot items (one `bot-token` each) move to `Infra` too;
the dotfiles do not read them.

## `Private` vault (desktops only)

| Item | Fields | Read by |
|---|---|---|
| `Shell Secrets` | `LINEAR_API_KEY`, `NOTION_API_KEY` (personal labels only) | `dotfiles-generated-config secrets` → `~/.zsh/secrets-personal.zsh` |
| `SSH Config` (document) | — | `dotfiles-generated-config ssh`, `ssh-sync` (macOS) |
| `Age Encryption Key - Chezmoi` | `public key` | `chezmoi init` on macOS |
| `Gmail NeoMutt` | `password` | `mbsync`, `msmtp` |
| `Anthropic API`, `OpenAI API`, `Gemini API`, `Mistral API` | `credential` | Neovim |
| GPG keys | — | `run_once_configure-gpg` (macOS with the app) |

## Migration order

Do these steps in order. Steps 1-3 must be done **before** merging PR #110
(onepassword-connect Sprints 3-4), which switches the readers to `Infra`.

1. Create `Infra/Telegram`, `Infra/Fleet` and `Infra/Shell Secrets` with the
   fields above (copy the values from the `Private` items).
2. Remove the machine labels (`GITHUB_TOKEN` … `OBSIDIAN_API_KEY`) from
   `Private/Shell Secrets`, or empty them, so no label has a value in both.
3. Run the [check](#check-without-revealing-values) below: it must print `OK` for
   every item.
4. Merge PR #110.
5. After every host has applied it (`fleet` report, `chezmoi` alerts quiet),
   delete the machine copies left in `Private` (`Private/Fleet`,
   `Private/Telegram`).

If a step is missed after the merge:

| Missing | Effect | Blocking? |
|---|---|---|
| `Infra/Shell Secrets` (or no usable label) | old `secrets.zsh` kept; the script exits 1 and is retried at every apply; one high-priority `chezmoi` alert per 24 h per host | chezmoi-autoupdate goes on (`--keep-going`); a manual `chezmoi apply` stops at this script |
| a label in both `Shell Secrets` items | same as above, on desktops | same |
| `Infra/Telegram` | old `agent-alert.conf` kept; fleet reports not sent to Telegram | exits 1 only on hosts with `op_connect_host` |
| `Infra/Fleet` `public-key-*` | existing `authorized_keys` lines kept, a warning | never (the script always exits 0) |
| `Infra/Fleet` API tokens | that OPNsense / Home Assistant target is skipped in the fleet run, with a reason | no, other targets go on |

## Check without revealing values

Run on a desktop with the 1Password app (it asks for authorization). It prints
only item names, labels and `OK`/`MISSING`, never a value; values only pass
through `jq` in memory.

```bash
check_item() { # vault item label...
  local vault=$1 item=$2; shift 2
  local labels
  labels="$(op item get "$item" --vault "$vault" --format json 2>/dev/null \
    | jq -r '.fields[] | select((.value // "") != "") | .label')" \
    || { echo "MISSING item $vault/$item"; return; }
  [ -n "$labels" ] || { echo "MISSING item $vault/$item"; return; }
  local l bad=0
  for l in "$@"; do
    printf '%s\n' "$labels" | grep -qxF "$l" || { echo "MISSING $vault/$item/$l"; bad=1; }
  done
  [ "$bad" = 0 ] && echo "OK $vault/$item"
}
check_item Infra Telegram bot-token chat-id
check_item Infra Fleet public-key-REDACTED-HOST public-key-REDACTED-HOST \
  opnsense-api-key opnsense-api-secret REDACTED-HOST-token REDACTED-HOST-token REDACTED-HOST-token
check_item Infra "Shell Secrets" GITHUB_TOKEN
op item get Telegram --vault Infra --format json \
  | jq -r '.fields[] | select(.label == "bot-token") | "bot-token type: \(.type)"'
# Must print nothing: labels with a value in both Shell Secrets items.
comm -12 \
  <(op item get "Shell Secrets" --vault Infra --format json | jq -r '.fields[] | select((.value // "") != "") | .label' | sort) \
  <(op item get "Shell Secrets" --vault Private --format json | jq -r '.fields[] | select((.value // "") != "") | .label' | sort) \
  | grep -xE 'GITHUB_TOKEN|TELEGRAM_BOT_TOKEN|TELEGRAM_CHAT_ID|DISCORD_WEBHOOK_URL|SLACK_BOT_TOKEN|SLACK_TEAM_ID|BRAVE_API_KEY|LINEAR_API_KEY|NOTION_API_KEY|OBSIDIAN_API_KEY'
```

`check_item Infra "Shell Secrets" GITHUB_TOKEN` checks the item exists and has
the main label; add the other labels you use. The `bot-token type` line must
say `CONCEALED`.

## Create an item from a template

The templates in [`onepassword/`](onepassword/) hold the labels and types with
empty values. Copy one **outside the repo**, fill the values, create the item,
then delete the copy:

```bash
umask 077
cp docs/onepassword/infra-telegram.json "$TMPDIR/item.json"
"$EDITOR" "$TMPDIR/item.json"          # fill every "value"
op item create --vault Infra --template "$TMPDIR/item.json"
rm -f "$TMPDIR/item.json"
```

Never commit a filled template. Values never go on the command line
(`op item create … 'label=value'` lands in the shell history).

| Template | Item |
|---|---|
| `infra-telegram.json` | `Infra/Telegram` |
| `infra-fleet.json` | `Infra/Fleet` |
| `infra-shell-secrets.json` | `Infra/Shell Secrets` |
| `livesync.json` | `Infra/LiveSync-Noxys`, `Infra/LiveSync-Jsoyer` (set the title) |
