# Sprint 2: chezmoi-autoupdate, config générée, media, docs env

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 2 of 4
- **Depends on:** Sprint 1
- **Batch:** 2 (parallel with Sprint 3 — aucun fichier modifiable en commun)
- **Model:** sonnet
- **Estimated effort:** M

## Objective

Faire enfin arriver les erreurs de `chezmoi-autoupdate` planifié (sujet `chezmoi`,
1 message par signature d'erreur et par 24 h), supprimer la Phase E, fournir la
config utilisateur `~/.config/agent-alert.conf` générée depuis 1Password, router
`media_automation` vers le sujet `media`, et mettre à jour la documentation
d'environnement.

## File Boundaries

### Creates (new files)

- `scripts/test_chezmoi_autoupdate_alert.py` — tests de la Phase D (faux `agent-alert`, limiteur 24 h, absence de Phase E)

### Modifies (can touch)

- `dot_local/bin/executable_chezmoi-autoupdate` — Phase D via `agent-alert`, limiteur, Phase E supprimée, curl ntfy supprimés, en-tête
- `dot_local/bin/executable_dotfiles-generated-config` — nouvelle sorte `alert` (**secrets : seulement si Q1 validée**)
- `.chezmoiscripts/03-configure/run_onchange_generate-secrets.sh.tmpl` — appeler aussi `dotfiles-generated-config alert`
- `scripts/test_generated_config.py` — tests de la sorte `alert`
- `docs/GENERATED_CONFIG.md` — documenter la sorte `alert`
- `dot_config/systemd/user/chezmoi-autoupdate.service` — commentaire `EnvironmentFile` (plus lié aux notifications)
- `bin/executable_media_automation.py` — `thread_id` Telegram, journalisation sans exception brute
- `bin/test_media_automation.py` — tests sujet + non-fuite
- `dot_zsh/00-env.zsh.tmpl` — retirer la doc `CHEZMOI_NTFY_*` (`:257-260`), pointer vers `agent-alert`
- `dot_local/bin/executable_cminventory` — retirer l'indice ntfy (`:72-77`)
- `docs/RUNBOOK.md` — section notifications (`:479-516`, `:579`) : Telegram via `agent-alert`, plus de heartbeat
- `dot_config/systemd/README.md` — notifications de `chezmoi-autoupdate` (`:176-184`, `:267-272`)
- `dot_local/bin/README.md` — section chezmoi-autoupdate (`:353-357`), section Alerting (`:784-800`), rotation du jeton
- `README.md` — lignes `:495-496` (notifications, heartbeat)

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_agent-alert` — contrat CLI (livré au sprint 1)
- `Library/private_LaunchAgents/com.jsoyer.chezmoi-autoupdate.plist.tmpl` — passe `HOME` et `PATH` (avec `~/.local/bin`) : suffisant pour que `agent-alert` lise `~/.config/agent-alert.conf`
- `.chezmoiscripts/03-configure/run_once_enable-chezmoi-autoupdate.ps1.tmpl` — Windows : hors périmètre (pas d'`agent-alert` sur Windows)
- `scripts/test_chezmoi_autoupdate_dirs.py` — modèle d'extraction de fonction bash pour tester
- `.chezmoiignore.tmpl` — confirmer que `agent-alert` est déployé sur macOS (sprint 1)

### Shared Contracts (consume from prior sprints or PRD)

- CLI `agent-alert [--category C] [--title T] [--priority low|default|high] [--strict] "message"` ; n'échoue jamais sans `--strict` ; catégorie `chezmoi`.
- Clés : `ALERT_BACKEND`, `ALERT_TELEGRAM_BOT_TOKEN`, `ALERT_TELEGRAM_CHAT_ID`, `ALERT_TELEGRAM_THREAD_FLEET|AGENTS|CHEZMOI|MEDIA`, `ALERT_NTFY_URL`, `ALERT_NTFY_TOKEN`.
- Élément 1Password `op://Private/Telegram` : champs `bot-token`, `chat-id`, `thread-fleet`, `thread-agents`, `thread-chezmoi`, `thread-media`.
- Motif de jeton `^[0-9]{6,}:[A-Za-z0-9_-]{30,}$` ; `chat_id` `^-100[0-9]{5,}$` ; sujet `^[0-9]{1,10}$`.

### Consumed Invariants (from INVARIANTS.md)

- Plus de battement de cœur — aucune « Phase E » dans `chezmoi-autoupdate`
- Portabilité bash 3.2 — `chezmoi-autoupdate` tourne aussi sur macOS
- Catégories — `chezmoi` et `media` utilisées telles quelles

## Tasks

**chezmoi-autoupdate** (Phase D `:381-423`, Phase E `:425-442`)

- [x] Test d'abord : `scripts/test_chezmoi_autoupdate_alert.py` extrait la fonction de notification (même technique que `test_chezmoi_autoupdate_dirs.py`) et l'exécute avec un faux `agent-alert` dans `PATH` qui enregistre argv.
- [x] Remplacer D2 (curl ntfy) par une fonction `notify_error` : si `command -v agent-alert`, appeler `agent-alert --category chezmoi --priority high --title "chezmoi-autoupdate error" -- "<résumé>"` ; sortie ajoutée à `LOG_FILE` ; jamais d'échec du script.
- [x] Limiteur (D10) : signature = `sha256` du résumé **sans horodatages** (`shasum -a 256` sur macOS, `sha256sum` sinon) ; fichier `~/.cache/chezmoi-autoupdate/last-alert` (`<hash> <epoch>`, 0600) ; envoyer si hash différent ou si > 86400 s ; sur un run `ok` qui suit une erreur, supprimer le fichier (la prochaine erreur repart tout de suite).
- [x] Garder D1 (notification bureau) tel quel ; supprimer les commentaires D3/D4 obsolètes et l'en-tête `CHEZMOI_NTFY_*` (`:10-11`, `:17-19`), documenter `agent-alert` à la place.
- [x] Supprimer la Phase E entière (`:425-442`) et sa ligne d'en-tête.
- [x] bash 3.2 : pas de bash4-isme ajouté ; `bash -n` ; `shellcheck`.
- [x] `chezmoi-autoupdate.service` : réécrire le commentaire `EnvironmentFile` (le fichier reste facultatif, il ne sert plus aux notifications ; `agent-alert` lit `~/.config/agent-alert.conf`).

**Config générée** (D7) — **Q1 validée par Jérôme le 2026-11-24 (option A) : bloc à implémenter**

- [x] Vérifier dans la PR / `../spec.md` §14 que Q1 est cochée ; sinon sauter ce bloc, le marquer BLOCKED (Q1) et documenter `agent-alert --configure` comme seule voie.
- [x] `dotfiles-generated-config alert` : un seul `op item get Telegram --vault Private --format=json` (même parseur que `secret_values`, champs `bot-token`, `chat-id`, `thread-*`) ; valider jeton, chat, sujets (motifs ci-dessus) ; écrire `~/.config/agent-alert.conf` 0600 par `publish()` (atomique, ancien fichier conservé si échec), en-tête `# Generated from 1Password; refresh with: dotfiles-generated-config alert`.
- [x] Transition : si le fichier actuel contient `ALERT_NTFY_URL` / `ALERT_NTFY_TOKEN` (ou s'ils sont présents dans `Shell Secrets` comme `CHEZMOI_NTFY_URL`+`CHEZMOI_NTFY_TOPIC`+`CHEZMOI_NTFY_TOKEN`), les reprendre et mettre `ALERT_BACKEND="ntfy,telegram"` ; sinon `ALERT_BACKEND="telegram"`. Un fichier existant **sans** l'en-tête « Generated » est sauvegardé en `.bak` avant remplacement.
- [x] Ne jamais imprimer de valeur ; message final : `agent-alert config generated (telegram[, ntfy])`.
- [x] `run_onchange_generate-secrets.sh.tmpl` : après `secrets`, appeler `alert` (même garde `op` connecté ; échec ⇒ message, pas d'arrêt).
- [x] Tests dans `scripts/test_generated_config.py` : faux `op` ; fichier 0600 ; valeurs invalides ⇒ ancien fichier intact ; ntfy repris ; aucune valeur dans stdout/stderr.
- [x] `docs/GENERATED_CONFIG.md` : sorte `alert`, champs 1Password, hôtes sans `op` ⇒ `agent-alert --configure`, root ⇒ `sudo agent-alert --configure --system`.

**media_automation** (`TelegramConfig` `:182-189`, `send_telegram_message` `:542-562`)

- [x] Tests d'abord dans `bin/test_media_automation.py` (`urlopen` simulé).
- [x] `TelegramConfig.thread_id: str | None` lu depuis `[telegram] thread_id` puis env `TELEGRAM_THREAD_ID` ; envoyé en `message_thread_id` s'il vérifie `^[0-9]{1,10}$` (sinon ignoré avec avertissement).
- [x] Repli « sujet introuvable » (400 dont le corps contient `thread`) : renvoyer le morceau une fois sans `message_thread_id`, préfixé `[sujet media introuvable] `.
- [x] Journalisation : `LOGGER.warning("Telegram notification failed: %s", type(exc).__name__)` (+ code HTTP si `HTTPError`) ; test qui vérifie que le jeton n'apparaît pas dans le journal quand `urlopen` lève une exception contenant l'URL.
- [x] Ne pas toucher à `NtfyConfig` (double envoi jusqu'au sprint 4).

**Documentation**

- [x] `dot_zsh/00-env.zsh.tmpl:257-262` : retirer `CHEZMOI_NTFY_*`, indiquer que les alertes passent par `agent-alert` (config `~/.config/agent-alert.conf`) ; garder `TELEGRAM_BOT_TOKEN/CHAT_ID` (autres outils).
- [x] `executable_cminventory:72-77` : supprimer le bloc « Ntfy hint ».
- [x] `docs/RUNBOOK.md`, `dot_config/systemd/README.md`, `dot_local/bin/README.md`, `README.md` : remplacer la doc ntfy/heartbeat de `chezmoi-autoupdate` par `agent-alert --category chezmoi` + limiteur ; dans `dot_local/bin/README.md` (Alerting) : multi-backend, catégories, contextes utilisateur/root, procédure de rotation du jeton (§10 du PRD). Laisser les mentions fleet de `README.md:539-540` au sprint 4.

## Acceptance Criteria

- [x] Run en erreur ⇒ faux `agent-alert` appelé une fois avec `--category chezmoi --priority high` ; deuxième run, même erreur < 24 h ⇒ aucun appel ; erreur différente ⇒ appel ; run ok ⇒ `last-alert` supprimé.
- [x] `grep -c 'Phase E' dot_local/bin/executable_chezmoi-autoupdate` = 0 et aucun `curl` vers ntfy dans ce fichier.
- [x] Sans `agent-alert` dans `PATH`, le script finit avec le même code qu'avant (pas d'erreur ajoutée).
- [x] (Si Q1) `dotfiles-generated-config alert` écrit un fichier 0600 valide ; une lecture `op` en échec laisse l'ancien fichier intact ; aucune valeur imprimée.
- [x] `media_automation` envoie `message_thread_id` quand configuré ; aucun jeton dans le journal.
- [x] Plus aucune mention `CHEZMOI_NTFY` dans `dot_zsh/00-env.zsh.tmpl`, `executable_cminventory`, `docs/RUNBOOK.md`, `dot_config/systemd/README.md`.

## Verification

- [x] `python3 scripts/test_chezmoi_autoupdate_alert.py`
- [x] `python3 scripts/test_chezmoi_autoupdate_dirs.py`
- [x] `python3 scripts/test_generated_config.py`
- [x] `python3 test_media_automation.py` run from a scratch dir holding every `bin/executable_*` copied under its deployed name (prefix dropped), plus the test file
- [x] `bash -n dot_local/bin/executable_chezmoi-autoupdate` + `shellcheck` (0 nouveau constat)
- [x] Commandes `Verify` de `../INVARIANTS.md` : « Plus de battement de cœur », « Portabilité bash 3.2 »
- [ ] Manuel (Jérôme, après fusion — BLOCKED pour l'agent) : provoquer une erreur sur `REDACTED-HOST` (hôte sans écran, sans `op` ⇒ `agent-alert --configure` d'abord) et vérifier la réception dans le sujet `chezmoi` ; ajouter `thread_id` au TOML média (Q3) et vérifier M1.

> **Note:** Dev server smoke test and content verification are handled by the orchestrator
> after merge — do not run in the sprint-executor. Sprint-executors do static verification only.

## Context

- Cause racine du trou d'alerte : `CHEZMOI_NTFY_TOPIC` n'existe que dans
  `~/.zsh/secrets.zsh` ; ni l'unité systemd (`EnvironmentFile` que rien ne crée), ni
  la LaunchAgent (PATH/HOME/SSH_AUTH_SOCK), ni la tâche Windows ne la fournissent.
  `agent-alert` lit un fichier de config par `HOME` : ça marche sous systemd user et
  launchd.
- Contextes de config (PRD §11) : utilisateur = `~/.config/agent-alert.conf` (généré
  ou `--configure`) ; root = `/etc/agent-alert.conf` (`sudo agent-alert --configure --system`,
  jamais généré par chezmoi). `chezmoi-autoupdate` tourne en utilisateur.
- « Rater une alerte est pire qu'un doublon » mais « spam qui noie les alertes » est
  aussi un échec : d'où le limiteur par signature, pas par temps seul.
- Le générateur `dotfiles-generated-config` gère des secrets : même discipline que
  `generate_secrets` (`:175-212`) — une lecture `op`, validation, publication
  atomique, rien d'imprimé. Python 3.9 (`from __future__ import annotations` déjà là).
- `media_automation` exige Python ≥ 3.11 (`tomllib`) ; son TOML vit sur l'hôte média.
- Politique : signaler et continuer, **sauf** secrets (bloc « Config générée ») ⇒
  arrêter et demander si Q1 n'est pas validée ou si une question nouvelle sur les
  secrets apparaît.

## Agent Notes (filled during execution)

- Assigned to: sprint-executor (Opus 5.5 worktree agent)
- Started / Completed: 2026-11-30
- Decisions made:
  - Phase D helpers `alert_signature`, `clear_alert_state`, `notify_error` are top-level functions in `chezmoi-autoupdate` (testable by extraction). Signature strips ISO timestamps and HH:MM:SS before sha256; state file `last-alert` is written under umask 077 + chmod 600; a failed agent-alert does not write state (retry next run).
  - `generate_alert` reuses `locked`/`publish`/`op_output`; the Shell Secrets transition reads the local `~/.zsh/secrets.zsh` (parsed with shlex, never sourced) instead of a second `op` call, keeping "one op read".
  - Unsafe/invalid ntfy values found during transition are dropped (not fatal); invalid Telegram values are fatal and keep the old file.
  - `run_onchange_generate-secrets.sh.tmpl` keeps the secrets exit status; `alert` failure only prints a message.
  - `media_automation`: topic fallback only on HTTP 400 whose body contains "thread"; failure logs only `type(exc).__name__` (+ HTTP code).
  - Removed the ntfy host user/topic setup block from RUNBOOK (fleet ntfy removal belongs to sprint 4 anyway).
- Assumptions:
  - Q1 validated (Jerome, 2026-11-24, option A), so the secrets block was implemented. (high)
  - Sprint 1 multi-backend contract (`ALERT_BACKEND="ntfy,telegram"`, categories) is merged before this branch lands; this worktree base still has the pre-sprint-1 `agent-alert`, so only the CLI contract (`--category --priority --title --`) was relied on, via fake agent-alert. (medium)
- Issues found:
  - `bin/test_media_automation.py` cannot run in-place: `import media_automation` resolves to the `bin/media_automation/` directory (deployed names drop `executable_`). Verified by copying the sources under their deployed names into a scratch dir: 229 tests, 228 pass; the single error was `AbsoluteNumbering.setUpClass`, caused by an incomplete scratch copy (sibling `media_absolute_shows` module missing), not by the code. With all `bin/executable_*` copied, 237 tests pass (229 on the pre-sprint version). `python3 -m pytest` unavailable; unittest used.
  - shellcheck not installed; used `uvx --from shellcheck-py shellcheck`: 2 findings before and after (0 new).
  - `dot_local/bin/README.md` Alerting section was rewritten to the sprint 1 contract (multi-backend, categories, rotation procedure); rest of that README untouched.
  - Not touched (out of boundary / sprint 4): `docs/RUNBOOK.md:372` and `dot_local/bin/README.md:406` mention cminventory "heartbeats"; README.md:539-540 fleet ntfy; `dot_local/bin/README.md:1156` comment about "ONE backend".
- Files outside boundary needing changes: none.
- BLOCKED (live, user-run): real REDACTED-HOST error alert; `dotfiles-generated-config alert` with real op; media `thread_id` in the host TOML (Q3).
- Review fixes (round 1):
  - `chezmoi-autoupdate`: `agent-alert --strict` so a failed delivery exits 1 and writes no `last-alert` state (next run re-sends); suppression requires `now >= last_ts` (clock skew). Note: with `--strict`, backend `none` still exits 0 (message goes to stderr/log only).
  - `run_onchange_generate-secrets.sh.tmpl`: alert failure message now says chezmoi will not retry and to run `dotfiles-generated-config alert` or `agent-alert --configure`; documented in `docs/GENERATED_CONFIG.md`.
  - `dotfiles-generated-config`: `alert_values` tracks a `seen` set (duplicate label with an empty value is now ambiguous); `backup_hand_written` writes a 0600 temp file and `os.replace`s it onto `.bak` (never follows a symlink).
  - `media_automation` Sprint 2 diff reviewed for token leakage: no change needed (logs only class name and HTTP code; existing tests cover it).
  - Verification wording corrected to the commands actually run.
- Orchestrator (2026-11-30): the executor worktree was created from `main` (pre-sprint-1);
  its 5 commits were cherry-picked onto `sprint/02-chezmoi-autoupdate-media-config` (from
  1084edc6, no conflict) and merged into `feat/telegram-migration` at 7e4504b6, then review
  fixes 73f22e99..1988cfb0. Re-verified against the real sprint-1 `agent-alert`:
  test_chezmoi_autoupdate_alert 13 OK, test_chezmoi_autoupdate_dirs 4 OK,
  test_generated_config 28 OK, test_agent_alert 57 OK; shellcheck chezmoi-autoupdate 2
  (= base, 0 new); invariants Catégories, Battement de cœur, Portabilité bash 3.2 PASS.
  Live checks BLOCKED (user-run), see progress.json.
