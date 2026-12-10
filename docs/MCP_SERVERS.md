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
- the URL and key are stored in `~/.config/mcp-keys/<name>.url` / `.key` (`0600`,
  directory `0700`). `dotfiles-generated-config secrets` reads `*.key` there and
  exports `MCP_<NAME>_TOKEN` (upper-snake of `<name>`, e.g. `MCP_OBSIDIAN_JSOYER_TOKEN`)
  into `~/.zsh/secrets.zsh` (and `~/.bash/secrets.bash` when `~/.bash` exists), so no
  separate secret loader is needed;
- supported clients receive env-var references (or `{file:...}` for chezmoi-managed
  opencode) rather than literal bearer tokens; run `dotfiles-generated-config secrets`
  and restart running agent sessions/daemons (Paseo, T3 Code, OpenBot) to load the server.

### Per-client token reference syntax

Verified against the installed CLIs / official schemas:

| Client | Config file | Token reference written by `mcp-add` | Notes |
|---|---|---|---|
| Claude Code | `~/.claude.json` | `"headers": {"Authorization": "Bearer ${MCP_<NAME>_TOKEN}"}` | Native `${VAR}` / `${VAR:-default}` header expansion |
| Codex | `~/.codex/config.toml` | `bearer_token_env_var = "MCP_<NAME>_TOKEN"` | Reads bearer token from named env var (`env_http_headers` also available for custom headers) |
| OpenCode (chezmoi) | `~/.config/opencode/opencode.json` | `"headers": {"Authorization": "Bearer {file:~/.config/mcp-keys/<name>.key}"}` | Rendered by `opencode.json.tmpl` (`mcp-add` leaves file untouched) |
| OpenCode (unmanaged) | `~/.config/opencode/opencode.json[c]` | `"headers": {"Authorization": "Bearer {env:MCP_<NAME>_TOKEN}"}` | Native `{env:VAR}` substitution |
| Gemini CLI | `~/.gemini/settings.json` | `"headers": {"Authorization": "Bearer ${MCP_<NAME>_TOKEN}"}` | Native `$VAR` / `${VAR}` expansion across settings |
| Copilot CLI | `~/.copilot/mcp-config.json` | `"headers": {"Authorization": "Bearer ${MCP_<NAME>_TOKEN}"}` | Native `${VAR}` expansion |
| omp (oh-my-pi) | `~/.omp/agent/mcp.json` | `"headers": {"Authorization": "Bearer ${MCP_<NAME>_TOKEN}"}` | Native `${VAR}` / `${VAR:-default}` expansion |
| Grok | `~/.grok/config.toml` | `bearer_token_env_var = "MCP_<NAME>_TOKEN"` | Reads bearer token from named env var |
| Vibe | `~/.vibe/config.toml` | `[mcp_servers.auth] type = "static"`, `api_key_env = "MCP_<NAME>_TOKEN"` | Static auth helper formats `Bearer {token}` from env var |
| Hermes | `~/.hermes/config.yaml` | `headers: { Authorization: "Bearer ${MCP_<NAME>_TOKEN}" }` | Native `${VAR}` / `${env:VAR}` interpolation |
| Cursor | `~/.cursor/mcp.json` | **Literal token (`0600`)** | Config supports `${env:VAR}`, but GUI-launched Cursor (e.g. macOS) may not inherit shell env from `secrets.zsh`; `mcp-add` prints that literal is kept |

## The Obsidian server (CT `obsidian-mcp`)

- **LiveSync daemon** per vault: `livesync-cli <db> --vault ~/vaults/<vault> daemon`
  (settings from the vault's Setup URI, `liveSync`/`syncOnSave` on), so a note written
  by an agent reaches the devices within seconds, and the nightly Git sync picks it up.
- **mcpvault** (`@bitbonsai/mcpvault`) behind **supergateway** (stdio → Streamable HTTP,
  stateful), one instance per vault on `127.0.0.1`, keys in
  `/etc/obsidian-mcp/<vault>.keys` (one per line: one per client family, revocable).
  **Comment convention:** annotate each key with its client family (`# <client-family>`
  on the line above the key, or inline `# <client-family>` if the consumer strips
  comments) so individual client families can be rotated or revoked without guesswork;
  check the target line number before piping `sed -n <N>p /etc/obsidian-mcp/<vault>.keys`
  to `mcp-add`. mcpvault refuses dotfiles, `.obsidian` and `.git`.
- **Caddy** on `127.0.0.1:8080` routes `/<vault>/*` to its instance; **Tailscale Serve**
  publishes it on the tailnet only (no Funnel, no public tunnel).
- Bulk reorganisations do not go through the MCP server: see
  [VAULT_REORG.md](VAULT_REORG.md).
