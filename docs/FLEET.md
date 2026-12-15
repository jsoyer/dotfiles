# Fleet Updates (`fleet`)

Update every machine of the tailnet from one command, by phases, with a canary,
holds, reports and Telegram notifications. Source of truth: the code in
`dot_local/bin/executable_fleet` (wrapper), `dot_local/share/fleet/lib/*.py`
(orchestrator, bootstrap, API clients), `dot_local/share/fleet/agent/fleet-agent.sh`
(agent). The inventory comes from the `Fleet Inventory` document in the
`Infra` vault. The repo includes `dot_local/share/fleet/fleet.example.yml` as a
fictional example. The spec and sprint notes are kept in the private notes repo.

Status of this document: covers Linux hosts, appliances (OMV, PiKVM, Proxmox,
OPNsense, Home Assistant, guardians) and workstations (Windows, macOS, WSL, pull mode,
see [Workstations](#workstations-windows-macos-wsl-and-pull-mode)). Workstations stay
`unsupported` until their agent is installed and `ssh_user` is set in `fleet.yml`.
Everything is tested in simulation; first real runs are still pending (see
[Manual actions for Jerome](#manual-actions-for-jerome)).

## Architecture in one minute

- Two **masters** (see `masters:` in `fleet.yml`) run the orchestrator. Any other machine is a
  **console**: it hands the command over to a master by SSH (the master of the
  targets' site first, then the other one).
- Each target runs a **forced-command agent** (`/usr/local/libexec/fleet-agent`,
  `root:root 0755`). The masters' SSH key is restricted: `restrict,command="..."`.
  The agent accepts exactly six verbs (see below), nothing else.
- Hosts without an agent (OPNsense, Home Assistant) are driven through their HTTP API
  by the master (tailnet only, credentials read from 1Password at run time).
- `fleet.yml` lists the hosts; it is validated on every run (a bad value rejects the
  whole file).

## Controller inventory

On current masters, Chezmoi refreshes the local inventory after applying the
secret-read configuration. A new controller or operator console can opt in by
setting `fleet_controller = true` under `[data]` in its local Chezmoi config.
On Unix, run `dotfiles-generated-config fleet` to refresh it immediately.
Fleet reads `~/.local/share/fleet/fleet.yml` by default. `XDG_DATA_HOME`,
`FLEET_DIR` and `FLEET_YML` can override the default location. To edit the
original document, see [the Secrets runbook](SECRETS.md#fleet-inventory-document).

## History epoch

`fleet check` displays the last successfully applied `history_epoch` when the
agent has one. Run reports also include it when collected from an updated
agent. Check the epoch on each reachable Chezmoi host before rewriting shared
history. The automatic recovery conditions are documented in
[Maintenance](MAINTENANCE.md#history-rewrite-recovery).

## Prerequisites

Everywhere: Tailscale up, `python3` (3.9+ is enough, stdlib only), `ssh`, `bash`.
On masters additionally: `tailscale` CLI, `rsync` (state sync to the other master),
`secret-read` (Telegram settings, API credentials, public keys: all read from the 1Password
vault `Infra`; one `secret-read --batch` call per run, served from an in-memory cache).
The expected items and fields are described in [SECRETS.md](SECRETS.md).

| Kind | Agent install | Prerequisites on the host |
|------|---------------|---------------------------|
| `chezmoi-linux` | chezmoi (`run_after_install-fleet-agent`) | passwordless sudo for the `sysup` commands (`/etc/sudoers.d/sysup`, `run_always_install-sudoers-sysup`), `~/.local/bin/sysup`, `op` signed in at apply time so the master keys are written |
| `proxmox` | chezmoi, same as above | same; agent detects `pveversion`; `critical: true` |
| `guardian` | chezmoi, same as above | same; updated only if the rest of its site is healthy |
| `chezmoi-linux` / `proxmox` / `guardian` with `tags: [no-chezmoi]` | `fleet bootstrap HOST --user U --apply` (apt profile, see [Hosts without chezmoi](#hosts-without-chezmoi-tag-no-chezmoi)) | Debian family (Debian, DietPi, Proxmox VE: `apt-get` present); root or NOPASSWD sudo for the first bootstrap; the kind's behaviour (critical, site health, phase 2) is unchanged |
| `omv` | `fleet bootstrap HOST --user U --apply` | first bootstrap needs root or NOPASSWD sudo; `omv-upgrade` present |
| `pikvm` | `fleet bootstrap HOST --user U --apply` | root or NOPASSWD sudo for the first bootstrap; `rw`, `ro`, `pikvm-update`; cloudflared at `/usr/local/bin/cloudflared` (optional) |
| `opnsense` | none (API only) | dedicated API user (see checklist), `critical: true` |
| `homeassistant` | none (API only) | dedicated non-owner user + long-lived token |
| `chezmoi-macos` | by hand (see [macOS](#macos)) | Unix agent + `sysup`; native automatic updates on; `ssh_user` set in `fleet.yml` (otherwise `unsupported`) |
| `windows` | `fleet-bootstrap.ps1` as Administrator (see [Windows](#windows-fleet-agentps1-fleet-bootstrapps1-powershell-51)) | PowerShell 5.1 (the bootstrap installs OpenSSH Server); SSH and task users are local admins; `ssh_user` set in `fleet.yml` (otherwise `unsupported`) |

Allowed `site` values: `dijon nice garage cloud mobile`. `critical` must be `true` if
and only if the kind is `opnsense` or `proxmox` (the validator enforces it).

## Installation

1. `chezmoi apply` on every master and Linux target. It installs `fleet`
   (`~/.local/bin/fleet`), the library (`~/.local/share/fleet/`), the user timer
   `fleet-reminder.timer` (`dot_config/systemd/user/`) and, on Linux with sudo,
   the agent (see below). The `fup` alias (`fup='fleet up'`) comes with the shell
   config.
2. Create the 1Password item (see the checklist) so the install script can write the
   masters' public keys into `~/.ssh/authorized_keys` of every Linux target.
3. For OMV and PiKVM, bootstrap by hand (dry run first):

   ```bash
   fleet bootstrap <host> --user admin            # dry run: renders and validates only
   fleet bootstrap <host> --user admin --apply    # shows everything, asks to type the host alias
   ```

   Then set `ssh_user:` for that host in `fleet.yml` and run `fleet check <host>`.
   Linux hosts without chezmoi (tag `no-chezmoi`) are bootstrapped the same way, see
   [Hosts without chezmoi](#hosts-without-chezmoi-tag-no-chezmoi).
4. Generate a dedicated ed25519 key per master, store the **public** halves in
   1Password. The `fleet` wrapper uses `~/.ssh/fleet_ed25519` when it exists and
   `FLEET_SSH_IDENTITY` is unset; set `FLEET_SSH_IDENTITY` only for another path.

### What the chezmoi script does (Linux)

`.chezmoiscripts/03-configure/run_after_install-fleet-agent.sh.tmpl`: installs the
agent root-owned, enables lingering, and rewrites the `fleet-master-*` lines of
`~/.ssh/authorized_keys`. See `docs/CHEZMOISCRIPTS.md`. It never fails `chezmoi apply`
(exit 0 everywhere). It is `run_after_` (every apply, after the targets) and self-healing: a silent fast path (agent
current and every master line present, no sudo, no secret read), otherwise it retries what is
missing on each apply, printing at most one stderr line when work is deferred.

## Commands

```
fleet ping   [host[,host]...]
fleet check  [host[,host]...]
fleet up     [HOST ...] [-l SELECTOR] [--dry-run] [--critical] [--no-canary]
fleet reboot --pending [HOST ...] [-l SELECTOR] [--critical] [--dry-run]
fleet packages [HOST ...] [-l SELECTOR]
fleet report [--last | --run ID]
fleet logs   [HOST ...] [-l SELECTOR] [--run ID]
fleet changes HOST [--since DATE]
fleet hold   HOST ... --reason TEXT --until DATE
fleet unhold HOST ...
fleet holds
fleet reminder
fleet pin-keys [HOST ...] [--quiet] [--if-master]
fleet bootstrap HOST --user U [--apply] [--path NAME=/abs/path]
fleet help | -h | --help
```

A host argument that is unknown is an error (exit 2), never "everything".
Targets are handled one after the other for `ping`/`check`.
`check` reports `failed` when SSH runs `check` in the remote shell and returns
command-not-found (exit 127). Verify that the agent is installed and the Fleet SSH key
invokes it via its forced command. After bootstrapping with an ordinary login key,
unset the temporary `FLEET_SSH_IDENTITY` override to use the default Fleet key.

| Command | What it does |
|---------|--------------|
| `ping [hosts]` | Local to the wrapper, not an agent verb. Tailscale state, then an SSH connection is opened **without authenticating** (host key verified), so the agent is never invoked. Prints `offline`, `unreachable` or `ok`. Exit 1 if any host is unreachable. Takes plain aliases (comma lists), **not** selectors. |
| `check [hosts]` | Calls the agent verb `check` (read-only: pending packages, health, reboot state). Prints `packages=N reboot=yes/no (reason)`. Hosts without `ssh_user` get the agent-less probe below (kinds with no probe port still print `unsupported`). Exit 1 on `failed`, `degraded`, `unreachable`. Plain aliases only. |
| `up` | Update by phases (below). No target = the whole fleet minus the other master. |
| `reboot --pending` | Restarts only hosts reporting a pending reboot, **one at a time, one confirmation each**. `--pending` is mandatory (without it: exit 2). Waits 15 min (30 for critical hosts) for the host to come back. Skips the current master (restart it by hand), critical hosts without `--critical`, and API hosts. |
| `packages [hosts]` | Collects the read-only package-layer report of each target (agent verb `packages`, Unix agents only: `chezmoi-linux`, `chezmoi-macos`, `guardian`, `proxmox` with an `ssh_user` and without the `no-chezmoi` tag; the current master is queried locally). No target = every host. Prints `alias status package_profile legacy managers=N` (`unsupported` for other kinds and for Windows, `unreachable` when there is no answer) and writes `~/.local/state/fleet/packages/<UTC time>/<alias>.json` (directory 0700, files 0600, outside the repository). Never notifies, never holds, takes no run lock. Exit 1 when a host that answered reports `failed`; exit 2 when no target can receive the verb (for example `-l kind=windows`). Windows and the work Mac: run `package-plan report --json` by hand. |
| `report` | No option: lists the last 20 runs. `--last`: renders the latest run. `--run ID`: renders a given run. |
| `logs [hosts]` | Raw log of a host from the latest run that has one (or `--run ID`). A target is required. |
| `changes HOST` | Package changes of a host across runs; `--since` taking `YYYY-MM-DD` or ISO8601. |
| `hold HOST... --reason R --until D` | Skip these hosts (status `held`) until the date. Both options mandatory; date is `YYYY-MM-DD` or ISO8601. Synced to the other master; a failed sync prints a warning and exits 1. |
| `unhold HOST...` | Lift a hold. |
| `holds` | List active holds. |
| `notify-test [--event E]` | Sends a `[TEST]`-prefixed notification, built by the real builder from dummy data, to every configured channel. `E` is `summary` (default), `stale`, `not-back`, `refused`, `pull` or `reminder`. Prints one line per channel (`channel=telegram result=sent`; results are `sent`, `queued` or `bad`); exit 1 if a channel did not deliver. Masters only. |
| `reminder` | Notification reminder if no `fleet up` ran for 14 days (reads history only, opens no connection). Masters only. Run daily by `fleet-reminder.timer`. |
| `pin-keys [hosts]` | Records the SSH host key of every host fleet reaches by SSH (`ssh_user` set, not an API-only kind) whose key is not yet in `~/.ssh/known_hosts` (`FLEET_KNOWN_HOSTS` overrides), so `check`/`up` stop failing with "No ED25519 host key is known". Trust on first use over Tailscale: for a peer that Tailscale reports online, `ssh-keyscan -t ed25519` runs against its Tailscale address from `tailscale status --json` (used only if the peer's MagicDNS label equals `tailnet_name` and the address is in the tailnet ranges), and the key is appended under the exact name ssh looks up: `tailnet_name` on port 22, `[tailnet_name]:port` when the ssh config sets another `Port` (read with `ssh -G` for the same `user@tailnet_name` target; a `HostKeyAlias` is pinned as-is, never bracketed; if `ssh -G` fails, port 22 is assumed), and the scan uses that port. Never replaces or removes an entry: a host with any key already known is left alone, and a scanned key that differs from a known ed25519 key is reported `mismatch` (nothing written, exit 1). One line per alias: `pinned`, `known`, `offline`, `mismatch` or `failed <reason>`; addresses and the tailnet domain are never printed. Exit 0 unless a mismatch (1) or a hard error such as Tailscale unavailable (2). Writes under a lock, file mode 0600. `--quiet` hides `known`/`offline`; `--if-master` is a silent no-op off the masters and otherwise always exits 0 (problems go to stderr); the whole run is bounded by a 90 s deadline (`FLEET_PINKEYS_DEADLINE`), with no dependency on GNU `timeout`. Run automatically by `chezmoi-autoupdate` (phase B3) on the masters only, failures logged and never fatal. |
| `bootstrap HOST` | Install the agent outside chezmoi: `omv`, `pikvm`, and hosts tagged `no-chezmoi`. See below. |

### `up` details

- Options: `-l/--label SELECTOR` (repeatable), positional `HOST...` (same syntax as
  selectors), `--dry-run` (prints the plan: no lock, no `op read`, no connection),
  `--critical` (also update critical hosts, with a warning + confirmation each),
  `--no-canary` (do not run canaries first and do not block on a failed canary).
- Phases: **1** `chezmoi-linux chezmoi-macos omv pikvm windows` in parallel (global
  cap `parallel.total` = 10, per site `parallel.per_site` = 4); **2** Home Assistant,
  guardians and hosts tagged `infra`/`site-router` (the hypervisor included), serially.
  Then **critical** hosts (OPNsense first, then
  the hypervisor) only with `--critical` and a typed `y`; the **current master** is
  always last, updated locally.
- Canary: hosts with `canary: true` run first inside a stage. If a canary ends
  `failed`, `degraded` or `timeout`, the other hosts of the same kind are `skipped`
  ("canary failed for kind ...").
- A guardian is skipped (`site degraded`) unless at least one other non-guardian host
  of its site is reachable.
- Updates are detached on the target; the master polls with the `report` verb until
  the per-kind timeout (`timeouts:` in `fleet.yml`, host override `timeout_min`).
- Exit codes: 0 all good, 1 if any host is `failed`/`degraded`/`unreachable`/`timeout`,
  2 usage/selector/inventory error, 3 another run in progress (a lock per master).
- Notifications (every configured channel): one summary per run (priority 2, or 4 if something failed),
  a "refused" alert when an agent refused a call (5), "stale" when a host has had no
  success for more than 30 days (4).

### Console vs master

On a machine that is not a master, `up`, `reboot`, `report`, `logs`, `changes`, holds
and `reminder` are re-run on a master with `ssh -t` (the master of the first target's
site per `master_priority`, e.g. site `nice` -> its own master; otherwise the first master in `master_priority`, failing
over to the other). `--dry-run` on a console prints the plan locally. If no master
answers: `fleet: no master reachable`, exit 1. `ping` and `check` run from wherever
you are.

### Console keys

A workstation (for example a laptop) can open a shell on a master with its own key,
without the 1Password SSH agent, to run `fleet` there unattended. Add one line per console to
`dot_local/share/fleet/console-keys`: `<alias> ssh-ed25519 <public-key-blob>` (public keys only).
`.chezmoiscripts/03-configure/run_onchange_after_install-fleet-console-keys.sh.tmpl` then adds, on the
masters only (hostname listed in `masters:`), one line to `~/.ssh/authorized_keys`:

```
from="100.64.0.0/10,fd7a:115c:a1e0::/48",no-agent-forwarding,no-X11-forwarding,no-port-forwarding ssh-ed25519 <blob> fleet-console <alias>
```

No forced command (the console needs a shell); `from=` limits it to Tailscale addresses. It is
additive: an existing line with the same key is left alone, a changed key for the same alias
replaces only that alias's line, every other line (fleet forced-command keys, personal keys) is
untouched, and a removed alias is NOT revoked automatically (delete its line by hand). Atomic
write, always exit 0. Then point the console at the key: `FLEET_SSH_IDENTITY=~/.ssh/id_ed25519`.
Replay after a change: `chezmoi apply` (the script re-runs when the key list changes).

### `bootstrap` details

`fleet bootstrap HOST --user U [--apply] [--path NAME=/abs/path]`

- `--user` (required): the account on the target that runs the agent.
- `--apply`: apply after review and an explicit confirmation (type the host alias on a
  terminal; no terminal = declined). Default is a **dry run**.
- `--path NAME=/abs/path` (repeatable): use this absolute path for a program instead of
  `command -v` on the target.
- Only `omv` and `pikvm` kinds, and `chezmoi-linux` / `proxmox` / `guardian` hosts tagged
  `no-chezmoi` (apt profile; the same kinds without the tag are refused: chezmoi installs
  their agent). Pins the target ed25519 host key (fingerprint shown),
  resolves tool paths with a fixed `PATH`, requires every resolved path and parent to
  be root-owned and not group/other-writable, renders and `visudo -cf`-validates the
  sudoers fragment, then stages and verifies sha256 on the target before renaming.
  Installs `/usr/local/libexec/fleet-agent`, `/etc/sudoers.d/fleet-agent`, the
  `authorized_keys` lines. PiKVM: applied inside one `rw` window, `ro` restored by a trap.
- Closed sudo lists: `omv`: `omv-upgrade`, `systemctl reboot`. `pikvm`: `rw`, `ro`,
  `pikvm-update`, `/usr/local/bin/cloudflared update`,
  `systemctl restart cloudflared`, `systemctl reboot`. apt profile:
  `/usr/local/libexec/fleet-apt-upgrade` (no argument), `systemctl reboot`.
- First bootstrap privileges: the apply script runs `sudo -n` over a non-interactive ssh, so
  the `--user` account must be root or have NOPASSWD sudo at that moment. There is no sudo
  password prompt, even from a terminal (it fails fast with `sudo: a password is required`).
  Afterwards the account only has the closed list.
- Refuses when a public key is missing from 1Password, or the fragment is invalid.
- **1Password preflight.** Before any key is read (and, with `--apply`, before any ssh
  work) bootstrap asks `secret-read --status` which backend would answer, and in a
  terminal session on the desktop app it also runs `op whoami`. Connect and
  service-account credentials are removed from that `op` environment. `FLEET_SECRET_READ`
  overrides the `secret-read` path. A dry run prints the findings as
  `fleet bootstrap: <what failed>: <cause>. Next: <command>` and carries on; `--apply`
  stops with the same line before any ssh work.
- **ssh failures.** An ssh that fails on its own (rc 255: host key not pinned or changed, key
  auth refused, timeout) is reported as `ssh to <target> failed (rc 255): <first stderr line>.
  Next: reproduce with ssh -o BatchMode=yes ... <target> true`, not as a missing program.
  A program really absent on the target says `<name> not found on the target (command -v)`
  with `Next: ... --path NAME=/abs/path`.
- **Per-master key classes** (the key value is never printed):

  | Class | Meaning | Next |
  |-------|---------|------|
  | `ok` | A valid `ssh-ed25519` key was read | none |
  | `not-signed-in` | 1Password is unusable here, no key was read | Desktop terminal runs `eval $(op signin)`. For Connect, use `secret-read --status` and the checks below. For a service account with a bad token, run `secret-read --install-token service-account`. |
  | `missing` | The field is absent or empty | overwrite `public-key-<master>` in `op://Infra/Fleet` |
  | `malformed` | The value is not `ssh-ed25519 <key>` | overwrite `public-key-<master>` in `op://Infra/Fleet` |

  `not-signed-in` is one message for the host (`cannot read the master public keys for
  HOST: 1Password is not usable on THIS-MACHINE (cause). Next: ...`); `missing` and
  `malformed` are one line per master. A service account never needs `op whoami`: a
  present token is enough.
- **Connect troubleshooting.** `secret-read --status` probes `/heartbeat` and the
  authenticated `/v1/vaults` endpoint. If it reports `connect=unreachable`, test the
  displayed `connect_host` from the bootstrap machine with `tailscale status` and
  `curl --noproxy '*' --fail --max-time 8 -o /dev/null "${connect_host}/heartbeat"`
  (set `connect_host` to that URL first). A successful heartbeat confirms the HTTPS path.
  If the probe still fails, inspect the Connect API and its proxy.
  For `connect=auth` (HTTP 401 or 403), check the token and its vault access.
  For `connect=unconfigured`, check the URL and the reported `token_connect` status.
  If the token is missing or needs replacement, use `secret-read --install-token connect`.
- **Locked app.** In a desktop GUI session the `op whoami` probe is skipped on purpose (it
  would pop an unlock prompt), so a locked 1Password app looks like a missing key. In that
  case the line reads `could not tell a missing key from a locked 1Password app (missing).
  Next: unlock the 1Password app and rerun; if it is unlocked, check the item
  op://Infra/Fleet/public-key-<master>`. When the probe ran and succeeded, the plain
  `missing` line is shown.
- **`secret-read` unusable.** If `secret-read` is not on `PATH`, or its config is missing,
  invalid or not owner-only (`--status` reports `backend=unconfigured`), the cause is
  `secret-read is not configured ... or its status is unreadable` with
  `Next: secret-read --status`. No master is then listed as `missing`.
- `--apply` applies nothing unless every master is `ok` (no ssh/scp work, no
  confirmation prompt otherwise); a dry run only warns
  (`fleet bootstrap: WARNING: no usable public key in 1Password for: ...`).

### Hosts without chezmoi (tag `no-chezmoi`)

Some Debian-family hosts of kind `chezmoi-linux`, `proxmox` or `guardian` have no chezmoi, so
no `sysup`, no `/etc/sudoers.d/sysup` and no agent from `run_after_install-fleet-agent`. Mark
them in `fleet.yml` with the tag `no-chezmoi` (kept with their other tags; the validator
accepts it on those three kinds only). The tag:

- lets `fleet bootstrap` install the agent with the **apt profile**: the agent, the masters'
  `authorized_keys` lines, and a root-owned helper `/usr/local/libexec/fleet-apt-upgrade`
  (`dot_local/share/fleet/agent/fleet-apt-upgrade.sh`, sha256 verified on the target before it
  goes live). The helper takes no argument and runs, non-interactively, `apt-get update`,
  `apt-get dist-upgrade -y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold`,
  `apt-get autoremove -y` (the same steps as `sysup`'s apt branch; it never reboots). The
  sudoers fragment `/etc/sudoers.d/fleet-agent` is exactly:

  ```text
  Defaults:<user> !requiretty
  <user> ALL=(root) NOPASSWD: /usr/local/libexec/fleet-apt-upgrade ""
  <user> ALL=(root) NOPASSWD: /usr/bin/systemctl reboot
  ```

  (`""`: no argument accepted; the `systemctl` path is the one resolved on the target.)
  `apt-get` must exist on the target (resolved and ownership-checked, never granted).
- makes the agent's `update` run `sudo -n /usr/local/libexec/fleet-apt-upgrade` when that
  helper exists, instead of `sysup` (failure reason `apt_upgrade_exit_<rc>`). `check`,
  `reboot-status`, `reboot` and the Proxmox `vm:` lines are unchanged.
- takes the host out of the package-layer rollout: `fleet packages` prints `unsupported`
  for it without calling it (its agent would answer `unsupported package-plan-missing`), and
  `scripts/package_rollout.py map` classifies it `no-chezmoi` (never `missing-report`), so the
  "all reports in" gate does not wait for it.

Tagged hosts and their bootstrap (dry run first, then `--apply`; run from a master with
1Password usable):

```bash
fleet bootstrap proxmox-host --user jeromesoyer            # proxmox, critical: true kept
fleet bootstrap linux-host --user jeromesoyer       # chezmoi-linux
fleet bootstrap runner-host --user runner               # chezmoi-linux, also no-connect
fleet bootstrap guardian-a --user dietpi         # guardian (canary), site health kept
fleet bootstrap guardian-b --user dietpi         # guardian, site health kept
# review the output, then the same command with --apply, and `fleet check HOST`
```

Prerequisites: the `--user` account exists, is root or has NOPASSWD sudo for the first run
(check with `ssh HOST sudo -n true`; DietPi's `dietpi` account usually has it; elsewhere add a
temporary NOPASSWD rule and remove it after the bootstrap), and the master can ssh to it with a key (the bootstrap uses `BatchMode=yes`).
If a host later gets chezmoi, remove the tag: `sysup` then takes over only after the helper is
removed (`/usr/local/libexec/fleet-apt-upgrade`), since the agent prefers the helper.

## Selectors

Used by `-l` and by positional hosts of `up`, `reboot`, `logs`, `hold`, `unhold`.

| Syntax | Meaning |
|--------|---------|
| `alias` | One host |
| `site=<site>` | `dijon nice garage cloud mobile` |
| `kind=<kind>` | `chezmoi-linux chezmoi-macos omv pikvm homeassistant opnsense proxmox windows guardian` |
| `tag:<tag>` | A tag of `fleet.yml` (`infra`, `site-router`) |
| `@<group>` | A group of `fleet.yml` (`masters nas homeassistant guardians macs`) |
| `a,b` or several tokens | Union |
| `!x` | Exclusion, applied after the union |

An unknown term is an error even inside a union; a selector matching nothing is an
error (exit 2) and never falls back to the whole fleet. `!x` alone is also an error:
write `site=dijon,!x`. Example: `fleet up -l 'kind=omv,!omv-example' --dry-run`.

## Agent-less probe (`fleet check`)

Hosts with no agent (`omv`, `homeassistant`, `pikvm`, `opnsense` without `ssh_user`)
get a secret-free, read-only probe instead of `unsupported`: the Tailscale state
already read by fleet, then for online peers one TCP connect (3 s timeout) to the
tailnet address on a fixed port (`homeassistant` 8123, `opnsense` 443, `pikvm` 443,
`omv` 80). No key, token or inventory field is involved.

| Status | Meaning | Exit |
| --- | --- | --- |
| `reachable` | the port accepted a connection | 0 |
| `unreachable` | port closed/timed out, or peer absent from Tailscale | 1 |
| `offline` | Tailscale reports the peer down (no connect tried) | 0 |

Every detail says `no update info: agent-less kind`: this only proves the service
answers, never that the host is up to date. A kind with no port in the table keeps
`unsupported`.

## Statuses

Decided by an agent: `started` (detached update launched, job id returned), `running`
(an update is in progress), `updated` (packages were upgraded), `up-to-date` (nothing
pending), `degraded` (updated but health got worse: new failed unit, new unhealthy
container, critical service down, `/` under 10 percent free; also an API host whose
final check failed), `failed` (update or check failed, invalid or refused agent
answer), `busy` (another update holds the lock, agent exit 3), `skipped` (deliberately
not done: canary failed for the kind, guardian site degraded, no reboot pending, critical without
`--critical`, declined confirmation), `unsupported` (no package manager, or no agent
for this kind yet).

Decided by the master only: `offline` (Tailscale says the peer is down, no connection
tried), `unreachable` (peer online but SSH fails, no answer, or not in `tailscale
status`), `timeout` (job not finished within the kind timeout, or the host did not come
back after a reboot), `held` (active hold).

Counted OK: `updated`, `up-to-date`. Counted bad (exit 1): `failed`, `degraded`,
`unreachable`, `timeout`.

## Agent

The agent is reached only through the forced command. Verbs (exactly one, no argument;
anything else exits 1 with `fleet-agent: refused` and is logged):

| Verb | Effect |
|------|--------|
| `check` | Read-only: pending packages, health, conflicts, reboot state. Proxmox: includes `vm:` lines when `qm list` is allowed. |
| `update` | Starts a detached update (`systemd-run --user`, `nohup` fallback) and returns `started` + job id. Kind-specific branches: OMV (`omv-upgrade`), PiKVM (`rw` window, cloudflared with rollback, then `pikvm-update` last because it reboots), generic (`sudo -n /usr/local/libexec/fleet-apt-upgrade` when that bootstrap helper exists, otherwise `sysup`). |
| `reboot-status` | Is a reboot required (needs-restarting, `reboot-required`, newer kernel). |
| `reboot` | Reboots only if required (exact sudoers command). |
| `report` | Final or current state of the last update job, from disk. |
| `packages` | Read-only, Unix agents only (the Windows agent does not have it). Runs exactly `$HOME/.local/bin/package-plan report --json` (stdin `/dev/null`, no sudo, 60 s timeout) and wraps the `package-report/1` object in one JSON line with status `reported`; `unsupported` (`package-plan-missing`) when the tool is absent; `failed` with `report-timeout`, `report-error`, `report-too-large` (over 64 KiB) or `report-invalid`. Touches neither the update lock nor the jobs. |

Output: one JSON line (schema v1). Exit codes: 0 success, 1 refused, 2 update failed,
3 busy. Critical services are read on the target from
`~/.config/fleet-agent/critical-services` (one unit name per line; `fleet.yml`
`critical_services` is **not** deployed there yet).

## Workstations (Windows, macOS, WSL) and pull mode

Workstations are low priority: often off, historically updated by hand. Nothing below
has been applied to a real machine; every item is a draft for review.

### Windows (`fleet-agent.ps1`, `fleet-bootstrap.ps1`, PowerShell 5.1)

Same five verbs (`check update reboot-status reboot report`; `packages` is Unix-only), same JSON v1, same
statuses and exit codes (0/1/2/3) as the Unix agent. `ping` is not an agent verb.

- **Bootstrap** (once, elevated PowerShell on the PC; public keys come from
  `op://Infra/Fleet/public-key-<master>`, the script reads no secret):
  `.\fleet-bootstrap.ps1 -MasterKey @{ master-a = 'ssh-ed25519 AAAA...'; master-b = '...' } [-EnablePull]`.
  It installs OpenSSH Server (service automatic), limits port 22 to `100.64.0.0/10`
  (the stock OpenSSH rule is disabled), installs the agent in `C:\ProgramData\fleet-agent`
  (ACL Administrators + SYSTEM only; staged, hash-verified, then moved), writes
  `administrators_authorized_keys` with `restrict,command="powershell.exe ... -File <agent>"`
  (same ACL; non-fleet lines are kept), creates the Event Log source `fleet-agent` and the
  scheduled tasks, and reports whether winget is present.
- **Bootstrap hardening** (all checked before anything is trusted):
  - `-SshUser <account>` is required: it becomes `AllowUsers <account>` in `sshd_config`, so every
    other account (including other administrators) can no longer log in over SSH. Pass the
    account the masters connect as. `-SshUser` must itself be a local Administrator (keys live in
    `administrators_authorized_keys`), and so must `-TaskUser` (default: the current account;
    `-RunLevel Highest`, admin-only state dir); both are compared by SID against the
    Administrators group (ADSI fallback for orphaned/AzureAD members), else the script stops.
  - The agent directory (`C:\ProgramData\fleet-agent`) is refused when it already exists with an
    owner other than BUILTIN\Administrators / NT AUTHORITY\SYSTEM, or when it or any ancestor is
    a reparse point (junction / symlink). The owner is then set to Administrators, inheritance
    is disabled, only Administrators + SYSTEM get FullControl, recursively on existing children
    (a child reparse point is refused). `Assert-AclAdminOnly` re-checks owner, reparse points
    and ACL entries. This covers the state dir, `pull.conf` and the token file as well.
  - Firewall: TCP 22 from `100.64.0.0/10` **and** only on the `Tailscale` network interface
    (the script stops if no adapter has that name); the rule is replaced by name (idempotent).
  - `sshd_config`: backed up as `sshd_config.fleet-bak-<timestamp>`, then `PasswordAuthentication no`,
    `KbdInteractiveAuthentication no`, `AllowUsers <SshUser>` are set (idempotent) and the
    `Match Group administrators` / `AuthorizedKeysFile __PROGRAMDATA__/ssh/administrators_authorized_keys`
    block is kept. The result is validated with `sshd.exe -t` BEFORE `Restart-Service sshd`;
    on failure the backup is restored and the script aborts. The stock `OpenSSH-Server-In-TCP`
    firewall rule is disabled right after the capability install and sshd stays stopped until
    hardening has passed `sshd -t`.
  - Forced command and scheduled tasks use the full path
    `%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe` and a quoted `-File "<agent>"`
    (in `authorized_keys` the inner quotes are written `\"`). The update task runs with
    `-WindowStyle Hidden`.
- **Tailscale SSH must stay OFF** on the PC: it bypasses the forced command. The same holds for
  macOS and Linux pull targets (and any host with the forced-command agent): keep it off there too.
- **Refusals** (unknown verb, extra argument, empty command) exit 1, print `fleet-agent: refused`
  and write an Event Log warning (Application, source `fleet-agent`, event 4001).
- **`update`** returns `started` + job id and starts the scheduled task `fleet-agent-update`
  (interactive user's context, 120 min limit): winget and Scoop misbehave under SSH or
  SYSTEM. Order: Windows Update (COM `Microsoft.Update.Session`; feature upgrades are reported
  in `major_available`, not installed), `winget upgrade --all`, Scoop (`scoop update`,
  `scoop update --all`, `--global` if present), WSL (`wsl --update` only when no distribution
  is running, then each distribution: `sysup` if present, else the package manager as root;
  never `wsl --shutdown`), Defender (`Update-MpSignature`). No Chocolatey.
- **Preflight** (`skipped` + reason): `disk_low`, `on_battery`, `metered_network`,
  `update_in_progress`, `user_active` (input in the last 5 min), `no_interactive_session`.
- `check` counts Windows Update only (winget is not queried under SSH).
- Remote stdout and stderr are captured to files and only a capped, masked tail is kept.

### macOS

The Unix agent is used as is, with: log in `/var/log/fleet-agent.log` (falls back to the state
dir if not writable; pre-create it owned by the SSH user), and a check that the native
automatic updates are on (`macos_auto_updates_off: <key>` in `config_conflicts`). The agent
**never installs macOS**: Apple Silicon needs the volume owner's password; macOS is updated by
its automatic updates, the agent runs `sysup` (brew, mas, AI tools) and reports.

Draft, NOT applied (review first). Remote Login on, the agent copied to
`/usr/local/libexec/fleet-agent` (stage, verify, `mv`; root-owned), and a sudoers fragment
installed with `visudo -cf` then `mv`:

```
# /etc/sudoers.d/fleet-agent  (draft)
jerome ALL=(root) NOPASSWD: /sbin/shutdown -r now
```

Replace `jerome` with the SSH account. Only the `reboot` verb uses it.

### Pull mode (machines that are often off)

A local timer runs the agent through a **local-only entry**: `FLEET_AGENT_PULL=1` (Unix) or the
`-RunPull` switch (Windows). It is not a verb: it is not in the whitelist, the forced command
cannot pass an environment variable or a script argument, and the entry is refused (exit 1,
logged) if `SSH_CONNECTION` or `SSH_ORIGINAL_COMMAND` is set. It only ever reaches the
update code: there is no restart code path from pull mode.

Rules: opt-in marker `~/.config/fleet-agent/pull-enabled` (Windows: `C:\ProgramData\fleet-agent\pull-enabled`);
`no-pull` marker, guardians (host name contains `guardian`, or kind `guardian`), OMV / PiKVM /
Proxmox kinds and hosts with a non-empty `critical-services` file are refused (reasons
`pull_denied`, `pull_kind_<kind>`, `pull_critical_services`, `pull_guardian`); a failed, degraded or
hung pull update is not retried (and not notified again) for 24 h (`last-attempt` newer than
`last-success`, reason `pull_backoff`); a pull-launched update is killed after 2 h
(`RuntimeMaxSec=7200` under systemd, a watchdog subshell on macOS that runs the job in its own process group and kills the whole
group, TERM then KILL after 5 s; the job traps TERM and records a final `failed` state with reason
`timeout`); `busy` exits 0 in pull mode; updates only if the last successful update is older than 7 days (state file
`last-success`); notifies Telegram (silent, priority 2) when the job ends, and mentions that a restart
is required but not done. Telegram is the only channel: a host without valid Telegram settings, or a
failed delivery, logs an error (`auth.err` / Windows `Error`: "... update NOT notified"), never
silently. Settings in `~/.config/fleet-agent/pull.conf` (never sourced):
`TELEGRAM_CHAT_ID` (`-100...`, at least 5 digits after `-100`), `TELEGRAM_THREAD_ID` (1 to 10 digits, optional) and
`TELEGRAM_TOKEN_FILE` (see below). Each agent posts straight to `api.telegram.org` (no relay by a master).

| Platform | Mechanism |
|----------|-----------|
| Linux laptops | `dot_config/systemd/user/fleet-pull.{service,timer}` (daily 12:00 + 20 min after boot, `Persistent=true`, `ConditionACPower`); enable with `systemctl --user enable --now fleet-pull.timer` |
| macOS | `Library/LaunchAgents/com.jsoyer.fleet-pull.plist` (every 6 h + at load; `AbandonProcessGroup` so the detached update outlives the launchd run; `~/Library/Logs/fleet-pull.log` is trimmed to 200 lines past 1 MB by the agent) |
| Windows | scheduled task `fleet-agent-pull` (SYSTEM, daily 12:00 + at logon, starts the update task) |

Headless Linux hosts (no login session) need `loginctl enable-linger <user>` for the user timer
to fire. The unit has no `network-online.target` ordering (it has no effect in the user
manager); it runs at `Nice=19` / `IOSchedulingClass=idle`.

#### Telegram settings of a pull host (manual setup, per host)

The bot token is part of the Telegram URL path, so it is handled like a secret everywhere:
read from a file named by `TELEGRAM_TOKEN_FILE` (first line only; it must match the full
anchored pattern `^[0-9]{6,}:[A-Za-z0-9_-]{30,}$`, otherwise nothing is sent and
`pull notify: no valid telegram settings` is logged), sent to curl on stdin (`curl -K -`) on
Unix, in the request URI of `Invoke-RestMethod` on Windows, never in argv, a log or a state
file. A delivery failure logs only the fixed text `pull notify: telegram delivery failed`.
Messages are plain text `[<host>] fleet pull update` + one line, silent
(`disable_notification=true`), without link preview.

Unix (the user that runs the pull timer; the token comes from `op://Infra/Telegram/bot-token`):

```bash
umask 077
install -d -m 700 ~/.config/fleet-agent
secret-read op://Infra/Telegram/bot-token | install -m 600 /dev/stdin ~/.config/fleet-agent/telegram-token
# or from a workstation that can read it:
#   secret-read op://Infra/Telegram/bot-token | ssh <host> 'umask 077; cat > ~/.config/fleet-agent/telegram-token'
# append to ~/.config/fleet-agent/pull.conf (chat-id and thread-fleet come from the same 1Password item):
#   TELEGRAM_CHAT_ID=-100...
#   TELEGRAM_THREAD_ID=<thread-fleet>
#   TELEGRAM_TOKEN_FILE=/home/<user>/.config/fleet-agent/telegram-token
```

Windows: the PowerShell agents never read 1Password (no `op`, no `secret-read`, no Connect token on the
host): only the `TELEGRAM_TOKEN_FILE` carries the token. Read it on a workstation
(`secret-read op://Infra/Telegram/bot-token`) and copy it by SSH stdin. Place the same three keys in
`C:\ProgramData\fleet-agent\pull.conf` and the token on the first
line of a file in that state folder (for example `telegram-token`). Keep the folder's existing ACL
(SYSTEM and Administrators only): this is a secret store, do not loosen it, and do not run
`icacls` changes beyond what `fleet-bootstrap.ps1` already set up.

Windows pull: the Telegram token is read from `TELEGRAM_TOKEN_FILE` and only ever placed in the
request URI, never in a log, a body or a process argument; `last-success` future values count
as stale. A job that exceeds 120 min is stopped (`taskkill /T`) and reported as `failed` with
reason `timeout` (`timeout` itself is a master-only status). Test overrides
(`FLEET_AGENT_TEST`, `FLEET_AGENT_STATE_DIR`, `FLEET_AGENT_CONF_DIR`) are honoured only with
`FLEET_AGENT_TEST=1` and a path under `%TEMP%`.

## Package reports over Taildrop

Macs, Windows PCs and hosts without the fleet agent cannot be polled by `fleet packages`, so they push their report (`package-plan report --json`: no secrets, never an `installed` list) to a master with `tailscale file cp`.

- Sender (non-master, excluding the work MacBook): Chezmoi runs
  `lib/package_taildrop.py send` after apply. Existing senders can use their
  local `fleet.yml`, with the site master first. A sender can instead keep the
  trusted master MagicDNS labels in `~/.local/share/fleet/package-masters`, one
  short label per line in priority order. This works on Windows and needs only
  the destinations. Successful sends record the report hash so unchanged
  reports are skipped. The latest run is logged in
  `~/.local/state/package-report/send.log`.
- Receiver (masters only, `fleet package-receive`, chezmoi-autoupdate phase B4): `tailscale file get` into `~/.local/state/fleet/taildrop-staging` (0700). A `*.package-report.json` file is accepted only if it is at most 64 KiB, passes the fleet schema (the validator of `package_rollout.py`) and its `hostname` equals the file stem (case-insensitive); it is written 0600 to `~/.local/state/fleet/packages/taildrop/<hostname>.json` (latest wins). Invalid reports are logged and discarded. Any other received file is moved to `~/Downloads` (created if needed, never overwritten: `name-2.ext`, `name-3.ext`). Received content is never executed or sourced.
- Threat model: any device of the tailnet can send, or overwrite, a host's report (latest wins). Reports are only data: size-capped, validated, stored under a name taken from the validated file stem and never executed. `pin-keys` trusts the tailnet (trust on first use over WireGuard, MagicDNS name and suffix must match one peer) and never replaces a known key.
- Never fatal: both sides always exit 0, every external call is bounded (Python deadline `FLEET_TAILDROP_DEADLINE`, default 120 s, plus a watchdog in the shell / `WaitForExit` in the PowerShell wrapper; no GNU `timeout`), failures are logged locally (no Telegram alert; `ntfy` was removed) and retried on the next run.
- `scripts/package_rollout.py --reports ~/.local/state/fleet/packages/*` includes the Taildrop reports; the newest report per host wins (Taildrop files are ranked by mtime).

## Where things live

| What | Where |
|------|-------|
| Wrapper / library / inventory | `~/.local/bin/fleet`, `~/.local/share/fleet/` (`FLEET_DIR`, `FLEET_YML`) |
| Master state | `~/.local/state/fleet/` (`FLEET_STATE_DIR`, `XDG_STATE_HOME`), 0600/0700: `runs/<id>/{report.json,report.md,run.log,raw/}`, `history-<master>.jsonl` (31 days), `last-success-<master>.json` (never purged), `holds-<master>.json`, `telegram-queue/` |
| Run id | `YYYYMMDDTHHMMZ-<master>` |
| Agent on target | `/usr/local/libexec/fleet-agent`; state `~/.local/state/fleet-agent/` (jobs, lock, `cloudflared.old`); logs in journald (`fleet-agent` tag), `/var/log/fleet-agent.log` on macOS |
| Sudoers | `/etc/sudoers.d/sysup` (chezmoi, Linux), `/etc/sudoers.d/fleet-agent` (bootstrap: OMV, PiKVM, hosts tagged `no-chezmoi`) |
| Timers | `~/.config/systemd/user/fleet-reminder.{service,timer}`, `fleet-pikvm-up.{service,timer}` (not enabled by default); optional env file `~/.config/fleet/env` |

Each master writes only its own `*-<master>` files and syncs them to the other by
rsync (`FLEET_SYNC=0` disables); the other master's copies are merged at read time.

Environment variables: `FLEET_DIR`, `FLEET_YML`, `FLEET_PYTHON`, `FLEET_SSH`,
`FLEET_SSH_IDENTITY`, `FLEET_TAILNET_SUFFIX` (tailnet domain for `{tailnet}` in API urls; default: Tailscale's MagicDNSSuffix), `FLEET_STATE_DIR`, `FLEET_MASTER`, `FLEET_HOSTNAME`,
`FLEET_SYNC`, `FLEET_RSYNC`, `FLEET_LOCAL_AGENT`, `FLEET_OP`, `FLEET_TELEGRAM_TOKEN`,
`FLEET_TELEGRAM_CHAT_ID`, `FLEET_TELEGRAM_THREAD_ID` (override the 1Password references),
`FLEET_VISUDO`, `FLEET_KNOWN_HOSTS`.

## Notifications (Telegram)

Configured in `fleet.yml` by a `telegram:` block that holds only `op://` references (never a
value). The settings are read at run time (`secret-read`, or the overrides below), the token only
ever goes into the request URL. Messages are masked, at most 20 lines, never a raw log.
Undelivered messages are queued under `telegram-queue/` (state directory) and resent in order.
Events: run summary, host stale over 30 days, reboot not back, command refused by an agent,
14-day reminder (`fleet reminder`). `--dry-run` never reads a secret. The previous push backend
is gone: an inventory that still has its top-level block is rejected ("removed, use telegram").
The `Notifier` stays a fan-out over a list of channels, so another channel can be added later.

```yaml
telegram: {token_ref: "op://Infra/Telegram/bot-token", chat_ref: "op://Infra/Telegram/chat-id", thread_ref: "op://Infra/Telegram/thread-fleet"}
```

Overrides: `FLEET_TELEGRAM_TOKEN`, `FLEET_TELEGRAM_CHAT_ID`, `FLEET_TELEGRAM_THREAD_ID`
(for example in `~/.config/fleet/env`). A Telegram setting that is missing or malformed disables
notifications, with `fleet: telegram notifications disabled: <reason>` (the reason never contains a
value). Delivery rules of the Telegram channel: network errors, 5xx, 401,
403, 404 and 408 keep the message queued; `429` pauses sending until `retry_after`
(capped at one hour) and queues meanwhile; a "message thread not found" 400 is resent once
without the topic, prefixed `[sujet fleet introuvable]`; any other 4xx is permanent for that message
(`*.json.bad`). Messages of priority 2 or lower are silent (no phone alert).
`fleet notify-test` (above) checks the whole chain; F2/F3/F4 events can be rehearsed with
`fleet notify-test --event stale|not-back|refused`.

### Telegram token rotation / revocation

The token lives on every host that notifies. Compromised host or exposed token:

1. `/revoke` with @BotFather: the old token stops working everywhere at once.
2. Store the new token in `op://Infra/Telegram/bot-token`.
3. Hosts with `op`: regenerate (`dotfiles-generated-config alert`); other hosts:
   `agent-alert --configure` (`--system` for root); each pull host: rewrite
   `TELEGRAM_TOKEN_FILE` (command above / Windows state folder).
4. Check with `fleet notify-test`.

Until step 3 is done, sends fail with 401: fleet messages stay in `telegram-queue/` (transient,
resent in order once the token is valid), shell alerts go to the journal.

## Scheduled PiKVM updates

`fleet-pikvm-up.timer` (user unit next to `fleet-reminder.*`, shipped by chezmoi but **never
enabled automatically**) runs `fleet up -l kind=pikvm` every Saturday at about 03:00 local
(`OnCalendar=Sat *-*-* 03:00:00`, up to 10 min of random delay, `Persistent=false`: a night
the master was off is skipped, never run in the daytime because the PiKVM reboots).

It goes through `~/.local/bin/fleet-pikvm-up`, a wrapper around the normal `fleet up`, so:

- the run lock applies (another run in progress: exit 3, nothing is updated, an alert is sent);
- `fleet hold pikvm --reason R --until D` is honoured (the host is reported `held`);
- `fleet up` never asks a question for a non-critical host (only `--critical` hosts prompt),
  so no TTY and no extra flag are needed; critical hosts are skipped without `--critical`;
- the usual Telegram run summary is sent (success or failure, with the reason per host); if
  the run fails to start or ends in error, the wrapper also sends an `agent-alert`
  (category `fleet`, the same backend-agnostic helper as `chezmoi-autoupdate`).

Enable on ONE master only (penelope), never on both:

```bash
systemctl --user enable --now fleet-pikvm-up.timer     # enable
systemctl --user list-timers fleet-pikvm-up.timer      # next run
systemctl --user disable --now fleet-pikvm-up.timer    # disable
systemctl --user start fleet-pikvm-up.service          # run it now (reboots the PiKVM)
```

Order on the PiKVM (agent `update`, one `rw` window): cloudflared update first (with its
`/ready` check and automatic rollback), then `pikvm-update` LAST because it reboots the
PiKVM at its end (no `--no-reboot` flag is documented in this repo, so the reboot is treated
as expected). Right before `pikvm-update` the agent job writes a `reboot-expected` marker
(boot id + time) in its job directory. The reboot kills the job and the SSH session; the
master keeps polling `report`. Once the boot id has changed, the agent answers `running`
(`post_reboot_verifying`) until `kvmd` is active and the cloudflared tunnel answers `/ready`,
then a final `updated` (`rebooted_after_pikvm_update`). Not healthy after 15 minutes
(`FLEET_AGENT_POSTBOOT_SECS`): `failed` with `kvmd_inactive_after_reboot` or
`cloudflared_tunnel_down_after_reboot`. A job that died without a boot change is still
`failed job_died`. The master's own bound is the PiKVM update timeout (20 min by default,
`timeouts.pikvm`): after it, `timeout`. If `pikvm-update` returns without rebooting, `kvmd` is
checked in the job (exit 45). The agent change reaches the PiKVM only with `fleet bootstrap`
(sudoers/ACL fragments are unchanged).

Agent exit codes (reason in the report): 40 `rw_failed`, 41 `pikvm_update_failed`,
42 `cloudflared_update_failed`, 43 `cloudflared_tunnel_down_restored` (old binary back),
44 `cloudflared_tunnel_down_restore_by_hand` (copy in
`~/.local/state/fleet-agent/cloudflared.old`), 45 `kvmd_inactive`, 127 tools missing. Wrapper
exit codes: those of `fleet up` (0 ok, 1 a host failed, 2 inventory/selector error, 3 another
run in progress, 127 `fleet` missing).

Rollback: cloudflared is restored automatically (as root) when the tunnel does not come back.
`pikvm-update` has no rollback: restore from the PiKVM web UI/console or reinstall; put the
host on hold before a risky release.

If the Cloudflare tunnel breaks, the PiKVM is still reachable over Tailscale: the fleet
always connects through the tailnet (`tailnet_name`), never through the tunnel. Check with
`fleet check <pikvm>`; on the PiKVM `curl -fsS http://127.0.0.1:20241/ready` and
`journalctl -u cloudflared`; restore with `cp ~/.local/state/fleet-agent/cloudflared.old
/usr/local/bin/cloudflared && systemctl restart cloudflared` (in an `rw` window).

## Key revocation

Public keys come from the 1Password item (`op://Infra/Fleet/public-key-<master>`);
the key marker is the comment `fleet-master-<master>` on each `authorized_keys` line.

1. Emergency first (compromised key): on each target delete the line ending in
   ` fleet-master-<master>` from `~/.ssh/authorized_keys` (OMV/PiKVM included). This
   cuts the key off immediately, without waiting for any re-apply.
2. Destroy the old private key on the master, generate a new key pair, and
   **overwrite** (do not add next to it) the field `public-key-<master>` in
   1Password: `fleet bootstrap` and the install script read the current field value
   only, so a stale value left there would be re-deployed.
3. Re-apply on every target: Linux `chezmoi state delete-bucket --bucket=scriptState
   && chezmoi apply` (the install script is `run_onchange`; touching the agent or
   forcing it rewrites the lines). Warning: deleting the `scriptState` bucket replays
   **every** `run_once`/`run_onchange` script on that host, not only the fleet one;
   prefer a trivial change to the install script when possible. OMV/PiKVM:
   `fleet bootstrap HOST --user U --apply` (it drops the old `fleet-master-<master>`
   line first).
4. Retiring a master completely: remove it from `MASTERS` in the install script (and
   `masters:` in `fleet.yml`); the next run deletes its line from `authorized_keys`.
5. Also revoke the Telegram bot token, API keys and Home Assistant tokens if the master was
   compromised: the masters hold them (accepted risk).

## Manual procedure (fleet unavailable)

On each host, as the normal user: `sysup` (Linux/macOS; `sysup --reboot` applies
updates and restarts the host, with Fedora desktop/server staging dnf offline).
OMV: `sudo omv-upgrade`. PiKVM:
`rw; pikvm-update; ro` and, if installed, update cloudflared and restart it, checking
the tunnel. OPNsense: System > Firmware in the web UI (minor updates; check the
release notes before a major). Home Assistant: Settings > System > Updates (take a
backup first, update Core, then OS). Proxmox: `sysup` (apt `dist-upgrade`) after
checking running VMs. Then check `needs-restarting -r` / `/var/run/reboot-required` and
reboot when convenient. To keep `fleet up` away from a host you are handling by
hand, put it on hold (`fleet hold HOST --reason R --until D`) and `fleet unhold` it
afterwards.

## Manual actions for Jerome

Nothing below has been done by the code.

- [x] 1Password: create the item **`Fleet` in the vault `Infra`** (the code reads
      `op://Infra/Fleet/...`; not a vault named Fleet). Fields:
      `public-key-<master>` for each master (ssh-ed25519 public keys),
      and one `<host>-token` per appliance host. (2026-12-05)
- [x] `Infra/Fleet`: add `opnsense-api-key`, `opnsense-api-secret` (dedicated minimal
      OPNsense API user). (2026-12-05)
- [ ] `secret-read` configured on both masters (Connect, or cloud service account for `Infra`),
      non-interactively (timer and `fleet up`).
- [x] Generate the two master ed25519 key pairs (2026-12-05, comment `fleet-master-<master>`).
- [x] Master key at `~/.ssh/fleet_ed25519` on both masters (the wrapper's default;
      no `FLEET_SSH_IDENTITY` export needed in any shell or systemd unit).
- [ ] 1Password: item **`Telegram`** in the vault `Infra` with `bot-token`, `chat-id`,
      `user-id`, `thread-fleet`, `thread-agents`, `thread-chezmoi`, `thread-media`, `thread-livesync` (optional)
      (the `telegram:` block of `fleet.yml` references `bot-token`, `chat-id`, `thread-fleet`).
- [ ] Each pull host: token file + `TELEGRAM_*` keys in `pull.conf` (see "Telegram settings of a pull host").
- [ ] Review the diffs of `fleet-agent.sh` / `fleet-agent.ps1` before merging (the agent is reinstalled as root on every host).
- [ ] After merge: `fleet notify-test`, then `--event stale|not-back|refused`, a real pull run on one Linux and one Windows host, and a forced `fleet reminder`.
- [x] OPNsense: create user `fleet` with the single privilege **System: Firmware**,
      generate an API key/secret. (2026-12-05)
- [ ] Home Assistant (x3): dedicated non-owner user + long-lived token.
- [x] API URLs in `fleet.yml` (`api:` section) use `https://<host>.{tailnet}`: the
      tailnet domain stays out of this public repo and is filled in on the master from
      `FLEET_TAILNET_SUFFIX`, else Tailscale's `MagicDNSSuffix`. (2026-12-05)
- [ ] Review and apply the Tailscale ACL draft
      kept in the internal PRD (private notes repo).
- [ ] Review the sudoers fragments before applying them: the `fleet-agent` reboot line
      in `run_always_install-sudoers-sysup.sh.tmpl` (applied by the next `chezmoi apply`),
      and the fragments `fleet bootstrap` prints for OMV/PiKVM.
- [ ] Deploy the critical-services list: create `~/.config/fleet-agent/critical-services`
      on each target (nothing deploys it from `fleet.yml` yet; PiKVM wants `kvmd`, `cloudflared`).
- [ ] Bootstrap OMV (x3) and PiKVM, then set their `ssh_user` in `fleet.yml`.
- [ ] Enable the PiKVM timer on penelope only (after `fleet bootstrap` refreshed the agent): `systemctl --user enable --now fleet-pikvm-up.timer`
- [ ] Enable the reminder timer: `systemctl --user enable --now fleet-reminder.timer`
      (and `~/.config/fleet/env` with `FLEET_TELEGRAM_*` if the secrets are not read through `op`).
- [ ] First live runs: `fleet ping`, `fleet check <canary>`, `fleet up --dry-run`,
      then `fleet up -l <canary>`.

## Known limitations / open decisions

- `fleet check` prints `unsupported` for API hosts (OPNsense, Home Assistant): the
  wrapper only calls the SSH agent; the API `check` and privilege verification exist in
  `lib/api_*.py` but have no CLI verb. `fleet up` does handle them.
- API URLs in the private inventory use `{tailnet}`, resolved by the master.
- API URL policy: `https://<name>.ts.net`, or a literal tailnet IP in
  `100.64.0.0/10` (http or https). Anything else is refused. No redirects.
- Sudoers fragments are **not applied**; they await Jerome's review. Commands without
  arguments are rendered with an explicit `""` argument so sudo refuses any argument;
  the fragment grants the canonical (`readlink -f`) path.
- cloudflared rollback is automatic only when the agent runs as root (PiKVM default):
  the closed sudo list has no command to write `/usr/local/bin`. Otherwise
  "restore by hand" with the copy in `~/.local/state/fleet-agent/cloudflared.old`.
- `qm list` as a non-root user usually fails, so the Proxmox `--critical` warning is
  the generic "VM list unavailable: assume every VM/service behind it is interrupted".
  A real list needs an agent verb (not planned) or stays generic.
- Master-to-master `rsync` needs a dedicated key (the agent's forced command refuses
  rsync); until then the sync fails and is logged, retried by the next run.
- The reminder timer and the PiKVM timer (`fleet-pikvm-up.timer`, see Scheduled PiKVM updates) are not enabled by default.
- OPNsense: pending updates are treated as `minor` even when the box is in the
  `upgrade` state, to be confirmed on the real box (firmware endpoints are named
  constants). Major releases are never applied. Home Assistant Core failure is
  reported `failed` (not `degraded`) and blocks the OS update.
- `run_after_install-fleet-agent` retries on every apply until the agent and the master
  keys are in place; while sudo needs a password without a terminal (chezmoi-autoupdate) or
  `secret-read` fails, it defers with one stderr line and the next apply tries again.
- Masking limits: `basic`/`bearer` prose can be over-masked, `user@host` with dotted
  users is over-masked, and the Telegram queue is unbounded.
- Port 22 is open to the whole tailnet until the ACL is applied (accepted risk,
  2026-10-27); API tokens live on the masters, outside the forced command (accepted risk).
- Workstations (Windows, macOS, WSL, pull mode) are implemented but only tested in
  simulation: PSScriptAnalyzer and `plutil -lint` have not run, and no real PC or Mac
  has been bootstrapped yet.
- Correction to older notes: the 1Password item is `Fleet` in vault `Infra`
  (not a vault named Fleet).
