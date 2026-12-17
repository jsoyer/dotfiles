# Migrating Machines to Package Layers

Runbook for migrating from `legacy` to `base` + usage + machine, host by host: a
canary (wave 0), then waves, with verification after each merge and rollback
support. The layer model is described in `docs/PACKAGE_LAYERS.md`.

Golden rule: **migration is always run manually on the host itself**. No
chezmoi script, no fleet agent, and no tool in this repository runs
`package-plan ... migrate`. Command blocks that write (`--write`) start with
the comment `# manual on host` on the first line.

Conventions: `<host>` is the machine's short name, `<usage>` is one of `base`,
`personal`, `professional`, `server`, `<outside-repo>` is a directory outside the
repository (for example under `~/.local/state/package-rollout/`). The
`hosts.tsv` and `manifests.tsv` tables come from the private notes checkout,
never from the public repository: pass them via
`--table-dir <outside-repo>/rollout`. Run `python3 scripts/package_rollout.py ...`
commands from the chezmoi source (`cd "$(chezmoi source-path)"`). Captures
(`before.json`, `after.json`) contain package lists: never commit them.

## 1. Prerequisites

- [ ] **G3 passed**: `hosts.tsv` and `manifests.tsv` in the PRD's `rollout/`
      directory reviewed and validated by Jérôme, then
      `python3 scripts/package_rollout.py check --table-dir <outside-repo>/rollout --require-validated`
      (`check --require-validated`) exits 0.
- [ ] Host usage comes from `hosts.tsv` (`proposed_usage` column, `validated=yes`
      row). Check expected files:
      `python3 scripts/package_rollout.py expect --host <host> --table-dir <outside-repo>/rollout`.
- [ ] Host is up to date on `main`: `chezmoi git -- switch main` then
      `chezmoi update`, clean tree (`chezmoi git -- status`).
- [ ] A fleet host only moves to `base` with the `base-ok` note in `hosts.tsv`:
      `base` disables many scripts (fleet agent, 1Password, cleanups;
      `.chezmoiignore.tmpl`, `.chezmoiexternal.toml.tmpl`).
- [ ] Fleet reports up to date: `fleet packages` (baseline state, see section 5).

## 2. Git Flow for a Wave

- One branch per wave, `pkg/rollout-wave-<N>` (the canary is wave 0), created in
  each wave host's chezmoi source.
- `chezmoi git -- pull --rebase` before every commit; never force-push; never
  move an already-pushed tag.
- One pull request per wave; only Jérôme merges to `main`; never push directly
  to `main`.
- After merge, every host switches back to `main`:
  `chezmoi git -- switch main && chezmoi update`.
- Commit messages and PRs must contain no tailnet domain names.

## 3. Canary (Wave 0)

A single host chosen by Jérôme, preferably an accessible Linux server. Zero
installed-package loss tolerated.

On the host, prepare (no writes to the repository):

```bash
chezmoi git -- fetch origin
# branch already exists on origin (2nd host of the wave or later):
chezmoi git -- switch pkg/rollout-wave-0
chezmoi git -- pull --rebase origin pkg/rollout-wave-0
# otherwise (first host of the wave):
chezmoi git -- switch -c pkg/rollout-wave-0
package-plan report --json --installed > <outside-repo>/before.json
package-plan migrate --to <usage>
```

Review the full preview of `migrate --to <usage>` (without `--write`): rewritten
manifests, preserved declared intent, subtracted new base and new usage.

Actual migration, manual step on the host after reviewing the preview:

```bash
# manual on host
package-plan migrate --to <usage> --write --register
```

`--write` backs up to `<chezmoi config>/package-layer-backups/<stamp>/` (with
`migration.json`), updates local `package_profile`, and rewrites host
manifests; `--register` registers the host in `dot_private/package-machines.json`
in the same run. `migrate` does not commit.

Apply and verify:

```bash
chezmoi apply
exec $SHELL
package-plan preview
package-plan report --json --installed > <outside-repo>/after.json
python3 scripts/package_rollout.py diff-installed <outside-repo>/before.json <outside-repo>/after.json
```

`diff-installed` exits 0 if there are only additions; on exit 1 it lists each
lost identity (`manager: identity`). On the canary, any loss halts the wave:
roll back (section 7), analyze, then retry.

Commit and PR (only the files listed by `migrate`):

```bash
chezmoi git -- add <files listed by migrate>
chezmoi git -- pull --rebase
chezmoi git -- commit -m "chore(packages): migrate <host> to <usage>"
chezmoi git -- push -u origin pkg/rollout-wave-0
```

Open the PR (one per wave); Jérôme merges it.

### After Merge: G4

- [ ] On the host: `chezmoi git -- switch main && chezmoi update`.
- [ ] New report: `fleet packages` (or `package-plan report --json` pasted and
      ingested via `package_rollout.py ingest`).
- [ ] `python3 scripts/package_rollout.py verify --reports <reports> --table-dir <outside-repo>/rollout`
      prints `OK <host>` for the canary.
- [ ] **G4**: canary migrated with zero installed-package loss (`verify` output
      and `diff-installed` result recorded with their date in `progress.json`).

## 4. Subsequent Waves

Same flow as the canary (branch `pkg/rollout-wave-<N>`, `chezmoi git -- pull --rebase`
before every commit, one PR per wave, reviewed preview, `diff-installed` per host).

On each host in the wave, fetch first, then create or check out the branch:

```bash
chezmoi git -- fetch origin
# branch exists on origin:
chezmoi git -- switch pkg/rollout-wave-<N>
chezmoi git -- pull --rebase origin pkg/rollout-wave-<N>
# otherwise (first host of the wave):
chezmoi git -- switch -c pkg/rollout-wave-<N>
```

Suggested order:

1. **Wave 1**: Linux servers, Raspberry Pi, OMV.
2. **Wave 2**: Macs; M4, M6, and MacBook Pro 14 manually, host by host.
   The MacBook Pro 14 (short hostname `MacBookPro`) is registered as
   `mac-personal` / `personal`; its overlay is `Brewfile_MacBookPro`. It stays on
   `legacy` until you run `package-plan migrate --to personal` on it (after
   merge and `chezmoi update`). The user is an admin there, so no
   `Brewfile_cu_skip_*` file.
3. **Wave 3**: Windows machines.
4. **Wave 4**: `jsoyer-macOS`, **manually**, outside fleet and outside alerts:
   no `fleet packages`, no alert sent; report pasted (`package-plan report --json`)
   then `ingest`, as for any agent-less host.

An agent-less host (Mac, Windows) provides its report via paste or Taildrop;
end-of-wave `verify` requires the report from every host in the wave.

## 5. Fleet Comparison

- Before the wave: `fleet packages` and record `installed_count` per manager
  and per host.
- After the wave (and after switching back to `main`): same command, compare.
- Any drop in a manager's `installed_count`: `diff-installed` on the host, then
  record each lost identity in `~/.local/state/package-rollout/losses.tsv`
  (outside the repo), one row per loss, columns
  `hostname manager identity cause validated`, and validated by Jérôme before G5.
- Zero loss tolerated on the canary.

## 6. G5: End of Rollout

- [ ] All hosts to migrate in `hosts.tsv` (`source` = `fleet` or `manual`,
      `proposed_usage` other than `exclude`) are registered, not `legacy`, and
      back on `main`.
- [ ] `python3 scripts/package_rollout.py verify --reports <reports> --table-dir <outside-repo>/rollout`
      outputs only `OK` lines (exit 0). `verify` also reports
      `unregistered-report` for any report from an unregistered host whose usage
      is not `exclude`.
- [ ] All losses recorded in `losses.tsv` are validated.
- [ ] **G5** recorded with dated evidence in `progress.json`.

`verify` codes: `not-validated`, `missing-report`, `legacy`, `profile-mismatch`,
`unregistered-report`, `wrong-branch`, `files-differ`, `expect-failed` (expected
files cannot be computed; details are on stderr).

## 7. Rolling Back a Host

1. In `<chezmoi config>/package-layer-backups/<stamp>/`, read `migration.json`.
2. Restore every backed-up file to its original location; delete files that were
   absent before the migration.
3. Remove the host's entry from `dot_private/package-machines.json` in the wave
   PR.
4. `chezmoi apply`, then open a new shell (`exec $SHELL`).
5. Verify: `package-plan preview` and a new `report` (`legacy` profile restored).

If the wave PR is already merged: never revert directly on `main` or force-push.
Create a new branch `pkg/rollback-<host>` from `main`
(`chezmoi git -- switch -c pkg/rollback-<host>`), restore the files and remove
the host entry from `dot_private/package-machines.json`, then open a new PR for
Jérôme to merge.

## 8. Forbidden Actions

- Running a migration from a chezmoi script or from the fleet agent.
- Migrating a fleet host to `base` without a validated `base-ok` note.
- Pushing directly to `main`, force-pushing, or moving an already-pushed tag.
- Writing a tailnet domain name, private-network IP address, chat ID, or SSH
  username in a commit, PR, table, or this runbook.
- Committing an `--installed` capture (they stay outside the repository).

## 9. Forced Migration Without a Report (explicit exception)

The rule "no migration without a valid report" (G2) has one documented exception,
decision D31 of the private notes: two offline Macs (the Intel Mac mini and the M4
Mac mini) are migrated from repository data only, and compared with their real
state when they come back online. Nothing else is waived.

How it works:

- A machine is identified by `hostname -s` (case-insensitive) matched against the
  keys of `dot_private/package-machines.json`; its overlay is
  `dot_private/Brewfile_<hostname -s>` (exact case). The real short hostnames are
  not known offline, so both candidate names of each Mac are registered with the
  same entry (`mac-personal`, `personal`, `host`) and both twin overlay files carry
  the same content. The candidate that never matches is inert: it affects no other
  host, and a Mac whose real name is neither stays `legacy` (today's behaviour).
- The usage `personal` is a guess (UNVERIFIED), like the machine profile.
- The overlays hold only the host extras taken from the existing twin files; the
  shared base, `package_tools` and `usage_personal` layers come from the catalog,
  and the legacy `Brewfile_personal` list is not copied. Legacy entries that are
  installed but absent from the layers are found at the comparison step.
- `hosts.tsv` rows of these hosts keep `source=missing-report`, a real
  `proposed_usage` and the note token `forced-no-report` (plus `D31`). `check`
  refuses the token on any other kind of row; `verify` prints
  `WAIVED <host> forced-no-report` instead of skipping silently. When the row gets
  a real report (`source=manual`) the waiver no longer applies and every normal
  gate (`not-validated`, `legacy`, `files-differ`...) runs again.
- Applying runs `brew bundle install` only (no `cleanup`, no `--force`), so the
  migration itself removes nothing. Pre-existing, unrelated removal paths remain:
  on Intel the purge of formulae that mise provides, the removal of a Homebrew
  `mise` in favour of the standalone one, and the deprecated-formula list of
  `chezmoi-autoupdate`.

Comparison on return (run on each Mac, by the owner, one Mac at a time):

```bash
hostname -s                                  # the real short name
chezmoi update                               # first apply of the forced layers
package-plan report --json --installed > ~/after.json
python3 scripts/package_rollout.py ingest --paste ~/after.json --out <outside-repo>/reports
package-plan preview                         # the target: files and entries now selected
```

1. Compare installed and target: identities in `after.json` (`installed`) that the
   selected manifests (`package-plan preview`) do not list are the missing ones
   (no earlier capture exists, so `diff-installed` has nothing to compare);
   `package-plan report --json` shows `package_profile`, `registered` and the files read.
2. Add each missing entry to `dot_private/Brewfile_<hostname -s>` (the overlay of the
   real name), in the wave branch; do not re-add entries already in a shared layer.
3. Delete the losing twin overlay and its registry entry (the name `hostname -s`
   does not confirm); keep the other.
4. Flip the `hosts.tsv` row to `source=manual`, drop `forced-no-report`, validate it,
   then `verify` must print `OK <host>`.

### Wave note: Mac mini M6 (registered under its real hostname)

The Mac mini M6 is registered as `Jerome-Soyers-MacMini-M6` (`mac-personal`,
`personal`, `host`), the value `package-plan report` printed on the machine. Its
overlay `dot_private/Brewfile_Jerome-Soyers-MacMini-M6` holds the former overlay
entries plus every legacy-only entry that `migrate()` would preserve, so the
registration and the preservation land in the same change. The earlier key
`JeromeSacMiniM6` and its overlay never matched the tool and are gone.

Hostname trap: `package-plan` uses `uname -n` before the first dot, which can differ
from macOS `hostname -s` (here `JeromeSacMiniM6`). Never register from `hostname -s`;
register the `hostname` field of `package-plan report`.

Brewfile_personal keeps the old cask tokens `balenaetcher` and `cursor` (byte-pinned);
the overlay declares the renamed `etcher` and `grok-build-app`, so those two legacy
lines are intentionally not restored under their old tokens.

### Delivery watch (migrated but not delivered)

While a `hosts.tsv` row still carries `forced-no-report`, the host is migrated but
not delivered. `scripts/package_delivery_watch.py` (read-only; run it by hand or from
a timer on the master) detects the first report of such a host and sends one message
through `agent-alert` (category `fleet`; the token and chat id stay in its config):

```bash
python3 scripts/package_delivery_watch.py --table-dir <outside-repo>/rollout \
  --reports ~/.local/state/fleet/packages/* --captures <outside-repo>/captures
```

- Stored reports never carry `installed`, so a plain report only yields a message with
  the installed counts and the commands to take a capture. Put the output of
  `package-plan report --json --installed` (taken on the host) in
  `<outside-repo>/captures/<hostname -s>.json`; the next run then lists, per manager,
  the installed identities the target layers do not select (names only, capped at 40).
- Nothing is edited: adding the wanted entries to the overlay stays step 2 above.
- Idempotent: `$XDG_STATE_HOME/package-rollout/package-delivery-watch.json` (default
  `~/.local/state`, mode 0600) records `(report digest, stage)` per host, stage being
  `report` or `compared`; a failed send is not recorded and is retried on the next run.
- The watch ends for a host once step 4 removes the token. `--dry-run` only prints.
- Tests: `python3 scripts/test_package_delivery_watch.py` (alert command stubbed).
