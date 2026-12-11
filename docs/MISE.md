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

The global chezmoi config is [dot_config/mise/config.toml.tmpl](../dot_config/mise/config.toml.tmpl):

| Host type | Global mise tools | Main source |
|---|---|---|
| Work Mac (`mac-pro`) | node, Python, Go, Rust, Ruby, Java | mise core backends |
| Intel Mac | Same language runtimes plus CLI tools | mise core, `aqua`, and `conda` |
| Personal Apple Silicon Mac | Empty global tool list | Homebrew supplies the global runtimes and tools |
| Linux desktop | Empty global tool list | Native package manager supplies global tools |
| Debian, Raspberry Pi, and Linux servers | Empty global tool list | System packages; mise remains available for projects |
| Windows | Empty global tool list | Scoop supplies global tools |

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
Obsidian Headless, Gemini CLI, Mistral Vibe, and RTK. Paseo is added only when
requested (`agent-host-setup --paseo`).

Seven AI CLIs are owned by `install-ai` (`install-ai --list-owned`: `claude`,
`copilot`, `codex`, `grok`, `pi`, `omp`, `agy`) using each vendor's official
installer/channel (one channel per CLI), so they are never declared in
`mise-agents.toml`. When `agent-host-setup` runs, it invokes `install-ai` and
removes any old mise copy/pin of those seven CLIs once the native binary answers
`--version`. Cursor Agent and Devin are retired/not mise-managed.

Paseo is optional and follows the latest stable npm release. Add or migrate it
with:

```sh
agent-host-setup --paseo
paseo-version
agents-update --dry-run
update-paseo
```

The declaration is `"npm:@getpaseo/cli" = { version = "latest", npm_args = "--ignore-scripts=false" }`.
The updater excludes Paseo from the pinned rollback group, upgrades it with
`mise upgrade --bump --no-prune npm:@getpaseo/cli`, smoke-tests it, and restarts
`paseo.service` when its version changes if the restart hook was configured.
Paseo's failure is reported independently and does not roll back the other
agent tools. `update-paseo` updates the whole agent CLI set, as well as Paseo;
it is not a Paseo-only update command.

For other agent tools, `agents-update --dry-run` previews the pinned upgrade
group. `AGENTS_UPDATE_HOLD` can hold tool names from automatic upgrades; the
default holds `aqua:rtk-ai/rtk` on CPUs without AVX2. A weekly prune removes
old versions only after the rollback window.

## Editing and removing tools

- Shared fleet tool: edit `dot_config/mise/config.toml.tmpl` with its
  profile/OS conditions, then `chezmoi apply` on a representative host.
- Agent host tool: edit `dot_local/share/agent-host/mise-agents.toml`; rerun
  `agent-host-setup` to merge newly declared entries. Existing entries are
  intentionally preserved. For Paseo, `agent-host-setup --paseo` explicitly
  migrates its request to `latest`.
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
explicit `--paseo` option updates Paseo's version request.

## Version request versus installed version

The version in a config is a request, not always an exact installed version.
`mise upgrade` updates what the request selects while preserving the request;
`mise upgrade --bump` advances eligible requests. `--pin` writes the resolved
version back as an exact request. It is intentionally used for the agent CLI
rollback set and intentionally not used for Paseo. See the [mise upgrade
reference](https://mise.jdx.dev/cli/upgrade.html) and [version request
reference](https://mise.jdx.dev/dev-tools/versions.html).
