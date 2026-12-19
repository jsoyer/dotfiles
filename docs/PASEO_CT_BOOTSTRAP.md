# Paseo container runbook (create, adopt, bootstrap, verify)

See also: [PASEO_CT_ADOPTION.md](PASEO_CT_ADOPTION.md), the ordered end-to-end procedure (and troubleshooting) for adopting an existing container.

A Paseo container is a Debian or Ubuntu Proxmox LXC (machine profile `debian-server` or `ubuntu-server`) running one agent CLI (the "flavor") and the
Paseo daemon. Two scripts do the work, both idempotent, resumable and non-interactive:

- `paseo-ct-new` (`~/.local/bin`): runs on any tailnet machine, drives Proxmox (`pct`), then the day-1 script.
- `scripts/bootstrap-paseo-ct.sh`: runs INSIDE the container as the admin user.

Statements marked "not verified on a real host" come from reading the code and from stubbed tests
(`scripts/test_paseo_ct_new.py`, `scripts/test_bootstrap_paseo_ct.py`), not from a run on a real CT.

## 1. Which entry point?

| Situation | Use |
| --- | --- |
| The container does not exist | `paseo-ct-new <name> --flavor <agent>`, anywhere on the tailnet: local if `pct` exists, else `--pve <host>` |
| The container ALREADY exists (hand-made, Proxmox UI, old `paseo-*` CT) | The same command with its hostname: `paseo-ct-new <existing-hostname> --flavor <agent> --adopt [--pve HOST] [--user <existing admin>]` |
| No Proxmox access, or you are already inside the CT | As the admin user in the CT: `curl -fsSL https://raw.githubusercontent.com/jsoyer/dotfiles/<tag>/scripts/bootstrap-paseo-ct.sh \| bash -s -- --flavor <agent> --ref <tag>` (key: env `TS_AUTHKEY=...` before `bash`, since `--ts-authkey-stdin` needs a real pipe) |

Flavors: claude codex copilot grok pi omp agy muse opencode cline gemini vibe (`agy` maps to the `antigravity` Paseo provider; `muse` is Meta Muse Code, installed by `install-ai --only muse`, and its sign-in stays manual: run `muse` once as the agents' user).

### 1a. New container

```bash
paseo-ct-new paseo-claude-1 --flavor claude --pve pve1 --ssh-key ~/.ssh/id_ed25519.pub --ref <tag|sha>
```

- **Mode**: if `pct` exists locally this machine is the Proxmox host and everything runs locally (`sudo -n` when not root). Otherwise it drives `--pve <host>` (or env `PASEO_PVE_HOST`) over SSH as `--pve-user` (default `root`; not root means `sudo -n` on the host). Neither: exit 3.
- **Steps**: 1 preflight (flavor, hostname, free CT id, template), 2 `pct create` (unprivileged, `nesting=1`, `onboot=1`, DHCP on `vmbr0`, `/dev/net/tun` lines appended once to `/etc/pve/lxc/<id>.conf`) and start, 3 day 0 (`pct-bootstrap`: installed copy on the host if present, else the repo copy at `--ref`), 4 Tailscale key, 5 day 1 (the bootstrap, staged root-owned in a private `/var/tmp/paseo-bs.XXXXXX` directory readable by the admin group, run as the admin user, then deleted), 6 registration.
- **Template**: newest `debian-13`, else `ubuntu-24.04`, in `pveam list local`. None: exit 3 with the `pveam download` hint. Override with `--template`.
- **Defaults**: `--storage local-lvm --cores 2 --memory 2048 --disk 16 --bridge vmbr0 --user agent`. CT id: `--ctid N`, else `pvesh get /cluster/nextid`, else max id + 1.

### 1b. Container that already exists

Run the same command with `--adopt` and the CT hostname (the Name column of `pct list`). What it re-does and skips:

| Step | On an existing CT |
| --- | --- |
| id lookup | by hostname: the row of `pct list` whose name equals `<name>`. `--ctid` must then be absent or equal to it (else exit 3). Two or more CTs with that name: always exit 3 listing the ids, pass `--ctid <id>` to pick one |
| create | skipped. `--template --cores --memory --disk --storage --bridge` are ignored: nothing of the CT config is changed except the two tun lines |
| `/dev/net/tun` lines | appended to `/etc/pve/lxc/<id>.conf` only when absent. If something was added and the CT is running, it is rebooted (`pct reboot`) |
| `nesting=1` | when `features` in `pct config <id>` lacks it, set with `pct set <id> --features <existing flags>,nesting=1` (other flags such as `keyctl`/`fuse` are kept). Together with the tun lines, at most ONE reboot, only if the CT is running and something changed |
| start / wait | started when stopped (all your CTs are off: they get powered on), then waits up to 60 s for `pct exec <id> -- true` |
| admin user | with `--adopt` and no `--user`: detected in the running CT (`getent passwd`: uid >= 1000, real shell, and in group `sudo`/`wheel` or with NOPASSWD per `sudo -l -U`). Exactly one: used and logged. None or several: exit 2 listing the candidates, pass `--user <name>`. Without `--adopt` the default stays `agent` |
| day 0 | `pct-bootstrap <id> --user <admin> --no-postfix [--ssh-key ...]`: creates the user if missing, passwordless sudo, SSH keys, root SSH login disabled, DNS repair only if names do not resolve, postfix disabled. Safe to repeat |
| Tailscale key | resolved as usual (section 4 of the contract below). A CT already on the tailnet keeps its login: the bootstrap skips `tailscale up` (`tailscale=up`) and the key is simply unused |
| day 1 | full bootstrap, step by step in section 3 |

- **Hostname matches nothing**: with `--adopt`, exit 3 listing the closest hostnames from `pct list` (use without `--adopt` to create it). Without `--adopt` a NEW container is created, with a loud `no CT named X: creating a NEW one (id N)` log. So always pass `--adopt` for CTs that must already exist, and `--dry-run` first to see the plan.
- **Two CTs with the same name**: exit 3 whatever the flags, with the ids; `--ctid` picks one of them.

### 1c. Inside the CT, no Proxmox access

Do the prerequisites of section 2 by hand, then run the one-liner of the table as the admin user. The bootstrap only needs what section 2 lists. Day 0 (`pct-bootstrap`) and the tun/nesting lines can only be done on the Proxmox host.

## 2. Prerequisites for an existing CT

| Need | Check (one line) | Fix |
| --- | --- | --- |
| Debian or Ubuntu with apt and systemd | `pct exec <id> -- sh -c '. /etc/os-release; echo $ID; command -v apt-get systemctl'` | other OS: unsupported (exit 3) |
| Non-root admin user with passwordless sudo | `pct exec <id> -- su - <user> -c 'sudo -n true && echo ok'` | `pct-bootstrap <id> --user <user>` (or `paseo-ct-new` does it) |
| `/dev/net/tun` in the CT | `pct exec <id> -- test -c /dev/net/tun && echo ok` | add to `/etc/pve/lxc/<id>.conf`, then `pct reboot <id>`:<br>`lxc.cgroup2.devices.allow: c 10:200 rwm`<br>`lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file` |
| Nesting (systemd services) | `pct config <id> \| grep features` | set automatically on an existing CT (flags merged); by hand: `pct set <id> --features nesting=1`, reboot |
| Unprivileged CT | `pct config <id> \| grep unprivileged` | informational: privileged CTs are not checked by the scripts |
| DNS and network | `pct exec <id> -- getent hosts github.com` | `pct set <id> --nameserver <ip>`; with Tailscale MagicDNS on the host, `pct-bootstrap` switches systemd-resolved to its stub when names do not resolve |
| Tailscale ACL | from the CT after joining: `curl -skI https://satanas.tail79ff1.ts.net:8443 \| head -1` | the ACL must let the CT reach `satanas:8443` (Connect) |
| Tailscale tag for OAuth keys | n/a | `tag:paseo-ct` (or `--ts-tag`) must exist in the ACL `tagOwners` and be allowed for the OAuth client (`auth_keys` scope) |

## 3. What the bootstrap does to a CT that already has things on it

`bootstrap-paseo-ct.sh`, as the admin user. Steps in order (the `step=` value of the result line):

1. **prereq**: refuses root (exit 3), unsupported OS (3), no passwordless sudo (3). Installs `curl git ca-certificates gnupg sudo` with apt. Ref `main` triggers the "not pinned" warning.
2. **tailscale**: no `/dev/net/tun` and not yet joined: exit 3 with the exact LXC lines. Installs Tailscale with the official installer if missing. Already joined: untouched. With a key: `sudo tailscale up --auth-key=file:<0600 temp file>` (an old client without `file:` support: exit 3 rather than put the key in argv). Without a key: prints the login URL, continues (`tailscale=login-needed`).
3. **op**: installs the 1Password CLI from the 1Password apt repo when `op` is absent (new keyring `/usr/share/keyrings/1password-archive-keyring.gpg` and `/etc/apt/sources.list.d/1password.list`).
4. **chezmoi, config**: installs chezmoi into `~/.local/bin` if missing. Writes `~/.config/chezmoi/chezmoi.toml` ONLY if absent; an existing file is left untouched (so an old config keeps its old `op_backend`: check it, section 5).
5. **init, apply**: clones/updates `~/.local/share/chezmoi` at `--ref` (an existing clone is force-checked-out detached at that ref: local edits in it are overwritten), runs `chezmoi init --no-tty`, then a selective `chezmoi apply --force` of exactly 10 files: `~/.local/bin/{secret-read,agent-host-setup,paseo-setup,paseo-version,agents-update,agent-alert,install-ai,dotfiles-generated-config}`, `~/.config/secret-read/config`, `~/.local/share/agent-host/mise-agents.toml`. Existing copies of those files are overwritten with the repo version (no backup). No `run_*` script runs.
6. **agent-host**: `agent-host-setup --paseo --agent <flavor>`:
   - prerequisites (`libatomic1 jq curl git`) and mise (`~/.local/bin/mise`) installed when missing;
   - the mise config `~/.config/mise/config.toml`: when it exists, only the missing tools of the template for THIS flavor are merged in (existing versions never changed). Backup before a change: `~/.config/mise/config.toml.bak-agent-host`;
   - `~/.bashrc` managed block (mise shims, `~/.local/bin`, pinned `MISE_*_DIR`) and a PATH preamble before the Ubuntu interactive guard;
   - **Paseo migration (mise to npm -g)**: installs `npm install -g @getpaseo/cli@latest`; then removes the `npm:@getpaseo/cli` entry from the active mise config, the main config and the legacy conf.d file, each with a backup `<file>.bak-agent-host-paseo`, runs `mise uninstall --all` on the mise copy, then rewrites and restarts `paseo.service` through `sudo -n paseo-setup`. A failed npm install keeps the mise entry and copy (non-zero exit);
   - the CLI of the flavor through `install-ai --only <flavor>` (claude codex copilot grok pi omp agy muse) or a merge into the mise config (opencode cline gemini vibe). A mise copy of a CLI that `install-ai` now owns is uninstalled only once the native one answers `--version`;
   - the flavor is persisted in `~/.config/agent-host/agent` (single-agent file; later runs without `--agent` reuse it, `--check` reports only that agent).
7. **paseo**: `sudo -n paseo-setup --user <admin> --provider <id>`:
   - writes/updates `~/.paseo/config.json` (listen `0.0.0.0:6767`, relay OFF, web UI ON, hostnames);
   - **WARNING, one provider per CT**: `--provider <id>` leaves ONLY that provider enabled in `~/.paseo/config.json` and disables the others (other keys untouched). Before running it on an old CT, check that no workspace or running agent of another provider is in use there (not verified on a real host with live agents);
   - installs `paseo-firewall.service` (port 6767 dropped except `lo` and `tailscale0`), `paseo.service` (`ExecStart=/usr/bin/env <paseo> daemon run`, rewritten on every run, so a mise-era ExecStart is replaced) and `paseo-health.timer`; copies itself to `/usr/local/bin/paseo-setup`;
   - **local drop-ins** `paseo.service.d/*.conf` that redefine `ExecStart` silently win over the unit: they are only REPORTED (warning with `fix: sudo mv <file> /root/<file>.bak; sudo systemctl daemon-reload; sudo systemctl restart paseo.service`), never removed;
   - **no Paseo password yet**: the service is NOT started (warning, not a failure). As the admin user run `paseo daemon set-password`, then `sudo systemctl start paseo.service paseo-health.timer`.
8. **timer**: `sudo agents-update --install-timer --at 05:00 --user <admin> --restart-on paseo=paseo.service`: writes a tiny launcher `/usr/local/bin/agents-update` that execs `~/.local/bin/agents-update` of the admin user, writes `agents-update.service` and `.timer` (daily 05:00, `Persistent=true`) and restarts `paseo.service` only when the Paseo version changed and the run kept the new set. **The root file is a launcher, not a copy**: a new chezmoi apply (or a manual copy to `~/.local/bin/agents-update` on hosts without chezmoi) is enough; re-run the `--install-timer` command only to migrate an old full root copy (kept as `agents-update.bak-<date>`, rollback = move it back) or when the timer changes. The root-copy caveat still applies to `/usr/local/bin/paseo-setup` (refreshed by re-running `paseo-setup`) and `/usr/local/bin/agent-alert`.
9. **alerts** (non-fatal): needs `~/.config/agent-alert.conf`, which only exists after the Connect token is enrolled. Until then `alerts=pending`.

## 4. After the script: the manual doors

Printed by `paseo-ct-new` (and the bootstrap), never run, because they need admin secrets.

1. **Fleet inventory** (Infra vault item `Fleet Inventory`, see [FLEET.md](FLEET.md)) gets an entry:
   ```yaml
   <name>:
     tailnet_name: <name>
     site: dijon
     kind: chezmoi-linux
     critical: false
     ssh_user: <admin>
   ```
   `tailnet_name`, `site`, `kind` and `critical` are required by the validator (`dot_local/share/fleet/lib/inventory.py`); `--site NAME` (default `dijon`) changes the printed site. Edit and validate the inventory with the runbook in [SECRETS.md](SECRETS.md#fleet-inventory-document).
2. **Connect token**, from a workstation signed in to 1Password as admin (`eval $(op signin)`):
   `connect-enroll --server pi-connect --url https://satanas.tail79ff1.ts.net:8443 <name>` (see [SECRETS.md](SECRETS.md)). `--server` is the 1Password Connect SERVER name (`op connect server list`, here `pi-connect`), not the host `satanas` that serves it; `paseo-ct-new --connect-server NAME` (env `CONNECT_SERVER`) changes the name it prints.
3. **Agent login**, as the admin user in the CT (`pct exec <id> -- sudo -H -u <admin> bash -l`, or SSH over the tailnet): claude: `claude` (browser sign-in: the URL is printed, open it on your workstation); codex: `codex login` (browser or device code); other flavors: the CLI's own login (`copilot`, `grok`, `opencode auth login`, `gemini`, `vibe`...). Which of them need a browser: not verified for each CLI on a real host; assume all do except API-key setups.
4. **Alerts**: `paseo-ct-new <name> --flavor <f> --post-enroll`, or by hand in the CT: `dotfiles-generated-config alert && agent-alert --install-system && agent-alert --test` (the last sends a real Telegram message). This sets `/etc/agent-alert.conf`, read by `paseo-health` (root). Until then "Paseo is down" never reaches Telegram.
5. **Paseo password**: `paseo daemon set-password` (section 3, step 7).
6. **Dispatcher registration**, on the dispatcher, with the CLI WITHOUT `--host` (local owner socket; `--host 127.0.0.1:6767` answers `Password required` on Paseo 0.22.0): `paseo host add --label <routing-id> "tcp://<ct-ip>:6767?password=<url-encoded password>"`, then `paseo host ls` must show `online`. Never pass the password through `PASEO_PASSWORD` for the add. The farm's own script lives in the private `paseo-fleet` project, NOT in this repo, and follows the same shape. Details, password piping and troubleshooting: [PASEO_CT_ADOPTION.md](PASEO_CT_ADOPTION.md) step 10.

## 5. Verification checklist

Run in the CT as the admin user.

| Check | Command | Expect |
| --- | --- | --- |
| Bootstrap state | `bash bootstrap-paseo-ct.sh --check --flavor <f>` (from a repo checkout: `scripts/`) | last line `BOOTSTRAP_RESULT status=ok step=check ...`, exit 0. Exit 4 and `step=<first missing step>` otherwise |
| Paseo install channel | `paseo-version` | `Install : npm -g` (not mise) |
| Daemon health | `curl -fsS 127.0.0.1:6767/api/health` | HTTP 200 JSON (needs the password set, section 3) |
| Service command | `systemctl show paseo -p ExecStart` | `/usr/bin/env <...>/paseo daemon run --home ...`; a different path means a drop-in override |
| Update dry run, service environment | `sudo systemd-run --pty --wait -p User=<admin> -p Environment=HOME=/home/<admin> /usr/local/bin/agents-update --dry-run` (or `systemctl start agents-update.service` then `journalctl -u agents-update -e`) | lists what mise would upgrade, no errors. Not verified on a real host |
| Tailscale | `tailscale ip -4` | an address (`tailscale=up`) |
| Chezmoi config | `grep op_backend ~/.config/chezmoi/chezmoi.toml` | `connect`; an old file may say otherwise |
| Alerts | `agent-alert --test` | one status line per backend, exit 0 (sends a real message) |

## 6. Rollback and troubleshooting

Rollback per step (nothing is deleted automatically):

| Step | Undo |
| --- | --- |
| create | `pct stop <id> && pct destroy <id>` (only when the CT is yours to lose; take `pct-snapshot` first on a CT you adopt) |
| tun lines | delete the two lines from `/etc/pve/lxc/<id>.conf`, reboot the CT |
| day 0 | `rm /etc/sudoers.d/90-<user>`, remove `/etc/ssh/sshd_config.d/00-no-root.conf` and restart sshd, `systemctl enable --now postfix` |
| tailscale | `sudo tailscale logout`, remove the machine in the admin console |
| mise to npm migration | restore `<config>.bak-agent-host-paseo` (and `config.toml.bak-agent-host`), `mise install`; `npm uninstall -g @getpaseo/cli` |
| paseo-setup | `sudo paseo-setup --uninstall` (units and firewall; `~/.paseo` kept); restore your `config.json` provider keys by hand |
| timer | `sudo agents-update --uninstall-timer` |

Troubleshooting by exit code (`BOOTSTRAP_RESULT` / `PASEO_CT_RESULT`; `paseo-ct-new` steps 1-6 are: preflight, create, day 0, key, day 1, registration):

| Exit | Meaning | Typical `step=` and fix |
| --- | --- | --- |
| 0 | ok | `alerts=pending` is normal before the Connect token is enrolled; `tailscale=login-needed`: run `sudo tailscale up` in the CT and open the URL |
| 2 | usage | `--adopt` without `--user` and zero or several admin candidates in the CT (pass `--user`), bad flavor, invalid name/option, `--ts-authkey-stdin` on a terminal |
| 3 | prerequisite | `paseo-ct-new`: `--adopt` and no CT of that name (closest names listed), or several CTs with that name (pass `--ctid`). `step=prereq`: run as root or no passwordless sudo (`pct-bootstrap`), not Debian/Ubuntu. `step=tailscale`: `/dev/net/tun` missing (section 2), or a Tailscale client too old for `--auth-key=file:` (`sudo tailscale update`). `paseo-ct-new` `step=1`: no local `pct` and no `--pve`, no template (`pveam update && pveam download local <template>`), CT id conflict. `step=5` with exit 3: the CT-side prerequisite above |
| 4 | a step failed | re-run the SAME command: every step is idempotent. `step=prereq`: apt lock held (`fuser /var/lib/dpkg/lock-frontend`, wait, re-run). `step=op`: the 1Password apt repo or key is unreachable (DNS/egress to `downloads.1password.com`). `step=tailscale`: `tailscale up` rejected the key (expired after 1 h, already used: one-time keys, tag not allowed). `step=init`: GitHub unreachable or bad `--ref`. `step=agent-host` or `paseo`: read the log above the result line (`journalctl -u paseo -e`). `paseo-ct-new` `step=2`/`3`: Proxmox error from `pct create` (storage, template) or `pct-bootstrap` |

`BOOTSTRAP_RESULT` is the last stdout line of the bootstrap; `paseo-ct-new` relays it on stderr and ends with its own `PASEO_CT_RESULT status=ok|failed step=<n> ctid=<id> name=<name> flavor=<f> pve=<local|host> tailscale=<..> alerts=<..> tag=<ok|pending|failed|unknown> pw=<ok|pending|unknown>`. `pw=pending` means no daemon password was set (CLI not found or helper failed): the status stays ok but `paseo-setup` will not start the service; run `paseo daemon set-password` as the admin user. The bootstrap looks for the CLI on PATH, then in the mise shims, `~/.local/bin`, `~/.npm-global/bin` and the newest mise node install, because the sudo-started script has only the system PATH. `--dry-run` on either prints the plan and changes nothing.

## 7. Updating a container later

- **agents-update timer** (daily 05:00): upgrades the mise-managed CLIs (with smoke test and whole-set rollback) and Paseo (`npm install -g @getpaseo/cli@latest`, restart of `paseo.service` on a version change). Alerts go through `agent-alert`.
- **Fleet**: `fleet up` (see [FLEET.md](FLEET.md)) rolls the repo changes (chezmoi apply) to the fleet. It does not refresh the root copies in `/usr/local/bin`: re-run `agents-update --install-timer ...` after a script change (section 3, step 8).
- **New CLIs or flavors are NOT added automatically**: the CT has one flavor (`~/.config/agent-host/agent`). To change it, run `agent-host-setup --agent <other>` and `sudo paseo-setup --user <admin> --provider <other>` by hand, or use a separate CT.
- To re-apply the whole bootstrap on an old CT after a repo change: `paseo-ct-new <name> --flavor <f> --ref <tag>`.

## 7b. Tailscale auto-update

Right after the Tailscale step (also on an already-joined node), the bootstrap runs `sudo tailscale set --auto-update`, only when `tailscale set --help` lists `--auto-update`. It is never fatal (a warning on failure), idempotent, skipped with `--no-tailscale`, and does not change the `BOOTSTRAP_RESULT` line. Check with `tailscale debug prefs | grep -A3 AutoUpdate` (`Check` and `Apply` true).

## 7c. Daemon password (generated, stored as a hash)

`paseo daemon set-password` only reads a terminal (it refuses a pipe, and `script` does not help: the value is echoed and nothing is written). The bootstrap therefore drives its prompt through a real pseudo-terminal with a small python3 helper (stdlib `pty`, embedded in `bootstrap-paseo-ct.sh`, so `curl | bash` still works; `python3` is an apt prerequisite). The password is **never** put in the daemon's environment: agents run as the same unix user and inherit it (`env`, `/proc/<pid>/environ`), so an `EnvironmentFile` or a drop-in is not acceptable.

What happens, before `paseo-setup` (skipped if `~/.paseo/config.json` already has a password):

- 48 random bytes (base64) are generated and written to `/etc/paseo/daemon.password`: root:root, mode 0600, through a pipe (never argv or logs), referenced by no systemd unit. It exists only so the optional 1Password step below can read it.
- The helper reads the password on its stdin (never argv or environment), answers the two prompts of `paseo daemon set-password --home ~/.paseo`, and the daemon stores a **bcrypt hash** in `config.json`. `paseo-setup` already tests `config.json` for a password, so it then starts the service.
- Never rotated on re-run. If the copy exists but `config.json` has no password yet (interrupted run), the hash is set from the copy. Everything is non-fatal: on any failure (no python3, no paseo CLI, helper error) the bootstrap warns to run `paseo daemon set-password` by hand.
- Checked with the desktop Paseo 0.18.0 in a scratch home: helper exit 0, `config.json` got a `$2b$12$` hash (60 chars), a daemon started WITHOUT `PASEO_PASSWORD` answers `/api/status` 401 without credentials, 200 with `Authorization: Bearer <password>`, 401 with a wrong one. Later checked on real containers (npm CLI, mise node prefix: `paseo-version` shows `Install : npm -g (<home>/.local/share/mise/installs/node/<ver>)`). On a fresh container the CLI exists only as a mise shim, which a `sudo`-started script cannot find on its minimal PATH; the bootstrap looks through the shims (`pw=ok|pending`). With `pw=pending`: `paseo daemon set-password` as the admin user, then `sudo systemctl start paseo.service paseo-health.timer`. A node already joined to the tailnet does not use the tagged one-time key: `tag=pending` until it is tagged in the admin console, then re-run for `tag=ok`.

Optional, from a workstation signed in to 1Password as **admin** (containers never write the vault):

```bash
paseo-ct-new <name> --flavor <f> [--pve <host>] --store-password [--purge-password-copy]
```

It reads `/etc/paseo/daemon.password` as root over `pct exec`, creates the item `Paseo daemon <name>` (field `password`) in vault `Infra` from a JSON template on stdin (`op item create --vault Infra -`; assignment statements would put the value in argv), is idempotent (`op item get` first), refuses `OP_CONNECT_TOKEN` / `OP_SERVICE_ACCOUNT_TOKEN`, and `--dry-run` calls nothing. With `--purge-password-copy` it then deletes the root-only copy, but only after reading the value back from the vault and finding it identical; the secret then lives only in 1Password and as a hash in `config.json`. The real path was run from an admin workstation: it printed `stored 'Paseo daemon <name>' in vault Infra (value not shown)` and `container copy /etc/paseo/daemon.password deleted`; the vault password then opened the daemon (200) and the container kept only the hash. Prerequisites: root ssh from that workstation to the hypervisor (`ssh root@<pve> 'pct status <id>'`), and a RUNNING container (this mode does not start it).

## 8. Retag an already-joined CT

CTs that joined the tailnet before the `tag:paseo-ct` isolation are nodes owned by your user (untagged): they keep full "member" access and are not covered by the ACL grants. `paseo-ct-new --adopt` (or the bootstrap itself) fixes this automatically. When the node is already joined (`BackendState` Running) but `tailscale status --json` shows no `tag:paseo-ct` in `Self.Tags`, the bootstrap tries, once and only then, and only if `tailscale set --help` lists `--advertise-tags`:

```bash
sudo tailscale set --advertise-tags=tag:paseo-ct
```

Recent Tailscale builds (1.106.x) have **no** `--advertise-tags` on `tailscale set` (only `tailscale up` has it), and upgrading does not change that. For an already-joined user-owned node the supported way is the admin console: Machines, the node's `...` menu, Edit ACL tags, choose `tag:paseo-ct`. The bootstrap then reports `tag=pending` and prints this guidance; re-run it afterwards to verify.

`tailscale set` changes only that setting (no `up`, no `--reset`, no new login, no auth key in argv). A node that already carries the tag is left alone, silently. The result is reported as `tag=ok|pending|failed` on the `BOOTSTRAP_RESULT` and `PASEO_CT_RESULT` lines:

| `tag=` | Meaning |
| --- | --- |
| `ok` | the node carries `tag:paseo-ct` |
| `pending` | not applied yet: the client has no `set --advertise-tags` (tag the node in the admin console; an upgrade does not help), the ACL not propagated yet, or the node is not logged in. Re-run |
| `failed` | `tailscale set` was refused: `tag:paseo-ct` is most likely not in `tagOwners` or the ACL is not saved yet. Nothing was broken; fix the ACL, re-run |

Before running it on existing CTs:

1. Save the ACL first: `tagOwners` must list `tag:paseo-ct` (e.g. `autogroup:admin`) and the grants must be in place (members to `tag:paseo-ct` all ports; `tag:paseo-ct` to `tag:op-connect` `tcp:8443` only). Otherwise the retag fails or the CT loses access to the Connect server.
2. After tagging, the node leaves your ownership: Tailscale SSH rules based on `autogroup:self` no longer apply to it. Plain SSH on port 22 works through the members grant.
3. A fresh join with an OAuth/auth key already carries the tag; the bootstrap only verifies it. A browser login (no key) yields a user-owned untagged node: re-run the same command afterwards and the retag applies.

Rollback (the node stays on the tailnet, back under your ownership rules): remove the tag in the admin console (Edit ACL tags), or, on a build that lists the flag, `sudo tailscale set --advertise-tags=`. If the node needs re-authentication afterwards: `sudo tailscale up`.

## Reference

### Tailscale key (paseo-ct-new step 4), first available wins

1. `--ts-authkey-stdin` (first stdin line) or env `TS_AUTHKEY`.
2. A one-time key (not reusable, not ephemeral, preauthorized, expires in 1 h, tag `--ts-tag`, default `tag:paseo-ct`) minted through the Tailscale OAuth client stored in `op://Infra/Tailscale OAuth/{client-id,client-secret}` (`--ts-oauth-item` or env `PASEO_TS_OAUTH_ITEM` renames the item), read with `secret-read` on the machine running `paseo-ct-new`. The OAuth client needs the `auth_keys` scope and the tag. The token endpoint and the keys endpoint were checked against Tailscale's OAuth documentation; the exact JSON body of the key creation call was not verified against the API reference, and nothing was run against a real tailnet.
3. None: the bootstrap prints the login URL (`tailscale=login-needed`).

The key travels on stdin only (never in an argument, the output or a log; curl secrets go through `--config -`).

### Bootstrap options

| Option | Meaning |
| --- | --- |
| `--flavor NAME` | required (see section 1) |
| `--ref`, `--repo` | dotfiles ref (default `main`, NOT pinned: pin a tag or sha) and repo (default `jsoyer/dotfiles`). The URL ref and `--ref` must be the same |
| `--connect-url` | 1Password Connect URL (default `https://satanas.tail79ff1.ts.net:8443`) |
| `--no-tailscale` | skip Tailscale |
| `--ts-authkey-stdin` | read the auth key from the first stdin line (a real pipe, not `curl \| bash`) |
| `--dry-run`, `--check` | print the plan / the state, change nothing |
| `--yes` | accepted for orchestrators; the script never prompts |

Exit codes of the bootstrap: `0` ok, `2` bad usage, `3` prerequisite missing, `4` a step failed. Result line:
`BOOTSTRAP_RESULT status=ok|failed step=<name> flavor=<f> host=<h> tailscale=up|login-needed|skipped op=ok|missing alerts=ok|pending tag=ok|pending|failed|skipped pw=ok|pending`.
Steps: prereq, tailscale, op, chezmoi, config, init, apply, agent-host, paseo, timer, alerts. `--check` prints the same line (exit 4 and `step=` the first missing step when the CT is not fully bootstrapped).

`paseo-ct-new` options: `--flavor --pve --pve-user --ctid --template --storage --cores --memory --disk --bridge --user --ssh-key --ts-authkey-stdin --ts-tag --ts-oauth-item --ref --repo --connect-url --post-enroll --dry-run` (see `paseo-ct-new --help`). Without `--ref`, the bootstrap and `pct-bootstrap` come from the local checkout when run inside the repo, else from `main` (unpinned, warned).

### The manual 4-step flow (alternative to `paseo-ct-new`)

1. Proxmox host: `pct-bootstrap <ctid> --user <admin> --no-postfix`.
2. In the CT as the admin user: `curl -fsSL https://raw.githubusercontent.com/jsoyer/dotfiles/<ref>/scripts/bootstrap-paseo-ct.sh | TS_AUTHKEY=... bash -s -- --flavor <f> --ref <ref>`.
3. Workstation: `connect-enroll ...`, then in the CT the alert install (section 4).
4. Agent login and dispatcher registration (section 4).
