# Proxmox MCP server (tailnet)

One MCP server lets every AI agent of the tailnet administer the Proxmox host
`REDACTED-HOST`. This page explains how to **add it to an agent host** (`proxmox-mcp-add`)
and how the server side is built.

## Endpoint

| | |
|---|---|
| URL | `https://proxmox-mcp.<tailnet>.ts.net/mcp` (Streamable HTTP, tailnet only, no Funnel); `proxmox-mcp-add` derives it from `tailscale status --json` |
| Auth | `Authorization: Bearer <key>` (requests without it get `401`) |
| Key | only on CT 213, in `/home/mcp/.config/proxmox-mcp/env` (`MCP_API_KEY=`), never in this repo |
| Rights | full Proxmox administration (`mcp@pve`, role `Administrator` on `/`) + `pct exec` in containers |

The key is equivalent to root on the hypervisor: never paste it into a repo, a
chat or a world-readable file.

## Add the server to an agent host

`proxmox-mcp-add` (deployed by chezmoi in `~/.local/bin`; a wrapper around the generic
[`mcp-add`](MCP_SERVERS.md)) writes the `proxmox`
entry into every agent config found in `$HOME` for the current user. The key is
read from stdin, so run it **from the Proxmox host**, piping the key straight from
CT 213 into the target container:

```bash
# on REDACTED-HOST, as root — <CTID> = target container, <user> = the agents' user
pct exec 213 -- grep -oP '(?<=MCP_API_KEY=).*' /home/mcp/.config/proxmox-mcp/env \
  | pct exec <CTID> -- su - <user> -c 'proxmox-mcp-add'

# check without changing anything
pct exec <CTID> -- su - <user> -c 'proxmox-mcp-add --check'
```

For a host that is not a container of `REDACTED-HOST`, fetch the key over SSH instead
(`ssh root@REDACTED-HOST pct exec 213 -- grep ...`) and pipe it the same way, or set
`PROXMOX_MCP_KEY` for the duration of one command.

Behaviour:

- idempotent: an existing `proxmox` entry is left as is;
- each modified file is backed up once as `<file>.bak-mcp-proxmox-<YYYYMMDD>` and
  forced to `0600`;
- supported clients receive env-var references (`MCP_PROXMOX_TOKEN`, exported into
  `~/.zsh/secrets.zsh` and `~/.bash/secrets.bash` by `dotfiles-generated-config
  secrets` from `~/.config/mcp-keys/proxmox.key`, or `{file:...}` for
  chezmoi-managed opencode) rather than literal tokens — Cursor keeps a literal
  key in `~/.cursor/mcp.json` (`0600`) because GUI launches may not inherit shell
  env; see [MCP_SERVERS.md](MCP_SERVERS.md);
- agents without a config directory are skipped (`absent`);
- `cursor-agent` is pre-approved (`agent mcp enable proxmox`), otherwise it reports
  `not loaded (needs approval)`;
- restart running agent sessions or daemons (Paseo, T3 Code, OpenBot) to pick
  the server up.

| Agent | Config written |
|---|---|
| Claude Code | `~/.claude.json` → `mcpServers.proxmox` (`type: http`) |
| Codex | `~/.codex/config.toml` → `[mcp_servers.proxmox]` (`url`, `http_headers`) |
| opencode | `~/.config/opencode/opencode.json` (or a plain-JSON `.jsonc`) → `mcp.proxmox` (`type: remote`) |
| Gemini CLI | `~/.gemini/settings.json` → `mcpServers.proxmox` (`httpUrl`) |
| Cursor agent | `~/.cursor/mcp.json` → `mcpServers.proxmox` + approval |
| Copilot CLI | `~/.copilot/mcp-config.json` → `mcpServers.proxmox` (`type: http`) |
| omp (oh-my-pi) | `~/.omp/agent/mcp.json` → `mcpServers.proxmox` (`type: http`) |
| Grok | `~/.grok/config.toml` → `[mcp_servers.proxmox]` (`url`, `headers`) |
| vibe | `~/.vibe/config.toml` → `[[mcp_servers]]` with static auth headers |
| Hermes | `~/.hermes/config.yaml` → `mcp_servers.proxmox` |
| Devin | not written: its CLI only takes the header in argv (key visible in `ps`); add it by hand in devin's MCP settings |

Not covered: **pi** (no MCP support), **cline** (interactive wizard only), Claude
Desktop on Windows (its connectors are called from Anthropic's cloud, which cannot
reach the tailnet; it would need an `npx mcp-remote` bridge).

Pitfall — **Gemini** only loads MCP servers in trusted folders: outside a folder
listed in `~/.gemini/trustedFolders.json`, `gemini mcp list` shows `Disabled`.

Deployed on 2026-12-01: Claude Code on `REDACTED-HOST` (root), CT 207 `openbot` (user
`openbot`), CT 210 `t3code` and CT 211 `paseo` (user `jeromesoyer`). CT 205
`orcadev` no longer runs Orca (retired 2026-12-02).

## Server side (CT 213 `proxmox-mcp`)

Not managed by chezmoi; documented here to rebuild it.

- Debian 13 unprivileged LXC, 1 vCPU / 512 MiB, `onboot: 1`, `/dev/net/tun` bound
  for Tailscale.
- [ProxmoxMCP-Plus](https://github.com/RekklesNA/ProxmoxMCP-Plus) installed with
  `uv tool install proxmox-mcp-plus` for user `mcp`; systemd unit `proxmox-mcp`
  (`EnvironmentFile=/home/mcp/.config/proxmox-mcp/env`, config
  `/home/mcp/.config/proxmox-mcp/config.json`, transport `STREAMABLE` on
  `127.0.0.1:8000`, `allowed_hosts` includes the tailnet MagicDNS name).
- Exposed with `tailscale serve --bg --https=443 http://127.0.0.1:8000`.
- Proxmox API: token `mcp@pve!mcp` (privsep 0, `Administrator` on `/`), host
  = the hypervisor's LAN IP, `verify_ssl: true` thanks to `pve-root-ca` installed in the CT.
- Container commands (`execute_container_command`): SSH to host user `mcp-agent`
  (key only, password locked, sudoers limited to `/usr/sbin/pct exec *`),
  `command_policy.mode: audit_only`, `allow_node_commands: false`.
- Updates: `proxmox-mcp-update.timer` daily at 04:45 (`uv tool upgrade` then
  restart).

Host certificate: `pveproxy` serves a custom `/etc/pve/local/pveproxy-ssl.pem`
signed by `pve-root-ca` (SAN: the host short name, its local and public domain names,
`localhost`, the IPs of every bridge, the Tailscale IP, loopback). It is
**not renewed automatically** and expires on 2029-03-05.
