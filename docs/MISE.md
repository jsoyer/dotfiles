# mise: installed tools and workflows

This guide documents how mise is installed, what it manages in these dotfiles,
and the commands used to inspect, install, update, and remove tools. The
declarations live in chezmoi templates; the rendered files on a machine are
derived from its OS, architecture, machine profile, and package profile.

## Where mise is used

mise itself is installed on macOS and Linux. Homebrew or Linuxbrew supplies it
when a compatible bottle is available; Intel macOS and Linux hosts without a
usable bottle use the checksum-verified upstream release binary. Windows gets
mise from Scoop. On Intel macOS and standalone-binary Linux hosts, `sysup`
runs `mise self-update`; package-manager installations are updated by their
package manager. Shell activation is configured for zsh, bash, and nushell.
Shims also support non-interactive shells and services.

`ssh host <command>` (non-interactive) finds mise shims and `~/.npm-global/bin` through two paths. zsh hosts: `dot_zprofile.tmpl` appends both dirs (only if present, no duplicates) via `~/.zshenv` -> `~/.zprofile`. bash hosts: `agent-host-setup` inserts a one-line PATH preamble before the Ubuntu `case $- in ... return` guard of `~/.bashrc` (marker: "PATH pour les shells non interactifs"). Interactive order is unchanged (`01-path.zsh`, `mise activate`).

The global chezmoi config is [dot_config/mise/config.toml.tmpl](../dot_config/mise/config.toml.tmpl):

| Host type | Global mise tools | Main source |
|---|---|---|
| Work Mac (`mac-pro`) | node, Python, Go, Rust, Ruby, Java | mise core backends |
| Intel Mac | Same language runtimes plus CLI tools | mise core, `aqua`, and `conda` |
| Personal Apple Silicon Mac | Empty global tool list | Homebrew supplies the global runtimes and tools |
| Linux desktop | Empty global tool list | Native package manager supplies global tools |
| 64-bit Raspberry Pi (not `base`) | atuin | System packages, plus atuin from mise (`aqua`) |
| Debian, 32-bit Raspberry Pi, and Linux servers | Empty global tool list | System packages; mise remains available for projects |
| Windows | Empty global tool list | Scoop supplies global tools |

Debian's apt atuin is too old to open a `history.db` written by atuin 18.13+
(`migration 20260224000100 was previously applied but is missing`), so 64-bit
Pis take atuin from mise and `run_after_remove-apt-atuin` removes the apt
package once `mise which atuin` works. Upstream ships no 32-bit ARM binary.
Keep `history.db`: a current atuin reads it as is.

An empty `[tools]` means these dotfiles do not install global tool versions on
that host. A project can still declare its own versions in `mise.toml` or
`.tool-versions`.

### Intel Mac CLI tools

Intel Macs use prebuilt `aqua:` releases rather than Homebrew formulae that
would need source builds. The base package profile includes chezmoi, carapace,
ripgrep, fd, bat, fzf, jq, zoxide, starship, and Neovim. The full profile adds
tools including yq, GitHub CLI, lazygit, uv, just, k9s, Helm, lazydocker, SOPS,
watchexec, xh, yazi, Zellij, Ruff, direnv, tealdeer, jj, OpenTofu, Hugo,
Trivy, Kubescape, rclone, Syncthing, bottom, Nushell, doggo, dua, DuckDB, fx,
Git LFS, rust-analyzer, LuaLS, StyLua, Tailwind CSS, sesh, worktrunk, OpenCode,
Bun, CMake, Rancher CLI, virtctl, ktop, lazyjournal, jjui, Teleport,
resvg, and Beads. `eza`, Ruby, atuin, and git-delta come from prebuilt
conda-forge packages on Intel.

The exact conditions and declarations are in the config template; edit that
template when changing the shared fleet definition. `chezmoi apply` renders it
and the associated run-on-change script installs declared tools with `mise
install`.

## Project tools

Use a project-local declaration when a repository needs a particular runtime or
CLI. Run the command from the project directory:

```sh
mise use node@lts              # write the request to mise.toml
mise use python@3.13
mise trust                     # trust this project's mise.toml once
mise install                   # install its requested versions
mise current                   # show the active versions here
```

Use `mise use --global TOOL@REQUEST` only when the tool should be available as
a global user default. `latest` follows the newest release; `lts` follows the
current LTS stream; `stable` follows the backend's stable channel. An exact
version is appropriate when a project requires reproducibility.

## Everyday commands

```sh
mise ls                         # installed tools and versions
mise current                    # versions selected in this directory
mise latest node                # newest version mise can resolve
mise outdated                   # installed tools with available upgrades
mise install                    # install configured tools not present yet
mise upgrade                    # update tools without editing version requests
mise upgrade --bump             # advance eligible requests to newer releases
mise prune                      # remove versions no longer referenced
mise exec node@lts -- node -v   # run a command with a selected version
mise run                         # list/run project tasks from mise.toml
```

`mi`, `mii`, `miu`, `mil`, `mic`, `mie`, `mir`, `mio`, and `miup` are shell
aliases for mise and common commands. `sysup` runs `mise upgrade` on macOS and
Linux and also refreshes mise itself when it is the standalone release binary.

## Agent host tools and Paseo

Headless agent hosts use a separate config template:
[mise-agents.toml](../dot_local/share/agent-host/mise-agents.toml). The shared
agent CLIs owned by mise are declared there and copied to
`~/.config/mise/config.toml` by `agent-host-setup` (not verified on Windows/macOS;
headless agent hosts are Linux-only). Most agent CLI versions are pinned as a
tested set so `agents-update` can restore the config if a CLI fails its smoke
test. Node tracks `lts`; the updater resolves and pins the tested version when
it updates the set.

The agent-host config (`dot_local/share/agent-host/mise-agents.toml`) manages
Node, Bun, uv, OpenCode v1 (`opencode-ai`) and v2 (`@opencode/cli`), Cline,
Obsidian Headless, Gemini CLI, Mistral Vibe, and RTK. Paseo is not declared
there: `agent-host-setup --paseo` installs it with `npm install -g` (below).

mise does not run dependency install scripts for `npm:` tools, and its default
installer (aube) ignores `npm_args`, so `--ignore-scripts=false` has no effect.
OpenCode v1 and v2 need their `postinstall` (it links the native binary), hence
`allow_builds = ["opencode-ai"]` / `["@opencode/cli"]` on those two entries only
(https://mise.jdx.dev/dev-tools/backends/npm.html, needs a recent mise). A host
whose `~/.config/mise/config.toml` already has the old `npm_args` line keeps it
(existing lines are never rewritten): replace it by hand, then
`mise uninstall npm:opencode-ai && mise install`.

Seven AI CLIs are owned by `install-ai` (`install-ai --list-owned`: `claude`,
`copilot`, `codex`, `grok`, `pi`, `omp`, `agy`) using each vendor's official
installer/channel (one channel per CLI), so they are never declared in
`mise-agents.toml`. When `agent-host-setup` runs, it invokes `install-ai` and
removes any old mise copy/pin of those seven CLIs once the native binary answers
`--version`. Cursor Agent and Devin are retired/not mise-managed.

Paseo is optional and is **not a mise tool**: it is a real `npm -g` install of
`@getpaseo/cli`, which follows the latest stable release. Why: the Paseo daemon's
own UI "Update" button (`@getpaseo/server` `npm-global-cli.js` /
`daemon-self-updater.js`) only works on a genuine global npm install. It needs
`npm -g ls @getpaseo/cli` to list the package, refuses a symlinked install,
requires the running server to live inside that install, and runs
`npm install -g @getpaseo/cli@latest`. A mise install (under
`~/.local/share/mise/installs/`) fails all of that. The daemon restart after the
update is a separate request: the daemon exits and systemd restarts it.

```sh
agent-host-setup --paseo     # install + migrate (below), idempotent
paseo-version                # reports "Install : npm -g (<prefix>)"
agents-update --dry-run
update-paseo
```

`agent-host-setup --paseo` on an existing host: `npm install -g
@getpaseo/cli@latest`, then backs up the mise config
(`<config>.bak-agent-host-paseo`), removes the `"npm:@getpaseo/cli"` entry,
runs `mise uninstall --all npm:@getpaseo/cli` and `mise reshim`, then runs
`sudo -n ~/.local/bin/paseo-setup --user $USER` (when `paseo.service` exists),
which rewrites the unit and restarts it. Each step is skipped when already done.
`paseo.service` runs the npm-global binary (`$(npm prefix -g)/bin/paseo`, else
`~/.npm-global/bin/paseo`) through `/usr/bin/env`; node still comes from the
mise shims on the unit's `PATH`.

A local systemd drop-in (`/etc/systemd/system/paseo.service.d/*.conf`) that
resets and redefines `ExecStart=` (e.g. an old SELinux wrapper running a mise
shim) overrides the unit `paseo-setup` writes, and breaks the service at its next
restart once the mise copy is gone. `paseo-setup` warns (naming the file and the
fix: move it to `/root/*.bak`, `daemon-reload`, restart) but never moves it, and
`paseo-version` flags a service not running the npm binary. After any migration,
check `systemctl show paseo -p ExecStart --value`.

Updates: `agents-update` (timer) and `update-paseo` run
`npm install -g @getpaseo/cli@latest` for Paseo and `mise upgrade --bump --pin
--no-prune` for the rest. The Paseo version before the upgrade is recorded in
`~/.local/state/agents-update/paseo-previous-version`, the smoke test is
`paseo --version`, and `paseo.service` is restarted when the version changed
(`--restart-on paseo=paseo.service`). Paseo's failure is reported independently
and does not roll back the other agent tools. `update-paseo` updates the whole
agent CLI set, as well as Paseo.

Rollback of Paseo alone (the failure alert prints this command):

```sh
npm install -g @getpaseo/cli@<previous version>
sudo systemctl restart paseo.service
```

A host that still has Paseo in mise is skipped by `agents-update` with a hint to
run `agent-host-setup --paseo`.

Smoke test retries: a CLI that fails `--version` is probed again (3 attempts,
60 / 120 / 180 s timeouts, 5 s pause; `AGENTS_UPDATE_SMOKE_TIMEOUTS` and
`AGENTS_UPDATE_SMOKE_PAUSE` override) and is BROKEN only if every attempt fails,
so a Raspberry Pi busy right after heavy installs is not misread as a broken
CLI. The log and the alert say `timeout` or `exit N`, the attempts made, and
that the set was rolled back. The mise and Paseo paths are independent: a mise
rollback does not skip the Paseo update, a Paseo failure does not roll back mise,
and the run exits 1 if either failed (each with its own alert). Note that
`/usr/local/bin/agents-update` is a tiny launcher written by `--install-timer`
(SELinux forbids systemd to run a script under `/home`): it execs
`~/.local/bin/agents-update`, so a `chezmoi update` is enough (hosts without
chezmoi copy the script there). Re-run `--install-timer` once to migrate an old
full root copy (kept as `agents-update.bak-<date>`; rollback: move it back) and
whenever the timer itself changes.

For other agent tools, `agents-update --dry-run` previews the pinned upgrade
group. `AGENTS_UPDATE_HOLD` can hold tool names from automatic upgrades; the
default holds `aqua:rtk-ai/rtk` on CPUs without AVX2. A weekly prune removes
old versions only after the rollback window.

## One agent per CT

A Paseo container carries a single agent ("flavor"). `agent-host-setup --agent NAME`
installs the common base (prerequisites, mise, node/bun/uv, rtk, PATH blocks) and only
that CLI, then `sudo paseo-setup --user <name> --provider <id>` enables only that
provider in `~/.paseo/config.json` (every other known provider gets `enabled=false`;
other keys are untouched; without `--provider` nothing changes).

| `--agent` | channel | `--provider` id |
|-----------|---------|-----------------|
| claude, codex, copilot, pi, omp | `install-ai --only NAME` | same name |
| agy | `install-ai --only agy` | `antigravity` |
| grok | `install-ai --only grok` | `grok` |
| opencode (v1), cline, gemini, vibe | only that tool merged into the mise config | `opencode`, -, `gemini`, - |
| muse | not supported yet (exit 2) | `muse` |

The choice is stored in `~/.config/agent-host/agent` and reused by later runs without
`--agent`; `--check` then reports only that agent. `agents-update` needs no filter: it
upgrades the tools of the mise config (only the base and the chosen tool) and skips
CLIs that are not installed.

## Editing and removing tools

- Shared fleet tool: edit `dot_config/mise/config.toml.tmpl` with its
  profile/OS conditions, then `chezmoi apply` on a representative host.
- Agent host tool: edit `dot_local/share/agent-host/mise-agents.toml`; rerun
  `agent-host-setup` to merge newly declared entries. Existing entries are
  intentionally preserved. For Paseo, `agent-host-setup --paseo` removes any
  old mise entry and installs it with `npm install -g`.
- Project tool: edit the repository's `mise.toml` or `.tool-versions`.
- Remove a global managed tool by deleting its declaration from the owning
  template/config and applying the change. On hosts where the install script
  prunes unused versions, `mise prune` removes the now-unreferenced install.
  For project tools, remove the project declaration and then run `mise prune`.

If chezmoi owns `~/.config/mise/config.toml`, do not hand-edit that generated
file: change the source template. Agent hosts may instead set
`MISE_GLOBAL_CONFIG_FILE` to a separate file; in that case, edit the config
that `agent-host-setup` actually uses. Back up hand-maintained agent-host
configs before running setup because setup may add missing tools and the
explicit `--paseo` option removes Paseo's mise entry (backup kept).

## Version request versus installed version

The version in a config is a request, not always an exact installed version.
`mise upgrade` updates what the request selects while preserving the request;
`mise upgrade --bump` advances eligible requests. `--pin` writes the resolved
version back as an exact request. It is intentionally used for the agent CLI
rollback set; Paseo is not in mise at all. See the [mise upgrade
reference](https://mise.jdx.dev/cli/upgrade.html) and [version request
reference](https://mise.jdx.dev/dev-tools/versions.html).
