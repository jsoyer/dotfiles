# Tailnet MCP servers for the agents (`mcp-add`)

Shared MCP servers run once on the tailnet (Streamable HTTP, Tailscale Serve, a Bearer
key) and every agent host points its agents at them.

| Name | Server | Path | What |
|---|---|---|---|
| `proxmox` | CT `proxmox-mcp` | `/mcp` | Proxmox administration — see [PROXMOX_MCP.md](PROXMOX_MCP.md) |
| `obsidian-<vault>` | CT `obsidian-mcp` | `/<vault>/mcp` | read/write one Obsidian vault (mcpvault) |

## Add a server to an agent host

`mcp-add` (chezmoi, `~/.local/bin`) writes the entry into every agent config found in
`$HOME` for the current user: Claude Code, Codex, opencode, Gemini CLI, Cursor agent
(pre-approved), Copilot CLI, omp, Grok, vibe, hermes. devin and cline are reported,
not written (devin's CLI would put the key in argv; cline is interactive only).

The key is read from **stdin** only, so pipe it from where it lives:

```bash
# on the Proxmox host, as root — <CTID>/<user> = target container and agents' user
pct exec <server-CT> -- sed -n 1p /etc/obsidian-mcp/<vault>.keys \
  | pct exec <CTID> -- su - <user> -c 'MCP_NAME=obsidian-<vault> MCP_HOST=obsidian-mcp MCP_PATH=/<vault>/mcp mcp-add'

MCP_NAME=obsidian-<vault> MCP_HOST=obsidian-mcp MCP_PATH=/<vault>/mcp mcp-add --check
```

`proxmox-mcp-add` is the same tool with `MCP_NAME=proxmox MCP_HOST=proxmox-mcp`.

Behaviour:

- the URL is `https://<MCP_HOST>.<tailnet suffix><MCP_PATH>`, the suffix read from
  `tailscale status --json` (or give `MCP_URL`);
- idempotent; each modified file is backed up once as `<file>.bak-mcp-<name>-<date>`
  and forced to `0600`;
- the URL and key are also stored in `~/.config/mcp-keys/<name>.url` / `.key` (`0600`,
  directory `0700`). The chezmoi template of opencode reads them: on a machine where
  `opencode.json` is managed by chezmoi, `mcp-add` leaves that file alone and the next
  `chezmoi apply` adds the server, with `{file:~/.config/mcp-keys/<name>.key}` as the
  key, so no secret ever enters this repository;
- restart running agent sessions/daemons (Paseo, T3 Code, OpenBot) to load the server.

## The Obsidian server (CT `obsidian-mcp`)

- **LiveSync daemon** per vault: `livesync-cli <db> --vault ~/vaults/<vault> daemon`
  (settings from the vault's Setup URI, `liveSync`/`syncOnSave` on), so a note written
  by an agent reaches the devices within seconds, and the nightly Git sync picks it up.
- **mcpvault** (`@bitbonsai/mcpvault`) behind **supergateway** (stdio → Streamable HTTP,
  stateful), one instance per vault on `127.0.0.1`, keys in
  `/etc/obsidian-mcp/<vault>.keys` (one per line: one per client family, revocable).
  mcpvault refuses dotfiles, `.obsidian` and `.git`.
- **Caddy** on `127.0.0.1:8080` routes `/<vault>/*` to its instance; **Tailscale Serve**
  publishes it on the tailnet only (no Funnel, no public tunnel).
- Bulk reorganisations do not go through the MCP server: see
  [VAULT_REORG.md](VAULT_REORG.md).
