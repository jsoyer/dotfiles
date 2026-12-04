# Sprint 3 : Configuration générée depuis `Infra`

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 3 of 5
- **Depends on:** Sprints 1, 2
- **Batch:** 3 (parallèle avec le sprint 4 : aucun fichier commun)
- **Model:** sonnet
- **Estimated effort:** M
- **Gate (porte du sprint 0) :** ce sprint **ne démarre pas** tant que les portes **G2**
  (liste définitive des étiquettes `Infra/Shell Secrets` vs `Private/Shell Secrets`,
  spec §12.6/§14) et **G3** (TOML `media_automation`) ne sont pas `passed` avec une
  preuve dans `progress.json` (`sprint_0.gates`). L'orchestrateur vérifie ce champ
  avant de lancer l'exécutant ; sinon il s'arrête et le signale à Jérôme.

## Objective

Brancher `dotfiles-generated-config` (sous-commandes `secrets` et `alert`) et le
script chezmoi `run_onchange_generate-secrets` sur `secret-read` et le coffre `Infra`,
pour que **tout** hôte configuré (postes, Pi, CT, serveurs) régénère `secrets.zsh` et
`agent-alert.conf` sans session humaine, tout en gardant la garantie existante : un
échec de lecture ne publie rien, les fichiers existants restent octet pour octet.
Les champs personnels restent dans `Private/Shell Secrets` et ne sont écrits que sur
les postes (`~/.zsh/secrets-personal.zsh`).

## File Boundaries

### Creates (new files)

- (aucun)

### Modifies (can touch)

- `dot_local/bin/executable_dotfiles-generated-config` — lectures via `secret-read --item`, scission Infra/Private
- `.chezmoiscripts/03-configure/run_onchange_generate-secrets.sh.tmpl` — condition de rendu, empreinte, flux d'erreur
- `scripts/test_generated_config.py` — faux `secret-read`, nouveaux cas
- `docs/GENERATED_CONFIG.md` — sources `op://Infra/Telegram`, `op://Infra/Shell Secrets`, `op://Private/Shell Secrets` (postes)
- `.chezmoiignore.tmpl` — `.zsh/secrets-personal.zsh` et `.bash/secrets-personal.bash` ignorés comme `secrets.zsh` (l.15-16)

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_secret-read` — CLI (sprint 1)
- `.chezmoitemplates/op-backend` — valeur effective du backend (sprint 2)
- `dot_config/secret-read/private_config.tmpl` — `OP_CLOUD_MODE` (sprint 2)
- `dot_zshrc.tmpl`, `dot_bashrc.tmpl` — chargent `~/.zsh/*.zsh` / `~/.bash/*` par glob (aucun câblage à ajouter ; ordre non garanti)
- `dot_local/bin/executable_agent-alert` — format attendu de `agent-alert.conf`

### Shared Contracts (consume from prior sprints or PRD)

**`secret-read` (sprint 1)** : `secret-read --item op://<coffre>/<élément>` ⇒ stdout
`{"fields":[{"label","value"}]}` (même forme que `op item get --format=json`, champs
utiles seulement) ; codes `0` servi, `2` refusé, `3` aucun backend, `4` introuvable.
Le générateur l'appelle par le chemin `SECRET_READ_BIN` (env) sinon
`~/.local/bin/secret-read` sinon `secret-read` du `PATH` ; le script chezmoi passe
`SECRET_READ_BIN={{ .chezmoi.sourceDir }}/dot_local/bin/executable_secret-read`.

**Lectures** :
| Sous-commande | Référence | Fichier |
|---|---|---|
| `secrets` | `op://Infra/Shell Secrets` | `~/.zsh/secrets.zsh`, `~/.bash/secrets.bash` (si `~/.bash` existe) |
| `secrets` (postes : `OP_CLOUD_MODE=desktop` dans `~/.config/secret-read/config`) | `op://Private/Shell Secrets` | `~/.zsh/secrets-personal.zsh`, `~/.bash/secrets-personal.bash` |
| `alert` | `op://Infra/Telegram` | `~/.config/agent-alert.conf` |

**Règles** (spec D8, D9) :
- Chaque publication est indépendante : l'échec de `Private` ne bloque pas `Infra` et
  inversement ; chaque échec conserve **son** fichier et rend le code de sortie ≠ 0.
- Une étiquette de `SECRET_FIELDS` présente dans les deux éléments ⇒ `ConfigError`
  (« label X in both Infra and Private Shell Secrets »), **rien** publié pour `secrets`.
- Élément `Infra/Shell Secrets` lu avec 0 étiquette utile ⇒ `ConfigError` (protège
  d'un fichier vidé par une erreur de rangement), fichier conservé.
- Messages d'erreur sans valeur ; le JSON lu n'est jamais affiché.
- `alert` : validation inchangée (`TOKEN_RE`, `CHAT_RE`, `THREAD_RE`), sauvegarde d'un
  fichier écrit à la main inchangée.

**Script `run_onchange_generate-secrets.sh.tmpl`** :
- Condition de rendu : non Windows, `package_profile` ≠ `base`, **et** (`lookPath "op"`
  **ou** `op_connect_host` non vide). Empreinte en commentaire : hash du générateur
  (existant) **+** hash de `secret-read` **+** valeurs `op-backend`, `op_connect_host`,
  `op_service_account` (changer de backend relance la génération).
- Si `OP_CLOUD_MODE=desktop` et `op` présent : garder les invites existantes (compte,
  `op signin`) **seulement** en TTY hors `CHEZMOI_AUTOUPDATE=1`.
- Hôte sans Connect configuré **et** sans `op` utilisable ⇒ message + `exit 0`
  (comportement actuel « skip ») ; hôte avec Connect configuré dont la lecture échoue
  ⇒ code ≠ 0 (chezmoi réessaiera ; `chezmoi-autoupdate` alerte en catégorie `chezmoi`).
- `mac-pro` : `alert` toujours sauté (inchangé).

## Tasks

- [x] Tests d'abord (`scripts/test_generated_config.py`) : faux `secret-read` dans un `PATH` de bac à sable, qui sert des JSON d'éléments ou sort en 3/4.
- [x] Remplacer `op_output(["item","get",…,"--vault","Private",…])` par un appel `secret-read --item` (sortie plafonnée, stderr jeté, `timeout`).
- [x] Scinder `generate_secrets` : Infra ⇒ `secrets.*` ; Private (postes) ⇒ `secrets-personal.*` ; détection des doublons.
- [x] Passer `generate_alert` sur `op://Infra/Telegram`.
- [x] Mettre à jour le script `run_onchange_generate-secrets.sh.tmpl` (condition, empreinte, flux).
- [x] Ignorer les fichiers `secrets-personal` dans `.chezmoiignore.tmpl`.
- [x] Mettre à jour `docs/GENERATED_CONFIG.md`.

## Acceptance Criteria

- [x] Faux `secret-read` en échec (code 3) ⇒ `secrets.zsh`, `secrets-personal.zsh` et `agent-alert.conf` existants **identiques** (hash avant/après), code de sortie 1, aucun fichier temporaire restant.
- [x] Succès Infra + échec Private ⇒ `secrets.zsh` mis à jour, `secrets-personal.zsh` conservé, code 1.
- [x] Étiquette dans les deux éléments ⇒ aucun des deux fichiers modifié, message nommant l'étiquette, sans valeur.
- [x] Élément Infra sans étiquette utile ⇒ fichier conservé, code 1.
- [x] Hôte `OP_CLOUD_MODE=none` ou `service-account` ⇒ `Private` jamais demandé (le faux `secret-read` enregistre ses arguments).
- [x] `alert` lit `op://Infra/Telegram` ; aucun appel à `op` direct ni `--vault Private` dans le générateur pour `secrets`/`alert` (`ssh` macOS inchangé).
- [x] Aucun secret dans argv des faux binaires ni dans stdout/stderr du générateur (chaînes sentinelles).
- [x] Le modèle `run_onchange_generate-secrets.sh.tmpl` passe `bash -n` une fois rendu pour un profil `rpi` (Connect configuré, sans `op`) et `mac-personal`.

## Verification

- [x] `python3 scripts/test_generated_config.py`
- [x] `python3 scripts/test_chezmoi_consistency.py`
- [x] `! grep -nE -- '--vault", "Private", "--format' dot_local/bin/executable_dotfiles-generated-config`

## Agent Notes

- Decisions: `read_item` runs secret-read (SECRET_READ_BIN > ~/.local/bin > PATH; via sys.executable if not executable), stderr discarded, 60 s timeout, 1 MiB cap, errors raised outside except. Infra with no useful label leaves infra unset (fixes a draft bug that published an empty file). Alert failure in the chezmoi script now sets exit 1 so chezmoi retries (was: message only). Without Connect, op account/whoami checks stay, prompts only for OP_CLOUD_MODE=desktop in a TTY outside autoupdate.
- Assumptions: OP_CLOUD_MODE read from ~/.config/secret-read/config (🟢). Private item with 0 labels still publishes an empty personal file (🟡, spec only protects Infra).
- Not verifiable here: live 1Password/Connect reads; real chezmoi apply on hosts.
- No files outside boundaries needed.

### Fix round 1 (code review, orchestrator)

- Added `GenerateSecretsScript` tests: the template is rendered with `chezmoi execute-template --override-data` and run with stubs (skip without Connect/op, non-zero on Connect read failure, fingerprint lines, mac-pro skips `alert`, no prompt under `CHEZMOI_AUTOUPDATE=1` or without TTY). A real interactive TTY prompt is not tested.
- `alert` failure exits non-zero only when `op_connect_host` is set (spec); without Connect it prints and exits 0 as on origin/main. A `secrets` failure still propagates on every host (unchanged from origin/main).
- `ReadItemLimits` tests: timeout (patched `subprocess.run`, the 60 s value is hard-coded), oversize > 1 MiB, exactly at limit.
- Documented in `docs/GENERATED_CONFIG.md`: when Infra is unreadable the duplicate-label check cannot run, so the personal file may shadow a stale Infra value (publications stay independent per spec).
- Open: a Private item with zero useful labels still publishes an empty `secrets-personal.*` (spec protects only Infra).
