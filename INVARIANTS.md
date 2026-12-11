# INVARIANTS — fleet

Cross-cutting contracts from PRD `spec.md` (§12, §13). Each `Verify` exits 0 if
the invariant holds; it is neutral (0) while the referenced file does not exist.
Paths relative to the dotfiles repo root.

## Agent verbs
- **Owner:** `dot_local/share/fleet/agent/fleet-agent.sh` (and `fleet-agent.ps1`)
- **Preconditions:** caller arrives via forced-command key `fleet-master-<master>`; `SSH_ORIGINAL_COMMAND` = a single verb.
- **Postconditions:** unknown verb or extra argument ⇒ exit 1, nothing executed, refusal logged.
- **Invariants:** exact whitelist `check update reboot-status reboot report` in both Unix and Windows agents, plus `packages` in the Unix agent only (`schema.UNIX_ONLY_VERBS`, never sent to a Windows host); `ping` is never an agent verb.
- **Verify:** `for f in dot_local/share/fleet/agent/fleet-agent.sh dot_local/share/fleet/agent/fleet-agent.ps1; do test ! -f $f && continue; for v in check update reboot-status reboot report; do grep -q "$v" $f || exit 1; done; ! grep -qiE "^[[:space:]]*'?ping'?\)" $f || exit 1; done`
- **Fix:** realign the whitelist with §12 in both agents.

## Status vocabulary
- **Owner:** JSON contract v1 (§12), validated by `dot_local/share/fleet/lib/schema.py`
- **Preconditions:** every agent or API module output goes through `schema.py` before rendering.
- **Postconditions:** invalid output ⇒ `failed`.
- **Invariants:** agent: `started running updated up-to-date degraded failed busy skipped unsupported` (`packages` verb: `reported failed unsupported` only, `schema.PACKAGES_STATUSES`); master only: `offline unreachable timeout held`.
- **Verify:** `f=dot_local/share/fleet/lib/schema.py; test ! -f $f || for s in started running updated up-to-date degraded failed busy skipped unsupported offline unreachable timeout held; do grep -q "\"$s\"" $f || exit 1; done`
- **Fix:** fix `schema.py` and producers to match the §12 list.

## kind / site values
- **Owner:** the private Fleet inventory (validated by `lib/inventory.py`)
- **Preconditions:** every host declares `site`, `kind`, `critical`.
- **Postconditions:** out-of-list value ⇒ `fleet.yml` rejected, no run.
- **Invariants:** `kind ∈ {chezmoi-linux, chezmoi-macos, omv, pikvm, homeassistant, opnsense, proxmox, windows, guardian}` ; `site ∈ {dijon, nice, garage, cloud, mobile}` ; `critical: true` ⇔ `kind ∈ {opnsense, proxmox}`.
- **Verify:** `f=dot_local/share/fleet/fleet.example.yml; test ! -f $f || ! grep -E '^[[:space:]]+kind:' $f | grep -vqE 'kind:[[:space:]]*(chezmoi-linux|chezmoi-macos|omv|pikvm|homeassistant|opnsense|proxmox|windows|guardian)[[:space:]]*$'`
- **Verify (site):** `f=dot_local/share/fleet/fleet.example.yml; test ! -f $f || ! grep -E '^[[:space:]]+site:' $f | grep -vqE 'site:[[:space:]]*(dijon|nice|garage|cloud|mobile)[[:space:]]*$'`
- **Verify (critical):** `f=scripts/test_fleet_inventory.py; test ! -f $f || uvx pytest -q $f`
- **Fix:** fix the host in `fleet.yml` or add the value to §12 via a dated decision.

## No secrets in output
- **Owner:** `fleet` (wrapper + `lib/`)
- **Preconditions:** tokens read from 1Password at runtime, never stored in plaintext on disk.
- **Postconditions:** reports, logs, notifications, `log_tail` masked.
- **Invariants:** no private-key or token pattern in `runs/`, history, or notification queues.
- **Verify:** `d=$HOME/.local/state/fleet; test ! -d $d || ! grep -rqE 'BEGIN [A-Z ]*PRIVATE KEY|tk_[A-Za-z0-9]{20,}|eyJ[A-Za-z0-9_-]{20,}\.|[0-9]{6,}:[A-Za-z0-9_-]{30,}' $d`
- **Fix:** add the pattern to masking, purge affected files, rotate the exposed secret.

## Empty selector ≠ whole fleet
- **Owner:** `dot_local/share/fleet/lib/selector.py`
- **Preconditions:** `-l` passed by the user.
- **Postconditions:** no target ⇒ exit 2, no connection opened.
- **Invariants:** a selector never implicitly widens to the whole fleet; guards (`--critical`, healthy site) apply even when targeting a single host.
- **Verify:** `f=scripts/test_fleet_selector.py; test ! -f $f || uvx pytest -q $f`
- **Fix:** fix resolution in `selector.py`; never fall back to "all hosts".

## Installed agent not writable
- **Owner:** `.chezmoiscripts/03-configure/run_after_install-fleet-agent.sh.tmpl`
- **Preconditions:** sudo available (`can-sudo` gate).
- **Postconditions:** `/usr/local/libexec/fleet-agent` root:root 0755; only path referenced by `command=`.
- **Invariants:** no fleet `authorized_keys` line without `restrict,command="/usr/local/libexec/fleet-agent"`.
- **Verify:** `f=.chezmoiscripts/03-configure/run_after_install-fleet-agent.sh.tmpl; test ! -f $f || grep -q 'restrict,command="/usr/local/libexec/fleet-agent"' $f`
- **Fix:** restore the `restrict,command=` option and install path.
