# Secrets runbook: 1Password vaults, Connect and `secret-read`

How unattended reads of 1Password work on every host, and how to operate them.
Item and field checklist: kept in the private notes repo. Generated
files (shell secrets, agent-alert, SSH config): [GENERATED_CONFIG.md](GENERATED_CONFIG.md).
Fleet consumers: [FLEET.md](FLEET.md). Host names below are placeholders
(`<host>`, `<connect-host>`); the real ones live in each host's chezmoi data.

## Fleet inventory document

Create a 1Password Document named `Fleet Inventory` in the `Infra` vault using
the current inventory file. From a checkout that still has the source inventory
and the document support, a controller can verify the copy in a temporary
directory before switching to it.

```bash
op document create dot_local/share/fleet/fleet.yml --vault Infra --title 'Fleet Inventory'
scratch="$(mktemp -d)" || exit
SECRET_READ_BIN="$PWD/dot_local/bin/executable_secret-read" \
  python3 dot_local/bin/executable_dotfiles-generated-config fleet --fleet-output "$scratch/fleet.yml" && \
  cmp -s dot_local/share/fleet/fleet.yml "$scratch/fleet.yml"
result=$?
rm -f -- "$scratch/fleet.yml"
rmdir -- "$scratch"
test "$result" -eq 0
```

`secret-read --document 'op://Infra/Fleet Inventory'` uses the configured backend
to return the original file bytes. `dotfiles-generated-config fleet` validates
the inventory and writes `${XDG_DATA_HOME:-$HOME/.local/share}/fleet/fleet.yml`
with mode `0600`. A failed read or validation preserves the last copy.

## 1. Vaults

| Vault | Content | Who reads it |
|---|---|---|
| `Infra` | Machine secrets (Telegram, Fleet, LiveSync, `Shell Secrets` machine fields) | Every configured host, read-only: Connect token, service account, or desktop app |
| `Infra-Admin` | Human admin credentials (hypervisor, routers, DNS, registrar) | People, on workstations only. Never granted to Connect, a token or a service account; never referenced by this repository. `secret-read` refuses it (exit 2) |
| `Private` | Personal secrets (personal `Shell Secrets`, mail, GPG) | Desktops with the 1Password app only (`OP_CLOUD_MODE=desktop`) |

Work items never go in `Infra`. `scripts/test_secret_refs.py` (CI) fails when:
a file outside a short allowlist references `Private`, the admin vault is referenced
as `op://...`, an `Infra` reference names a work-employer item, or a Telegram bot token,
Connect token or service-account token appears in a tracked file.

## 2. `secret-read`

The single read entry point for automation (`~/.local/bin/secret-read`, Python 3.9,
stdlib only, no `op` needed on Connect-only hosts).

```bash
secret-read op://Infra/Telegram/chat-id          # one field, value + newline on stdout
secret-read --item "op://Infra/Shell Secrets"    # whole item as JSON
printf '%s\n' REF1 REF2 | secret-read --batch    # up to 64 references, JSON per reference
secret-read --backend connect REF                # force a backend (diagnosis); vault rules still apply
secret-read --status                             # key=value lines, no secret
secret-read --install-token connect|service-account   # token on stdin, see section 6
```

Exit codes: `0` served; `2` usage, malformed or refused reference (admin vault, unknown
vault, `Private` without a desktop app, bad Connect URL); `3` no backend could serve
(unreachable, authentication, timeout, `unconfigured`); `4` item or field not found on a
backend that was reached (no fallback). In `--batch`, `0` all served, `4` partial or all
not found, `3` otherwise, `2` all refused.

Journal: `~/.local/state/secret-read/secret-read.log` (mode 0600, rotated at 256 KiB to
`.log.1`). One line per read: UTC time, backend, reference, `ok`/`fail`, reason. Never a
value or a token.

Alerts: when Connect fails, `secret-read` calls `agent-alert --category fleet` with
`fallback` (a cloud backend served instead) or `connect-down` (nothing served). At most
one alert per type per 24 hours per host, silent if `agent-alert` is not installed.
Hosts configured with `ALERTS=0` (the work laptop) never alert.

## 3. Backends and `op_backend` per host

`op_backend` is chezmoi host data with three values:

| Value | Behaviour |
|---|---|
| `connect` | 1Password Connect only. Failure is exit 3 and an alert, never a silent switch |
| `cloud` | The `op` CLI only: desktop app or service account, per `OP_CLOUD_MODE` |
| `auto` | Connect first; on failure fall back to cloud (alert `fallback`, once per 24 h) |

Defaults by profile (`.chezmoitemplates/op-backend-default`):

| Profile | Default |
|---|---|
| `mac-personal`, `fedora-desktop`, `ubuntu-desktop`, `arch-desktop`, `omarchy`, `windows` | `auto` |
| `mac-pro` (work laptop, no Connect, no alerts) | `cloud` |
| everything else (servers, Raspberry Pi, containers, toolbox, unknown) | `connect` |

The host's effective settings are rendered into `~/.config/secret-read/config`
(`OP_BACKEND`, `OP_CONNECT_HOST`, `OP_CLOUD_MODE`, `ALERTS`; no secret, never sourced).
Without that file or with an invalid `OP_BACKEND` the tool fails closed: exit 3,
`unconfigured`, no backend tried. `OP_CLOUD_MODE` is `service-account` when
`op_service_account = true`, `desktop` on desktop profiles, otherwise `none`.

**Overriding the default.** The data wins over the profile default.
- At `chezmoi init`, answer the `op_backend` question (asked once per host).
- On an existing host (init is not re-run), edit `[data]` in
  `~/.config/chezmoi/chezmoi.toml`, then apply:

```toml
[data]
    op_backend = "auto"          # auto | connect | cloud (anything else makes chezmoi fail)
```

```bash
chezmoi apply -v
secret-read --status             # confirm backend=...
```

## 4. Headless travel host (no screen, no desktop app)

A laptop or mini-PC taken on the road cannot reach Connect (tailnet only) and has no
desktop app to fall back to. Give it a read-only `Infra` service account:

1. In `chezmoi.toml` `[data]`: `op_backend = "auto"`, `op_service_account = true`
   (and `op_connect_host` as in section 5). Then `chezmoi apply`.
2. Install the service-account token from a workstation, by stdin, never argv:
   `<print-the-token> | ssh <host> secret-read --install-token service-account`
   (the token is shown once by 1Password at creation; store it in the `Infra-Admin`
   vault, or `Private` until `Infra-Admin` exists, never in `Infra`: Connect would
   then serve a token that can read all of `Infra`).
3. Check: `ssh <host> secret-read --status` shows `cloud=service-account` and
   `token_service_account=present`.

While travelling: Connect is unreachable, `auto` falls back to the service account, reads
keep working, and one `fallback` alert per 24 hours says so. Back on the tailnet: the next
read uses Connect again (`backend=connect` in the journal), with no action.

To go back to a Connect-only host: set `op_backend = "connect"` and
`op_service_account = false`, `chezmoi apply`, then delete
`~/.config/secret-read/service-account-token` on the host. Revoke the token in 1Password
if it must not exist anymore (section 6).

## 5. Connect

- Hosting is outside this repository (`connect-api` and `connect-sync` containers and the
  `1password-credentials.json` file, which never enters the repo). The server is
  authorised on the `Infra` vault only.
- It is exposed only by `tailscale serve` over HTTPS, no public port. The Tailscale ACL
  opens the HTTPS port to the hosts that need it; ACL changes are reviewed by hand.
- Each host points at it through `op_connect_host` in `chezmoi.toml`, an
  `https://<connect-host>.<tailnet>.ts.net[:port]` URL (empty = none). `secret-read`
  accepts only `https` on a `*.ts.net` name, no IP literal, and refuses redirects.
- Moving Connect to another machine (for example a new server) changes one datum on each
  host, `op_connect_host`, then `chezmoi apply`. Nothing changes in the repository.

## 6. Tokens

**Connect token** (one per host): create it in 1Password, read-only, `Infra` only, named
after the host. Install from a workstation by stdin:

```bash
op read <token-ref> | ssh <host> secret-read --install-token connect
```

The command validates the form and writes `~/.config/secret-read/connect-token` with mode
0600 atomically. With a TTY it prompts without echo. The token never appears in argv, the
journal or the process list. The tool refuses a token file that is a symlink, not owned by
the user, or readable by group/other (`token-perms`).

**Service-account token**: same command with `service-account`
(file `service-account-token`), read-only, `Infra` only.

### Enrolling hosts in bulk: connect-enroll

`connect-enroll` (`~/.local/bin/connect-enroll`) runs the manual procedure above on several
hosts from an admin workstation: it creates one token per host (`op connect token create`,
`Infra`, read-only) and pipes it straight into `secret-read --install-token connect` over ssh
(never in argv, env, output or a local file), sets `op_connect_host` under `[data]` of the
host's `chezmoi.toml` (backup first, never duplicated, an existing value is kept unless
`--force-url`), runs `chezmoi apply` on the secret-read config and checks that
`secret-read --status` shows `connect=ok`.

```bash
op signin                                  # admin sign-in, once (exit 2 if missing)
connect-enroll --server <connect-server> --url https://<name>.<tailnet>.ts.net[:port] --dry-run --all
connect-enroll --server <connect-server> --url https://<name>.<tailnet>.ts.net[:port] <host> [<host> ...]
```

`CONNECT_SERVER` and `CONNECT_URL` replace the flags. `--all` takes every Linux/macOS host (including OpenMediaVault `omv` hosts, which run chezmoi) of
`fleet.yml` (Windows and appliances are `skipped (unsupported)`; a host tagged `excluded` or
`no-connect` is `skipped (excluded)`). It is idempotent: a host with a token and `connect=ok` is
`already enrolled` (no token created); a host with a token but a missing URL only gets the URL
step (`url fixed`). One result line per host, exit 1 if any is `FAILED (<step>)`; a failure
after the token was created says so, and that token must be revoked in 1Password.

It needs an interactive admin 1Password session, so it is deliberately **not** wired into
chezmoi-autoupdate or sysup: run it by hand, once per new host.

**Revocation or rotation**: revoke the host's token in 1Password (Connect access tokens or
service-account page), create a new one, reinstall it with the same command, then
`secret-read --status`. Revoking one host never affects the others because tokens are per
host (a service account used by several hosts is the exception: rotate and reinstall on each).

**Leak**: revoke the token first, then reinstall; review the journal for the host
(`secret-read.log`) and the 1Password activity log; rotate the secrets that token could read
if exposure is plausible. A leaked Connect token is useless off the tailnet, but treat it as
compromised.

## 7. Local MCP tokens (`~/.config/mcp-keys/`)

Bearer tokens for tailnet MCP servers (such as `obsidian-<vault>` and `proxmox`) are
never stored in 1Password automation templates or the dotfiles repository:

- `mcp-add` reads the token from stdin (or `$MCP_KEY`) and stores it in
  `~/.config/mcp-keys/<name>.key` (plus `<name>.url`), mode `0600` inside a `0700`
  directory.
- `dotfiles-generated-config secrets` reads `~/.config/mcp-keys/*.key` (regular files
  only, never symlinks; an unreadable key file aborts without modifying existing files)
  and exports `export MCP_<NAME>_TOKEN='...'` (single-quoted, `umask 077`, mode `0600`)
  into `~/.zsh/secrets.zsh` and `~/.bash/secrets.bash` alongside the 1Password exports.
- Env-capable AI CLIs read `MCP_<NAME>_TOKEN` from the shell environment (chezmoi-managed
  `opencode.json` reads `{file:~/.config/mcp-keys/<name>.key}` directly). GUI-launched
  Cursor keeps a literal `0600` token in `~/.cursor/mcp.json`. See
  [MCP_SERVERS.md](MCP_SERVERS.md).

## 8. Diagnosis

```bash
secret-read --status
```

prints `backend`, `connect_host`, `connect` (`ok`, `unreachable`, `auth` or
`unconfigured`), `cloud` (`desktop`, `service-account`, `none`), `session`,
`token_connect`, `token_service_account` and `last` (last journal line). Read the journal
for per-reference reasons (`unconfigured`, `auth`, `token-missing`, `token-perms`,
`token-invalid`, `unreachable`, `not-found`, `refused-vault`, `bad-ref`, `bad-url`,
`no-session`, `signin-required`).

- `unconfigured`: no `~/.config/secret-read/config`, an invalid `OP_BACKEND`, or
  `connect` selected without `op_connect_host`. Run `chezmoi apply`; check `[data]`.
- `auth` / `token-missing`: no Connect token file yet; install it (section 6).
- `token-perms`: fix the file mode to 0600 and ownership, or reinstall.

**Mixed machine over SSH (desktop app on a remote workstation).** The desktop app signs a
terminal in through the `op` CLI. Once per workstation, add the account:
`op account add`. In each SSH session before reading, run `eval "$(op signin)"`.
Without it `secret-read` stops with `signin-required` (it prints the hint
`eval "$(op signin)"`) and, with no controlling terminal (cron, timers), with `no-session`:
unattended jobs must use Connect or a service account, not the desktop app.

## 9. Rollout (cut-over)

Order matters; do not skip the canary.

1. CI green on the branch under test (or on `main` once merged).
2. Canary `<canary-host>` (pause chezmoi-autoupdate, check out the branch under test (or `main` once merged) in the
   source `chezmoi` actually reads): `chezmoi apply`, `secret-read --status`,
   `secret-read --backend connect op://Infra/Telegram/chat-id`, then `--backend cloud` if
   a service account is configured. Check the journal and `ps` for leaks.
3. Stop Connect: `<canary-host>` on `connect` gives exit 3, generated files unchanged (checksums),
   one `connect-down` alert. Switch `<canary-host>` to `auto` with a service account: fallback,
   one `fallback` alert, none on the second run. Restart Connect: `backend=connect`.
4. A macOS workstation on `auto` (Connect, then desktop app with biometrics).
5. A fleet master: `fleet notify-test`, `fleet check` on a router/Home Assistant host.
6. Merge to `main`; chezmoi-autoupdate deploys. Follow `secret-read --status` host by
   host and fix any `unconfigured`.
7. After 7 days without an unexpected alert and with every host configured: delete the
   `Private` copies of the machine items (`Telegram`, `Fleet`, machine fields of
   `Shell Secrets`) and verify in the journal that no host still reads `Private` for them.
8. Windows: rebuild the `TELEGRAM_TOKEN_FILE` from `op://Infra/Telegram/bot-token` if the
   token rotates (procedure in [FLEET.md](FLEET.md)).
