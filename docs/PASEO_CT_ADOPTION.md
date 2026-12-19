# Adopting an existing Proxmox container as a Paseo agent container

Ordered, copy-pasteable procedure to turn a Proxmox LXC that already exists into a Paseo agent container
(one agent CLI, the "flavor", plus the Paseo daemon), registered on the dispatcher. It was proven end to end on a
two real containers (flavors `opencode` and `claude`; the second one, a FRESH container, exposed the gaps now covered in steps 2, 4, 6, 8 and 10). This page is the procedure and the troubleshooting guide; the reference tables
(what each bootstrap step changes, exit codes, options, rollback) stay in [PASEO_CT_BOOTSTRAP.md](PASEO_CT_BOOTSTRAP.md)
and are not repeated here. Secret handling rules: [SECRETS.md](SECRETS.md).

Placeholders: `<ct>` container hostname (the Name column of `pct list`), `<ctid>` its numeric id, `<pve-host>` the
Proxmox host, `<f>` the flavor (`claude codex copilot grok pi omp agy muse opencode cline gemini vibe`), `<admin-user>`
the unix user in the CT that runs the daemon and the agent (this runbook uses `agent`), `<connect-server>` the
1Password Connect server name, `<connect-url>` the Connect URL, `<tailnet>` your tailnet, `<ct-ip>` the CT's Tailscale IPv4.

## 0. Prerequisites and who runs what

| Role | What it is | Needs |
| --- | --- | --- |
| ORCHESTRATOR | any tailnet machine with this repo's `~/.local/bin` | root ssh to the Proxmox host (key-based, host key pinned: step 1), `secret-read` (for the one-time Tailscale key via OAuth) |
| ADMIN WORKSTATION | your own machine | `op whoami` works (admin 1Password session), Tailscale, `ssh`, the repo scripts (`connect-enroll`, `paseo-ct-new`), and root ssh to the Proxmox host too: `ssh root@<pve-host> 'pct status <ctid>'` must work (step 8 drives `pct exec` through it) |
| DISPATCHER | the machine whose Paseo daemon aggregates all hosts | the `paseo` CLI, `secret-read` |
| CONTAINER | the LXC itself | Debian or Ubuntu with apt and systemd; the scripts handle the rest |

| Step | Who | What |
| --- | --- | --- |
| 1 | ORCHESTRATOR | pin the Proxmox host key, list and start the CT |
| 2 | ORCHESTRATOR | `paseo-ct-new <ct> --adopt ...` (dry run, then real) |
| 3 | ADMIN WORKSTATION (Tailscale console) | tag the node `tag:paseo-ct` |
| 4 | ADMIN WORKSTATION | pin the CT host key, ssh as `<admin-user>` (its public key must have been given in step 2) |
| 5 | ADMIN WORKSTATION | fleet inventory entry |
| 6 | ADMIN WORKSTATION | `connect-enroll` |
| 7 | ORCHESTRATOR | `paseo-ct-new ... --post-enroll` (root alerts) |
| 8 | ADMIN WORKSTATION | store the daemon password in 1Password |
| 9 | CONTAINER (as `<admin-user>`) | log the agent in |
| 10 | DISPATCHER | `paseo host add` |
| 11 | all | verification checklist |

Tailscale ACL prerequisite (done once per tailnet, before step 2): `tag:paseo-ct` must be in `tagOwners`, the members
must be granted access to it, and `tag:paseo-ct` must be allowed to reach the Connect server (`tcp:<connect port>`
only). Details in [PASEO_CT_BOOTSTRAP.md](PASEO_CT_BOOTSTRAP.md) section 8.

## 1. Pin the Proxmox host key, list and start the container

`paseo-ct-new` connects with `ssh -o BatchMode=yes`, so an unknown host key makes it fail (`Host key verification
failed`). Never accept a key blindly: compare two independent reads.

```bash
# On the Proxmox host (console, or a session you already trust): the real fingerprint
ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub

# On the ORCHESTRATOR: what the network offers for the name you will use
ssh-keyscan -t ed25519 <pve-host> 2>/dev/null | ssh-keygen -lf -
```

If the two SHA256 fingerprints are identical, pin it, then check that a batch ssh works:

```bash
ssh-keyscan -t ed25519 <pve-host> >> ~/.ssh/known_hosts
ssh -o BatchMode=yes root@<pve-host> pct list
```

Use the SAME host string (name or address) later in `--pve <pve-host>`: `known_hosts` is per string, so an entry for the
name does not cover the IP.

```bash
ssh root@<pve-host> pct list            # Name column = <ct>
ssh root@<pve-host> pct start <ctid>    # optional: paseo-ct-new starts a stopped CT itself
```

## 2. Adopt: dry run, then the real run

The container may have no unix user at all. `--user` is the admin user that `pct-bootstrap` creates if missing (with
passwordless sudo) and that owns the daemon and the agent. For agent containers use `agent` (the default without
`--adopt`; with `--adopt` and no `--user`, the one existing admin user is detected, none or several is exit 2, so
passing `--user agent` explicitly is the predictable choice). The dispatcher itself stays under the human's own account:
agent containers get a dedicated unprivileged user so that an agent never runs with the human's identity.

The bootstrap also disables root ssh login in the CT (`/etc/ssh/sshd_config.d/00-no-root.conf`, `PermitRootLogin no`).
From then on you log in as `<admin-user>` and use `sudo`; the only root door is `pct exec` on the Proxmox host. This
is why the ssh key (`--ssh-key`, a PUBLIC key FILE, repeatable) must be given for `<admin-user>` now or on a re-run
(step 4), otherwise nobody can ssh in.

Pass the public key of EVERY machine that will ssh in, from the FIRST run: the orchestrator and each admin
workstation (the one that runs `connect-enroll` in step 6 and `paseo-ct-new --store-password` in step 8). The script
authorizes only the keys given with `--ssh-key <file>` (a FILE path, repeatable). If the admin workstation's key is
missing, `connect-enroll` ends with `FAILED (ssh key refused)` and plain ssh asks for a password of `<admin-user>`,
which does not exist. Keep each workstation's public key as a file on the orchestrator. For a 1Password SSH agent, read
it on that workstation and save the one line:

```bash
# macOS socket shown; adapt on other systems
SSH_AUTH_SOCK="$HOME/Library/Group Containers/2BUA8C4S2C.com.1password/t/agent.sock" ssh-add -L
# copy the line of the key you want into ~/.ssh/<admin-workstation>.pub on the orchestrator
```

```bash
# Dry run: read-only commands still run (pct list on the Proxmox host), nothing is changed
paseo-ct-new <ct> --adopt --flavor <f> --user agent --pve <pve-host> \
  --ssh-key ~/.ssh/<orchestrator>.pub --ssh-key ~/.ssh/<admin-workstation>.pub --dry-run

# Real run (several minutes: apt, Tailscale, 1Password CLI, chezmoi, mise, Paseo)
paseo-ct-new <ct> --adopt --flavor <f> --user agent --pve <pve-host> \
  --ssh-key ~/.ssh/<orchestrator>.pub --ssh-key ~/.ssh/<admin-workstation>.pub
```

Forgot one? Re-run with the extra `--ssh-key`: it is idempotent and adds the key.

Pin a reviewed script with `--ref <tag|sha>` (without it the bootstrap comes from `main`, with a warning). If the CT
is not on the tailnet, the Tailscale key comes from the OAuth client in 1Password (`secret-read`), or from
`--ts-authkey-stdin`; with neither, the bootstrap prints a login URL (`tailscale=login-needed`).

Result lines (stdout of `paseo-ct-new`, last line; the day-1 line is relayed on stderr):

```text
BOOTSTRAP_RESULT status=ok step=done flavor=<f> host=<ct> tailscale=up op=ok alerts=pending tag=pending pw=ok
PASEO_CT_RESULT status=ok step=6 ctid=<ctid> name=<ct> flavor=<f> pve=<pve-host> tailscale=up alerts=pending tag=pending pw=ok
```

| Field | Values | Meaning |
| --- | --- | --- |
| `status` | `ok`, `failed` | `failed`: re-run the SAME command, every step is idempotent |
| `step` | `1..6` / step name | where it stopped (`paseo-ct-new` steps: preflight, create, day 0, key, day 1, registration) |
| `tailscale` | `up`, `login-needed`, `skipped` | `login-needed`: run `sudo tailscale up` in the CT and open the URL |
| `alerts` | `ok`, `pending` | `pending` is normal until step 7 |
| `tag` | `ok`, `pending`, `failed` | `pending`: tag the node (step 3). `failed`: `tag:paseo-ct` is not in `tagOwners` or the ACL is not saved |

On a FRESH container the Paseo CLI exists only as a mise shim (`~/.local/share/mise/shims/paseo`), and `npm -g` installs
into mise's node prefix (`paseo-version` shows `Install : npm -g (<home>/.local/share/mise/installs/node/<ver>)`). A
script started by `sudo` has only the minimal PATH and cannot find it by name, so the bootstrap looks through the shims
and reports `pw=ok|pending`. If `pw=pending`, as `<admin-user>` in the CT run `paseo daemon set-password`, then
`sudo systemctl start paseo.service paseo-health.timer`.

Exit codes: 0 ok, 2 usage (for example several candidate users: add `--user`), 3 prerequisite (no CT of that name:
the closest names are listed), 4 a step failed. Re-running with the same arguments resumes; the daemon password is
not regenerated (step 8).

## 3. Tag the node `tag:paseo-ct`

An untagged node (joined by browser login, or before the tag existed) is owned by your user: it keeps full member
access and is NOT covered by the ACL grants that isolate agent containers. Tagged, it is reachable only as the ACL
allows, and it can reach only what the ACL grants it (the Connect server).

1. Make sure the ACL is saved first: `tag:paseo-ct` in `tagOwners`, plus the grants.
2. On a node that is already joined and user-owned, `tailscale set --advertise-tags` does NOT exist (only
   `tailscale up` has it, and upgrading does not change that), so the bootstrap cannot do it and reports `tag=pending`.
   Use the admin console: Machines, the node's `...` menu, Edit ACL tags, choose `tag:paseo-ct`.
3. Re-run the same `paseo-ct-new` command from step 2: it verifies the tag and the result line shows `tag=ok`.

The node may already be joined to the tailnet (for example by an earlier attempt). Then the tagged one-time key is not
used and the result is `tag=pending` until the node is tagged in the admin console; re-run the same command to see
`tag=ok`. A node that joined with the one-time OAuth key already carries the tag. After tagging, the node leaves your
ownership: Tailscale SSH rules based on `autogroup:self` no longer apply, plain ssh on port 22 works through the
members grant.

Tailscale auto-update is enabled by the bootstrap (`tailscale set --auto-update`, only when the build lists the flag).
Check in the CT:

```bash
tailscale debug prefs | grep -A3 AutoUpdate     # Check and Apply: true
```

## 4. Pin the container's host key and ssh in (admin workstation)

Compare the key the CT really has (read through the Proxmox host) with what the workstation is offered:

```bash
# Real fingerprint, from the ORCHESTRATOR
ssh root@<pve-host> pct exec <ctid> -- ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub

# Offered to the workstation (over the tailnet)
ssh-keyscan -t ed25519 <ct> 2>/dev/null | ssh-keygen -lf -
```

Identical: `ssh-keyscan -t ed25519 <ct> >> ~/.ssh/known_hosts`. Do this once per name you will use (short name,
MagicDNS name `<ct>.<tailnet>.ts.net`).

With a 1Password SSH agent, the agent offers MANY keys and the server drops the connection after a few
(`Too many authentication failures`). Offer only the right one: put its PUBLIC half in a file and tell ssh to use only it.

```bash
# Read the public key from the agent (macOS socket shown; adapt on other systems)
SSH_AUTH_SOCK="$HOME/Library/Group Containers/2BUA8C4S2C.com.1password/t/agent.sock" ssh-add -L
# copy the line of the key you want into ~/.ssh/<key>.pub
```

```text
# ~/.ssh/config
Host paseo-*
    User agent
    IdentityFile ~/.ssh/<key>.pub
    IdentitiesOnly yes
```

Without `User agent`, ssh uses your local login and is refused. If the key was not given at adoption, add it with a
re-run of step 2 plus `--ssh-key ~/.ssh/<key>.pub` (day 0 is idempotent and appends the key). Then, on the ADMIN
WORKSTATION itself, connect once to accept the host key (see step 6 for the comparison):

```bash
ssh <ct> 'id -un; systemctl is-active paseo'     # agent, then active (once the password exists: step 8)
```

## 5. Fleet inventory entry (admin workstation)

`connect-enroll` reads the user and tailnet name of the container from the fleet inventory, so the CT must be there
first. `paseo-ct-new` prints the exact snippet at the end of a run without `--post-enroll` (the `--site` option sets
the site). Required fields by `dot_local/share/fleet/lib/inventory.py`: `tailnet_name`, `site`, `kind`, `critical`;
`ssh_user` is optional for the validator but needed here because the CT has no login of your own name.

```yaml
  <ct>:
    tailnet_name: <ct>
    site: <site>
    kind: chezmoi-linux
    critical: false
    ssh_user: agent
```

It goes under `hosts:`. Edit with the runbook in [SECRETS.md](SECRETS.md#fleet-inventory-document): read the document
(`secret-read --document 'op://Infra/Fleet Inventory' > "$inventory"`, a private local file), add the entry, validate,
then replace the document. The read side is `secret-read --document`; the read-only Connect backend cannot write, so
the write needs your admin `op` session.

```bash
python3 dot_local/share/fleet/lib/inventory.py validate --file "$inventory" &&
  op document edit 'Fleet Inventory' "$inventory" --vault Infra --file-name fleet.yml
```

Delete the local copy afterwards (it is a private inventory).

## 6. Connect enrollment (admin workstation)

Gives the CT a read-only 1Password Connect token (vault `Infra`, `r`) so that it can use `secret-read`.

Pre-step: `connect-enroll` ends with `FAILED (host key unknown: ssh <ct> once to accept it)` on a workstation that never
connected to the container. From the ADMIN WORKSTATION connect once by hand (on macOS with the 1Password SSH agent
socket in `SSH_AUTH_SOCK`, as in step 2):

```bash
ssh <admin-user>@<ct> hostname
# compare the fingerprint ssh shows with the real one, read inside the CT through the hypervisor:
ssh root@<pve-host> pct exec <ctid> -- ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
```

Type `yes` only if the two fingerprints are identical. A different fingerprint is a STOP condition: do not continue,
find out why before anything else. Then:

```bash
op whoami                      # must work: admin session (eval $(op signin) if not)
op connect server list         # the NAME column is what --server wants
connect-enroll --server <connect-server> --url <connect-url> <ct>
```

`--server` is the Connect SERVER NAME shown by `op connect server list`, NOT the host that runs the Connect server.
`--url` is that host's Tailscale URL (`https://<name>.<tailnet>.ts.net[:port]`). Expected output: `<ct>: enrolled`
(`already enrolled` on a re-run, `url fixed` if only the URL was wrong). `--dry-run` prints the plan only.
Several containers in one command: `connect-enroll --server ... --url ... <ct1> <ct2> <ct3>`.

| Output | Cause | Fix |
| --- | --- | --- |
| `FAILED (ssh key refused (too many keys offered: set IdentitiesOnly))` | the ssh agent offers many keys (`too many keys offered`) | `IdentityFile <pub file>` and `IdentitiesOnly yes` in a `Host <prefix>-*` block with `User <admin-user>` (step 4) |
| `FAILED (ssh key refused)` | the workstation's public key was not authorized (plain ssh then asks for a password), or wrong remote user | re-run step 2 with `--ssh-key <workstation pub file>`; `User agent` in ssh config, or `ssh_user: agent` in the inventory entry (step 5) |
| `FAILED (host key unknown: ssh <ct> once to accept it)` | the admin workstation never connected to the CT | `ssh <admin-user>@<ct> hostname` once, compare the fingerprint with the one read through the hypervisor, `yes` only if identical (this step) |
| `FAILED (token create)` | wrong `--server` name, or no admin session | `op whoami`, `op connect server list` |
| `FAILED (install token)` / `FAILED (...)` followed by "revoke it in 1Password" | the token was created but not installed | revoke that token in 1Password (name = `<ct>`), fix the cause, re-run |
| `connect-enroll: not signed in to 1Password` | no admin session | `eval $(op signin)` |

## 7. Root alerts

After enrollment the CT has `~/.config/agent-alert.conf`; install the root copy that `paseo-health` reads:

```bash
paseo-ct-new <ct> --adopt --flavor <f> --user agent --pve <pve-host> --post-enroll
```

It re-runs the (idempotent) bootstrap, then in the CT runs `dotfiles-generated-config alert && agent-alert
--install-system && agent-alert --test`. `--test` sends a REAL message to each alert backend. Success: the result
line shows `alerts=ok`. If it fails (`alerts=pending`), the token is not enrolled yet: step 6.

## 8. Daemon password

The bootstrap generates the daemon password (48 random bytes, base64) and sets it by driving
`paseo daemon set-password` through a pseudo-terminal (the command only reads a terminal), so the daemon stores only a
bcrypt hash in `~/.paseo/config.json`. Why not `PASEO_PASSWORD` in the daemon environment: the daemon runs the agents
as the same unix user, and children inherit the environment (`env`, `/proc/<pid>/environ`): every agent, and anything
it runs, could read the password. A hash in a file the daemon owns has no such leak.

The only plaintext is a root-only copy, `/etc/paseo/daemon.password` (0600, no unit reads it), kept so that you can
store it in the vault. Containers can never write the vault, so from the ADMIN WORKSTATION (session as admin, not a
Connect or service-account token, which the command refuses):

```bash
paseo-ct-new <ct> --flavor <f> --pve <pve-host> --store-password --purge-password-copy
```

It reads the copy as root over `pct exec`, creates the item `Paseo daemon <ct>` (field `password`, vault `Infra`),
and with `--purge-password-copy` deletes the copy only after reading the value back and finding it identical. It is
idempotent. Prerequisites: the admin workstation needs root ssh to the hypervisor (`ssh root@<pve-host> 'pct status
<ctid>'` must work), and the container must be running: `pct exec` fails on a stopped one and the script then reports
`no usable password copy`, so start it first (`ssh root@<pve-host> pct start <ctid>`).

Observed on the first real run from an admin workstation: it printed `stored 'Paseo daemon <ct>' in vault Infra (value
not shown)` and `container copy /etc/paseo/daemon.password deleted: the secret now lives in 1Password and as a hash in
~/.paseo/config.json`. Afterwards the vault password opens the daemon (step 11 returns `200`) and the container keeps
only the bcrypt hash. If a human set the password by hand instead (`paseo daemon set-password` as `<admin-user>`, then
`sudo systemctl start paseo.service paseo-health.timer`), create the item manually with the same name and a `password`
field, so that step 10 and the checks can read it. Rotating the password is not automated.

## 9. Log the agent in, per flavor

As `<admin-user>`, interactively (ssh, or `ssh root@<pve-host> pct exec <ctid> -- sudo -H -u agent bash -l`):

| Flavor | Login |
| --- | --- |
| `claude` | `claude` (browser sign-in: open the printed URL on your workstation) |
| `codex` | `codex login` |
| `opencode` | `opencode auth login` |
| `muse` | `muse`, then sign in (installed by `install-ai --only muse`, sign-in stays manual) |
| others | the CLI's own login (`copilot`, `grok`, `gemini`, `vibe`, ...) |

CLIs owned by `install-ai` (`claude copilot codex grok pi omp agy muse`) are installed by the bootstrap through
`install-ai --only <f>`; `opencode cline gemini vibe` come from mise. OpenCode needs its `postinstall` (it links the
native binary) and mise's default installer (aube) blocks postinstall scripts, hence `allow_builds = ["opencode-ai"]`
on the tool entry in `~/.config/mise/config.toml`. The template (`mise-agents.toml`) already has it. An older host keeps
its old line (existing lines are never rewritten): replace the `npm_args` line by the template's `allow_builds` line,
then reinstall (`mise uninstall npm:opencode-ai && mise install`, see [MISE.md](MISE.md)).

## 10. Register the container on the dispatcher

The farm's own registration script lives in the user's private project, not in this repo; it was adapted the same way
as below (default local daemon, `tcp://` URI). The dispatcher self-updates daily through `agents-update` (versions seen:
0.21.4, 0.21.5, 0.21.6, 0.22.0) and registration changed with Paseo 0.22; `paseo host add --help` is authoritative.

- Talk to the dispatcher's own daemon WITHOUT `--host`: the CLI then uses the local owner socket. `--host
  127.0.0.1:6767` (TCP) answers `Password required` on 0.22.0, while it worked unauthenticated on 0.21.6.
- The REMOTE daemon's password goes in the connection string: `tcp://<ct-ip>:6767?password=<url-encoded password>`. The old
  `host:port?password=` form is rejected with `invalid_connection`. A registration without credentials ends in
  `authentication_failed`; fix it with `paseo host update <registration-id> --connection <new connection>`.
- Never pass the password through `PASEO_PASSWORD` for the add: it authenticates to the daemon chosen by `--host`, not to
  the host being added.
- The label is the routing id (for example `claude`, `opencode`), not the container name.

Read the password from the vault and url-encode it without echoing it (stdin only, `safe=""` so `+ / =` are encoded):

```bash
pw_enc="$(secret-read 'op://Infra/Paseo daemon <ct>/password' \
  | python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.stdin.read().rstrip("\n"), safe=""))')"
paseo host add --label <routing-id> "tcp://<ct-ip>:6767?password=${pw_enc}"
unset pw_enc
paseo host ls          # the new host must show online
```

Before the vault step (step 8), the password can come from the container's root-only copy, read through the hypervisor
and piped into the dispatcher over ssh stdin, never echoed (`<label>` as above):

```bash
ssh root@<pve-host> pct exec <ctid> -- head -1 /etc/paseo/daemon.password \
  | ssh <dispatcher> 'pw_enc="$(python3 -c '"'"'import sys, urllib.parse; print(urllib.parse.quote(sys.stdin.read().rstrip("\n"), safe=""))'"'"')"
      paseo host add --label <routing-id> "tcp://<ct-ip>:6767?password=${pw_enc}"; unset pw_enc'
```

Tradeoff: for the duration of that CLI process the password is in its argv (visible to local users via `ps`) on the
dispatcher. This version of Paseo offers no stdin or environment alternative for `host add`. Mitigations: run it on a
dispatcher you alone use, and rotate if the machine is shared. `<ct-ip>` is `ssh <ct> tailscale ip -4`; the daemon port
is firewalled to `lo` and `tailscale0`, so it is only reachable over the tailnet.

## 11. Verification checklist

| Check | Command | Expect |
| --- | --- | --- |
| ssh as the CT user | `ssh <ct> id -un` | `agent` |
| Root ssh disabled | `ssh root@<ct> true` | `Permission denied` |
| Service | `ssh <ct> systemctl is-active paseo` | `active` |
| Bootstrap state | `ssh <ct> 'bash ~/.local/share/chezmoi/scripts/bootstrap-paseo-ct.sh --check --flavor <f>'` | last line `BOOTSTRAP_RESULT status=ok step=check ...` |
| API without credentials | `curl -sS -o /dev/null -w '%{http_code}\n' http://<ct-ip>:6767/api/status` | `401` |
| API with credentials | see below | `200` |
| Tailscale auto-update | `ssh <ct> "tailscale debug prefs \| grep -A3 AutoUpdate"` | `Check` and `Apply` true |
| Tag | `ssh <ct> "tailscale status --json \| grep -c tag:paseo-ct"` | at least 1 (or the node shows the tag in the console) |
| Alerts | `ssh <ct> agent-alert --test` | one status line per backend, exit 0 (sends a real message) |
| Dispatcher | `paseo host ls` | the host is `online` |
| Real agent | create an agent on that host from the Paseo app | it starts, answers, and runs as `agent` (`ps -u agent` in the CT) |

Authenticated call without the password in argv: curl reads its config on stdin (`-K -`), and the password is read from
the vault by pipe.

```bash
{ printf 'url = "http://<ct-ip>:6767/api/status"\nheader = "Authorization: Bearer '
  secret-read 'op://Infra/Paseo daemon <ct>/password' | tr -d '\n'
  printf '"\n'; } | curl -sS -o /dev/null -w '%{http_code}\n' -K -
```

## 12. Batch mode for many containers

1. Pin the Proxmox host key once (step 1). Adopt each container (step 2), one command per `<ct>`; tag them all in the
   console (step 3).
2. ONE inventory edit with all the entries (step 5).
3. ONE enrollment: `connect-enroll --server <connect-server> --url <connect-url> <ct1> <ct2> <ct3>`.
4. Root alerts and password storage per container:

```bash
for ct in <ct1> <ct2> <ct3>; do
  paseo-ct-new "$ct" --adopt --flavor <f> --user agent --pve <pve-host> --post-enroll
  paseo-ct-new "$ct" --flavor <f> --pve <pve-host> --store-password --purge-password-copy
done
```

(the flavor can differ per container; the second command needs the admin session, so run the loop on the admin
workstation). Then log in (step 9) and register (step 10) each one.

## 13. Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `Host key verification failed` toward the Proxmox host | the key of that exact host string is not in `known_hosts` (batch mode never prompts) | step 1: compare fingerprints, `ssh-keyscan >> ~/.ssh/known_hosts`, use the same string in `--pve` |
| `chezmoi: stat .: permission denied` | `pct exec ... sudo -u` starts in `/root`, unreadable for the CT user | fixed: the bootstrap now runs from `$HOME`. On an old copy, re-run with the current `--ref` |
| `dotfiles-generated-config: command not found` | the script was not part of the selective apply | fixed in the bootstrap. Manual fix, as `<admin-user>`: `chezmoi apply --no-tty --force --recursive=false ~/.local/bin/dotfiles-generated-config` |
| `opencode's postinstall script was not run` | mise's installer (aube) blocks postinstall scripts | `allow_builds` on the opencode entry (step 9), then `mise uninstall npm:opencode-ai && mise install` |
| `unknown flag: --advertise-tags` / `tag=pending` on a joined node | `tailscale set` has no such flag, only `tailscale up` | admin console, Edit ACL tags (step 3) |
| `tag=failed` | `tag:paseo-ct` is not in `tagOwners`, or the ACL is not saved | fix the ACL, re-run |
| Host `authentication_failed` on the dispatcher | wrong or missing password in the connection | `paseo host update <registration-id> --connection "tcp://<ct-ip>:6767?password=<encoded>"` (step 10) |
| `invalid_connection` on `paseo host add` | the old `host:port?password=` form | use `tcp://<ct-ip>:6767?password=<encoded>` (step 10) |
| `Password required` from the dispatcher CLI (0.22.0) | `--host 127.0.0.1:6767` goes over TCP | drop `--host`: the CLI uses the local owner socket (step 10) |
| `pw=pending` in the result line | the CLI was not found by the bootstrap, or the helper failed | as `<admin-user>`: `paseo daemon set-password`, then `sudo systemctl start paseo.service paseo-health.timer` (step 2) |
| `tag=pending` although the node was just adopted | the node was already joined, so the tagged one-time key was not used | tag it in the admin console (step 3), re-run the same command: `tag=ok` |
| `paseo.service` not running, log "No Paseo password yet: not starting" | the automatic password step failed (no python3 or paseo CLI) | as `<admin-user>`: `paseo daemon set-password`, then `sudo systemctl start paseo.service paseo-health.timer`; then create the vault item by hand (step 8) |
| `Too many authentication failures` | the ssh agent offers many keys | `IdentitiesOnly yes` (step 4) |
| Agent runs as root or as the wrong user | the service user is the one given to `paseo-setup --user`; with `--adopt` and no `--user` the detected admin user is used | re-run with `--user agent`; check `systemctl show paseo -p User` |
| Cannot ssh as root after the bootstrap | `PermitRootLogin no` is the point: day 0 wrote `/etc/ssh/sshd_config.d/00-no-root.conf` | log in as `<admin-user>`; root access is `pct exec <ctid> -- bash` on the Proxmox host. To undo: remove that file and restart sshd (see PASEO_CT_BOOTSTRAP.md section 6) |
| `--adopt: no CT named <ct>` (exit 3) | wrong hostname | use a name from the closest list it prints, or from `pct list` |
| `cannot pick the admin user ... Pass --user` (exit 2) | zero or several admin candidates | `--user agent` |
| `store-password: no usable password copy` | already purged, or the bootstrap did not generate one | if the vault item exists nothing to do; else set a password by hand and create the item (step 8) |

More exit-code detail: [PASEO_CT_BOOTSTRAP.md](PASEO_CT_BOOTSTRAP.md) section 6.

## Security notes

| Secret | Where it lives | Who can read it |
| --- | --- | --- |
| Daemon password | bcrypt hash in `~/.paseo/config.json` of the CT; plaintext in `/etc/paseo/daemon.password` (root, 0600) until purged; item `Paseo daemon <ct>` in vault `Infra` | the vault item: every host with a read-only Connect token on `Infra`, and admins. Containers never write the vault |
| Connect token | installed by `secret-read --install-token connect` in the CT (exact path unverified), read-only on `Infra`, one token per container (named `<ct>`) | the CT user. Created and installed through a pipe by `connect-enroll`, never in argv, env or logs; revoke it in 1Password |
| The administrator vault | admin credentials (hypervisor, routers, registrar) | people only, on workstations. Never granted to Connect or a token; `secret-read` refuses it |
| One-time Tailscale key | minted by the OAuth client (item `Tailscale OAuth`, vault `Infra`), 1 h, single use, tag `tag:paseo-ct` | travels on stdin only |
| ssh keys | only public keys are handled by the scripts (`--ssh-key FILE`) | private keys stay in the 1Password SSH agent |

No secret goes in argv except one documented exception: the dispatcher registration of step 10 (`paseo host add`
with the password in the connection string, briefly visible in `ps` on the dispatcher). Everything else uses stdin
(`--ts-authkey-stdin`, `curl -K -`, `op item create -`), pseudo-terminal prompts, or root-only files.
