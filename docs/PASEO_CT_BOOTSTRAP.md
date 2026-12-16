# Paseo container bootstrap (day 1)

`scripts/bootstrap-paseo-ct.sh` turns a fresh Debian or Ubuntu Proxmox LXC container into a
Paseo agent host: Tailscale, the 1Password CLI, chezmoi (selective apply only), the agent CLI of
the chosen flavor, `paseo-setup` and the `agents-update` timer. It is idempotent, resumable and
never prompts, so an orchestrator (`pct exec`, `ssh`) can drive it.

It depends on `agent-host-setup --paseo --agent <name>` and `paseo-setup --provider <id>`.

## Create a container in one command

`paseo-ct-new` (`~/.local/bin`, any tailnet machine) runs the whole flow below up to the secret-needing doors:

```bash
paseo-ct-new paseo-claude-1 --flavor claude --pve pve1 --ssh-key ~/.ssh/id_ed25519.pub --ref <tag|sha>
```

- **Where it runs**: if `pct` exists locally the machine is the Proxmox host and everything runs locally (`sudo -n` when not root). Otherwise it drives `--pve <host>` (or `PASEO_PVE_HOST`) over SSH as `--pve-user` (default `root`; not root means `sudo -n`). Neither: exit 3.
- **Steps**: preflight (flavor, hostname, free CT id, template) then `pct create` (unprivileged, `nesting=1`, `/dev/net/tun` lines appended once, `onboot`), start, day 0 (`pct-bootstrap` when installed on the host, else the repo copy at `--ref`), Tailscale key, day 1 (this script, copied into the CT and run as the admin user). Re-running the same command resumes the existing CT of that name.
- **Tailscale key, first available wins**: `--ts-authkey-stdin` or `TS_AUTHKEY`; else a one-time key (not reusable, preauthorized, 1 h, tag `--ts-tag`, default `tag:paseo-ct`) minted through the Tailscale OAuth client stored in `op://Infra/Tailscale OAuth/{client-id,client-secret}` (read with `secret-read`; the client needs the `auth_keys` scope and the tag); else none and the bootstrap prints the login URL (`tailscale=login-needed`). The key goes to the CT on stdin only, never in an argument, the output or a log.
- **Manual doors** (printed, never run): fleet inventory entry, `connect-enroll --server satanas --url <connect url> <host>` (needs an admin 1Password sign-in), the agent login, `bin/register-hosts.sh`. After the enroll, re-run with `--post-enroll` (or by hand `dotfiles-generated-config alert && agent-alert --install-system && agent-alert --test` in the CT).
- **Output**: logs on stderr, one stdout line `PASEO_CT_RESULT status=ok|failed step=<1-6> ctid=<id> name=<n> flavor=<f> pve=<local|host> tailscale=<..> alerts=<..>`. Exit `0` ok, `2` usage, `3` prerequisite (no `pct`/`--pve`, no template, bootstrap exit 3), `4` a step failed (resume by re-running). `--dry-run` prints every command, changes nothing.

Options: `--ctid --template --storage --cores --memory --disk --bridge --user --ssh-key --ts-tag --ts-oauth-item --ref --repo --connect-url` (see `paseo-ct-new --help`). Without `--ref` the script and `pct-bootstrap` come from the local checkout when run inside the repo, else from `main` (unpinned, warned).

The manual alternative is the 4-step flow below.

## The 4-step flow (manual alternative)

1. **Day 0, on the Proxmox host**: `pct-bootstrap <ctid> --user <admin>` creates the admin user
   with passwordless sudo and disables root SSH.
2. **Day 1, in the container, as the admin user** (never root):

   ```bash
   curl -fsSL https://raw.githubusercontent.com/jsoyer/dotfiles/<ref>/scripts/bootstrap-paseo-ct.sh \
     | TS_AUTHKEY=... bash -s -- --flavor claude --ref <ref>
   ```

3. **Day 1b, from a workstation**: `connect-enroll ...` pushes a 1Password Connect token to the
   container (it must be in the fleet inventory). See [SECRETS.md](SECRETS.md).
   Then, on the container, install the Telegram config for root units (`paseo-health` reads only
   `/etc/agent-alert.conf`): `dotfiles-generated-config alert && agent-alert --install-system`.
   Until then the result line says `alerts=pending` and "Paseo is down" never reaches Telegram.
4. **Agent login**: log the agent in on the container, then register it on the dispatcher.

## Pinning

`<ref>` in the URL and `--ref` must be the same tag or sha. `main` works but is not pinned: the
script warns. The URL fetches the script, `--ref` selects the dotfiles checkout used by chezmoi.

## Options

| Option | Meaning |
| --- | --- |
| `--flavor NAME` | required: claude codex copilot grok pi omp agy opencode cline gemini vibe (`muse` is unsupported; `agy` maps to the `antigravity` provider) |
| `--ref`, `--repo` | dotfiles ref (default `main`) and repo (default `jsoyer/dotfiles`) |
| `--connect-url` | 1Password Connect URL (default `https://satanas.tail79ff1.ts.net:8443`) |
| `--no-tailscale` | skip Tailscale |
| `--ts-authkey-stdin` | read the auth key from the first stdin line (needs a real pipe, not `curl | bash`) |
| `--dry-run`, `--check` | print the plan / the state, change nothing |
| `--yes` | accepted for orchestrators; the script never prompts |

The Tailscale auth key comes from `TS_AUTHKEY` or stdin only, never from an argument. It is never
printed and is unset afterwards. With a recent `tailscale` it goes through a 0600 temp file
(`--auth-key=file:`); an older client without `file:` support makes the script stop (exit 3) rather than put the key in argv, where `ps` would show it.
Without a key the script runs `tailscale up --timeout=20s`, prints the login URL and carries on
(`tailscale=login-needed`).

## Orchestrator contract

Logs go to stderr. The last stdout line is always:

```
BOOTSTRAP_RESULT status=ok|failed step=<name> flavor=<f> host=<h> tailscale=up|login-needed|skipped op=ok|missing alerts=ok|pending
```

Exit codes: `0` ok, `2` bad usage, `3` prerequisite missing (root, sudo, apt, `/dev/net/tun`),
`4` a step failed. Steps: prereq, tailscale, op, chezmoi, config, init, apply, agent-host, paseo,
timer, alerts (non-fatal: `alerts=ok` when `~/.config/agent-alert.conf` existed and
`agent-alert --install-system` succeeded, else `pending`). Re-running resumes: each step is
idempotent. `--check` prints the same line (exit 4 and `step=` the first missing step when the container is not fully bootstrapped).

## What chezmoi applies

`chezmoi init --no-tty` runs no script. The apply is selective (parents non-recursive) and writes
only: `~/.local/bin/{secret-read,agent-host-setup,paseo-setup,paseo-version,agents-update,agent-alert,install-ai}`,
`~/.config/secret-read/config` and `~/.local/share/agent-host/mise-agents.toml`. No `run_*` script
runs; the seed `~/.config/chezmoi/chezmoi.toml` answers every prompt of `.chezmoi.toml.tmpl`
(`package_profile = "base"`, `op_backend = "connect"`).

## Requirements

- **Tailscale ACL** must let the container reach `satanas:8443` (the Connect server).
- **LXC**: `/dev/net/tun` must exist. On the Proxmox host add to `/etc/pve/lxc/<ctid>.conf`, then
  restart the container:

  ```
  lxc.cgroup2.devices.allow: c 10:200 rwm
  lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file
  ```

  Nesting (`features: nesting=1`) is recommended for systemd services in the container.
