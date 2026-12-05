# Sprint 4: Sauvegarde GitHub unique (`vault-git-backup`)

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 4 of 5
- **Depends on:** Sprints 1, 2
- **Batch:** 3 (parallèle avec le sprint 3, aucun fichier commun)
- **Model:** sonnet
- **Estimated effort:** M

## Objective

Une seule machine (l'hôte de sauvegarde `REDACTED-HOST`, en mode démon — désigné par
la donnée, jamais par un nom codé) commite et pousse périodiquement **chaque**
coffre LiveSync qui lui est confié vers son propre dépôt GitHub (une instance
`vault-git-backup@<coffre>` par coffre), **sans jamais écrire dans le coffre**
(commit seul), sans jamais forcer, sans supprimer les entrées cachées suivies
(`.obsidian/`), sans commiter de secret (politique `.obsidian` + canari), et refuse
tant qu'un dossier `Varonis/` existe ; les autres clones du dépôt passent en
lecture seule.

**Indépendance vis-à-vis du sprint 3 :** ce sprint ne lit que `instance.env` (contrat du
sprint 2) et redéclare la constante `WORK_ONLY_DIRS` (même valeur, spec §12) ; les tests écrivent à la main un `instance.env` avec `LIVESYNC_MODE=daemon`
dans le bac à sable. Aucun code du sprint 3 n'est appelé, d'où l'exécution en parallèle.

## File Boundaries

### Creates (new files)

- `dot_local/bin/executable_vault-git-backup` — `init`, `run`, `--readonly-clone`, `--install-timer`, `--uninstall-timer` (bash, Linux)
- `dot_local/share/livesync-cli/vault-git-backup@.service` — oneshot utilisateur
- `dot_local/share/livesync-cli/vault-git-backup@.timer` — horaire
- `dot_local/share/livesync-cli/vault-gitignore` — politique `.obsidian` (motifs : `.obsidian/plugins/*/data.json`, `.obsidian/workspace*.json`, `.livesync/`, `*-livesync-v2*/`)
- `scripts/test_vault_git_backup.py` — tests avec vrai `git` et dépôt nu local

### Modifies (can touch)

- (aucun)

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_livesync-settings` — emplacement de `settings.json` (canari de secret)
- `dot_local/bin/executable_agent-alert` — interface d'alerte
- `dot_local/bin/executable_agents-update` — modèle `--install-timer`

### Shared Contracts (consume from prior sprints or PRD)

- Disposition des instances (spec §11, livrée au sprint 2) : `~/.config/livesync-cli/<instance>/instance.env` (`LIVESYNC_VAULT`, `LIVESYNC_MODE`), lue via ce contrat et non via `executable_livesync-setup`, que le sprint 3 modifie en parallèle.
- Bac à sable de test : écrit dans `scripts/test_vault_git_backup.py` lui-même (pas de lecture ni d'import de `scripts/test_livesync_cli.py`, modifié en parallèle par le sprint 3).

**Contexte :** un dépôt par coffre (spec §3, U12) : `noxys` → `noxys-eu/noxys-obsidian-vault`
(branche `main`, `.obsidian/` commité, commits aussi par `cursor[bot]`) ; `jsoyer` →
`jsoyer/obsidian-vault` ; `varonis` → aucun (postes seulement, spec U14 ; le
script n'en sait rien : il ne connaît que `--instance` et `--remote`). LiveSync **exclut les entrées cachées** (`.git`,
`.obsidian`, `.gitignore`…) : le coffre de l'hôte démon ne contient que les notes ;
les entrées cachées suivies par git restent donc **dans l'index** (jamais
restaurées sur disque, jamais commitées comme supprimées). Aucune tâche de sauvegarde n'existe
aujourd'hui dans le dépôt dotfiles.

**Disposition :** instance `~/.config/livesync-cli/<instance>/instance.env`
(`LIVESYNC_VAULT=<chemin absolu>`, `LIVESYNC_MODE=daemon`) ; réglages
`~/.config/livesync-cli/<instance>/settings.json` (JSON, clés `couchDB_PASSWORD`,
`passphrase`). Config de la sauvegarde :
`~/.config/livesync-cli/<instance>/backup.env` (0600) : `BACKUP_REMOTE=<url ssh ou
https sans identifiants>`, `BACKUP_BRANCH=main`. État :
`~/.local/state/livesync-cli/backup-<instance>.lock`, `backup-<instance>.log`.

**CLI :**
- `vault-git-backup init --instance N --remote URL [--branch main]` : exige
  `LIVESYNC_MODE=daemon` et un coffre déjà amorcé (non vide) ; `git init` dans le
  coffre s'il n'y a pas de `.git` ; `remote add origin URL` ; `git fetch origin
  <branch>` ; `git reset -q --mixed origin/<branch>` (index = GitHub, arbre de
  travail = LiveSync **intact** : aucun `checkout`, aucun fichier écrit dans le
  coffre) ; **garde `Varonis/`** (constante `WORK_ONLY_DIRS="Varonis"`, la même que
  `livesync-setup`) : un dossier de cette liste dans le coffre **ou** dans l'arbre
  `origin/<branch>` ⇒ code 4, rien écrit, message renvoyant au sprint 0 (spec U16) ;
  copie de la politique `~/.local/share/livesync-cli/vault-gitignore` dans
  `.git/info/exclude` ; **canari complet** : recherche des valeurs
  `couchDB_PASSWORD`/`passphrase` dans tout l'arbre `origin/<branch>` (`git grep -l -F
  -f <fichier 0600> origin/<branch>`) ; résultat **hors** des motifs de la politique
  ⇒ code 4, rien écrit (ni `backup.env`), sortie et alerte qui listent les chemins
  (jamais la valeur) et la remédiation « ajouter le motif à la politique (PR),
  changer le secret, purger l'historique à la main » ; résultat **dans** la
  politique ⇒ avertissement (mêmes chemins, « secret dans l'historique : changer le
  secret, purge facultative ») sans blocage ; écrit `backup.env`. Refus (code 4) si
  `.git` existe avec un autre `origin`, ou si `URL` contient des identifiants
  (`https://…@`, `…:token@`) : seules les URL SSH (`git@github.com:…`) ou HTTPS sans
  identifiants sont acceptées. Authentification par défaut : une clé de déploiement
  **par dépôt** `~/.ssh/vault-backup-<instance>_ed25519` (0600, hors du coffre,
  limitée au dépôt de ce coffre) via `GIT_SSH_COMMAND="ssh -i … -o
  IdentitiesOnly=yes"` écrit dans `backup.env` (`VAULT_BACKUP_SSH_KEY=<chemin>`) ;
  `init` refuse (code 4) une clé dont le mode n'est pas 0600 ou située sous le
  coffre. Création de la clé et règle GitHub anti force-push : sprint 0 (spec §10).
  Aucune réécriture de l'historique, jamais.
- `vault-git-backup run [--instance N] [--dry-run]` — **commit seul, jamais
  d'écriture dans le coffre** (spec D14), dans cet ordre :
  1. verrou `flock -n` (déjà pris ⇒ code 0 « en cours ») ; construction en cours
     (`~/.local/state/livesync-cli/update.lock/pid` d'un PID vivant, contrat du sprint 1,
     U20) ⇒ code 0 « construction en cours », journalisé, sans alerte, passage
     suivant ; opt-out ⇒ code 0
     silencieux ; `backup.env` absent ⇒ code 4 ; garde `Varonis/` sur le coffre ;
  2. `git fetch origin <branch>` ; commits de `HEAD..origin/<branch>` dont l'auteur
     n'est pas l'identité de sauvegarde ⇒ une alerte qui liste SHA court + auteur
     (pas de contenu), le passage continue ; garde `Varonis/` sur l'arbre
     `origin/<branch>` ;
  3. `git reset -q --mixed origin/<branch>` (HEAD et index = GitHub, coffre intact) ;
  4. politique dans l'index : `git rm -r -q --cached --ignore-unmatch` des fichiers
     suivis qui correspondent aux motifs de `vault-gitignore` ; `.gitignore` de
     l'index complété des motifs manquants (contenu lu par `git show
     :.gitignore`, objet écrit par `git hash-object -w --stdin`, `git update-index
     --add --cacheinfo 100644,<sha>,.gitignore`) ;
  5. `git add -A -- . ':(exclude,glob)**/.*' ':(exclude,glob).*'` (les entrées
     cachées suivies restent celles d'`origin` : jamais commitées comme supprimées) ;
  6. gardes (échec ⇒ `git reset -q --mixed origin/<branch>`, code 4, alerte) :
     **canari** sur les fichiers ajoutés ou modifiés (`git diff --cached --name-only
     --diff-filter=AM`, puis `git grep --cached -l -F -f <fichier temporaire 0600> --
     <ces chemins>`, valeurs lues de `settings.json` en Python stdlib, jamais
     affichées ; mêmes chemins et remédiation qu'à `init`) ; chemin indexé contenant
     `.livesync/` ou `-livesync-v2` **encore** présent après l'étape 4 (filet de sécurité : ne
     se déclenche que si la politique n'a pas retiré le chemin, p. ex. politique absente ou
     altérée ; le canari couvre un `settings.json` porteur de secret) ; **suppression massive**
     (déclenchée si **au moins une** des trois conditions est vraie, un test par
     condition) : (a) plus de 20 suppressions de fichiers suivis non cachés dans
     l'index, **ou** (b) suppressions > 10 % de ces fichiers, **ou** (c) la
     disparition complète d'un dossier de premier niveau présent dans
     `origin/<branch>` (quelle que soit sa taille) — alerte avec le nombre seulement ;
  7. rien d'indexé par rapport à `origin/<branch>` ⇒ code 0 ;
  8. `git commit -m "vault: backup <hôte> <AAAA-MM-JJTHH:MMZ>"` (auteur :
     `user.name`/`user.email` de la config git locale du coffre, défaut
     `vault-backup <hôte>` / `vault-backup@<hôte>.local`) ; `git push origin
     HEAD:<branch>` **sans** `--force`/`--force-with-lease`/`+` ; refus (dépôt avancé
     entre-temps) ou échec ⇒ alerte, code 1 ; le passage suivant repart de l'étape 2
     (le commit local est recalculé, jamais poussé de force).
  Conséquence documentée : le coffre (LiveSync) fait foi ; une modification
  étrangère d'une note est remplacée par l'état du coffre au commit suivant mais
  reste dans l'historique (alerte de l'étape 2).
- `vault-git-backup --readonly-clone PATH` : `git -C PATH remote set-url --push
  origin DISABLED` ; idempotent ; affiche l'URL de push résultante.
- `vault-git-backup --install-timer --instance N` / `--uninstall-timer --instance N` :
  copie les **modèles** `vault-git-backup@.service`/`.timer` depuis
  `~/.local/share/livesync-cli/` vers `~/.config/systemd/user/` (une fois pour tous
  les coffres), `ExecStart=%h/.local/bin/vault-git-backup run --instance %i`
  (aucun drop-in), `systemctl --user enable --now vault-git-backup@N.timer` ;
  `--uninstall-timer` désactive seulement l'instance N et retire les modèles quand
  plus aucune instance n'est active ; minuterie `OnCalendar=hourly`, `RandomizedDelaySec=5m`,
  `Persistent=true`.
- Codes : 0 ok / rien à faire, 1 échec ou push refusé (alerté), 2 usage, 4 refus
  (`run` sans `backup.env`, canari hors politique, `Varonis/`, suppression massive, `init` sur mauvais origin ou URL à identifiants,
  instance non démon).
- Alerte : `agent-alert --title "vault-git-backup <hôte>" --priority high "<message
  sans secret ni contenu de note>"` ; absence d'`agent-alert` ⇒ stderr.
- **Un seul hôte** : `run` refuse (code 4) si `backup.env` est absent (seul `init`
  le crée) — l'unicité du pousseur **par coffre** est assurée par la donnée chezmoi
  `backup = true` de l'entrée de ce coffre, posée sur un seul hôte (sprint 5) et par la procédure manuelle (spec §20).

**Fixtures de test :** toute valeur factice de secret (`couchDB_PASSWORD`, `passphrase`, `couchDB_USER`) commence par `TEST-` (ex. `"passphrase": "TEST-passphrase"`) — l'invariant « Aucun secret LiveSync dans le dépôt » s'appuie dessus.

### Consumed Invariants (from INVARIANTS.md)

- Pas de `--force` git
- Aucun secret LiveSync dans le dépôt (et dans le dépôt du coffre)
- Opt-out définitif (`run` sort en code 0 silencieux si le marqueur d'hôte `~/.local/state/livesync-cli/opt-out` ou celui du coffre `opt-out.d/<instance>` existe)

## Tasks

- [x] Test d'abord (RED) dans `scripts/test_vault_git_backup.py` : vrai `git` (configuré dans le bac à sable : `HOME` temporaire, `GIT_CONFIG_GLOBAL` vide, `init.defaultBranch=main`), dépôt nu local comme `origin`, faux `agent-alert` qui journalise argv ; puis implémentation.
- [x] `init` : cas nominal (le dépôt nu contient `.obsidian/app.json` + `a.md` ; le coffre contient `a.md` modifié + `b.md`) ⇒ après `init`, `.obsidian/app.json` présent dans l'index mais **pas** écrit dans le coffre (liste des fichiers du coffre identique avant/après), `git status --porcelain` montre `a.md` modifié et `b.md` nouveau, `.git/info/exclude` contient la politique. Refus si autre `origin` ; refus si instance non démon.
- [x] `init` refuse (code 4) `https://u:p@h/r.git` et `https://tok@h/r.git` sans rien écrire (ni `.git/config`, ni `backup.env`) et sans afficher l'URL complète ; accepte `git@h:r.git` et `https://h/r.git`. Clé `VAULT_BACKUP_SSH_KEY` en 0644 ou sous le coffre ⇒ code 4 ; en 0600 ⇒ `GIT_SSH_COMMAND` utilisé par `fetch`/`push` (vérifié via un faux `ssh` ou l'environnement du faux `git`).
- [x] `run` nominal ⇒ un commit au message attendu, poussé ; second `run` sans changement ⇒ aucun commit ; aucun fichier du coffre créé, modifié ni supprimé par `run` (empreinte du coffre avant/après, hors `.git`).
- [x] Entrées cachées : `.obsidian/app.json` absent du coffre ⇒ toujours suivi après `run`, jamais commité comme supprimé, jamais recréé sur disque ; un nouveau fichier caché (`.trash/x.md`) n'est pas indexé.
- [x] Politique : dépôt nu avec `.obsidian/plugins/obsidian-livesync/data.json` et `.obsidian/workspace.json` suivis ⇒ après `run`, ces chemins ne sont plus suivis, `.gitignore` d'`origin` contient les motifs (ajoutés à un `.gitignore` existant sans en retirer de ligne), aucun fichier écrit dans le coffre ; second `run` ⇒ aucun commit.
- [x] Canari complet à `init` : la valeur de `passphrase` dans `notes/x.md` déjà commité ⇒ `init` code 4, pas de `backup.env`, sortie et alerte avec le chemin et la remédiation, sans la valeur ; la même valeur seulement dans `.obsidian/plugins/obsidian-livesync/data.json` ⇒ `init` code 0 avec l'avertissement (rotation, purge facultative).
- [x] Canari : un fichier contenant la valeur de `passphrase` du faux `settings.json` ⇒ code 4, rien commité, alerte sans la valeur (vérifier argv du faux `agent-alert` et stdout/stderr) ; chemin `.livesync/…` ou `x-livesync-v2/…` jamais indexé.
- [x] Commit étranger : commit `cursor[bot]` sur le dépôt nu modifiant `a.md` (même ligne que le coffre) ⇒ `run` code 0, une alerte listant le SHA court et l'auteur, commit poussé dont `a.md` = contenu du coffre, le commit étranger reste dans l'historique ; aucun `rebase`/`merge`/`pull`/`checkout` dans le journal du faux `git` enveloppant le vrai (ou dans le script, test textuel).
- [x] Push refusé : un commit arrive sur le dépôt nu entre le `fetch` et le `push` (crochet `pre-receive` de test ou faux `git push`) ⇒ code 1, alerte, aucun forçage ; `run` suivant pousse.
- [x] Aucune option de forçage : test par recherche de texte (`--force`, `-f ` après `push`, `+HEAD`, `+refs`, `--force-with-lease`) sur le script.
- [x] `run --instance jsoyer` sans `backup.env` (coffre non confié à cet hôte) ⇒ code 4, aucun appel git réseau.
- [x] Garde `Varonis/` : `Varonis/a.md` dans le coffre ⇒ `init` et `run` code 4 ; `Varonis/` seulement dans `origin/main` ⇒ code 4 aussi ; rien écrit, rien poussé.
- [x] Suppression massive : dépôt nu avec `Archives/` (25 notes) absent du coffre ⇒ code 4, alerte, aucun commit ni push, index recalé sur `origin` ; dossier `Archives/` de 2 notes absent ⇒ code 4 aussi ; 3 suppressions sur 100 fichiers dans des dossiers qui gardent d'autres fichiers ⇒ commit normal.
- [x] Verrou : second `run` concurrent ⇒ code 0 « en cours ».
- [x] `--readonly-clone` : URL de push = `DISABLED`, `git push` échoue ensuite ; idempotent.
- [x] `--install-timer` / `--uninstall-timer` avec faux `systemctl` : modèles copiés, `enable --now vault-git-backup@noxys.timer` puis `@jsoyer.timer` ; retrait de `noxys` laisse `jsoyer` actif ; aucun drop-in.
- [x] Deux coffres : `init` de `noxys` et de `jsoyer` vers deux dépôts nus distincts, chacun avec sa clé ; `run --instance noxys` ne touche ni le dépôt ni le verrou de `jsoyer`.
- [x] Aucun nom d'hôte du parc (`REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `openbot`, `orcadev`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST` (liste de l'invariant « Aucun nom d'hôte codé ; hôte interdit » ; `docker`, nom générique, n'est pas testé textuellement)) dans le script ni dans les unités (test textuel).
- [x] Opt-out : marqueur présent ⇒ `run` code 0 sans action.
- [x] `--help` (en-tête de commentaires), `bash -n`, pas de bash4-isme (même règle que le sprint 2 par cohérence).

## Acceptance Criteria

- [x] `python3 scripts/test_vault_git_backup.py` passe (≥ 18 tests couvrant chaque tâche).
- [x] Aucun chemin d'exécution ne pousse avec forçage (test textuel + test fonctionnel du push refusé).
- [x] Les entrées cachées suivies ne sont jamais commitées comme supprimées (hors fichiers de la politique, retirés explicitement).
- [x] `init` et `run` n'écrivent jamais dans le coffre (hors `.git/`) et ne réécrivent jamais l'historique.
- [x] Un chemin `Varonis/` (coffre ou `origin`) bloque `init` et `run`.
- [x] `init` refuse toute URL de remote contenant des identifiants et toute clé de déploiement non 0600 ou située dans le coffre.
- [x] Aucun secret ni contenu de note dans argv d'`agent-alert`, stdout/stderr ou `backup-<instance>.log`.

## Verification

- [x] `python3 scripts/test_vault_git_backup.py`
- [x] `bash -n dot_local/bin/executable_vault-git-backup`
- [x] `! grep -nE 'push[^|;]*(--force|--force-with-lease| -f( |$)|\+HEAD|\+refs)' dot_local/bin/executable_vault-git-backup`
- [x] `! grep -vE '^[[:space:]]*#' dot_local/bin/executable_vault-git-backup | grep -nE 'git[^|;]* (pull|rebase|merge|checkout|filter-repo|filter-branch)( |$)'` (lignes de commentaire exclues)

## Agent Notes

Sprint executor (sonnet) wrote the code and tests; the harness then refused its git-named shell commands (isolation worktree mismatch), so the orchestrator ran the remaining checks, fixed lint/portability findings and committed.

### Décisions
- `init`/`run` accept a local path or `file://` remote only with `VAULT_BACKUP_ALLOW_LOCAL=1` (test hook, no GitHub access); production accepts SSH and HTTPS without credentials only.
- `init` takes an extra `--ssh-key PATH` (default `~/.ssh/vault-backup-<instance>_ed25519`); a missing key is refused (code 4) only for SSH remotes. If `init` refuses after creating `.git` or adding `origin`, it removes what it created (vault unchanged).
- `run` without `backup.env`, without `.git` or with a bad key: alert + code 4. Missing/unreadable `settings.json` fails closed (code 4: the canary cannot run).
- `git add -A` excludes hidden entries with three pathspecs (`**/.*`, `.*`, `**/.*/**`). Mass deletion is counted with `--no-renames`, ignoring hidden and policy-removed paths.
- A `Varonis/` present only on origin is caught by the dedicated origin guard (and also by mass-deletion rule (c)).
- Test sandbox: sandbox `HOME`, global gitconfig with `init.defaultBranch=main` and `insteadOf` rewrites so `https://h/` and `git@h:` fail locally (no network).

### Orchestrator fixes
- shellcheck SC2295 (3x, tab-separator expansions quoted).
- `readlink -f` (forbidden by the "Portabilité bash 3.2" invariant) replaced by a `real_path` helper (`python3 os.path.realpath`), fail closed in `validate_key`.
- `test_help_syntax_and_bash3_style` now uses the invariant's exact regex and a real executable-bit assertion (was `... or True`).

### Vérifications (2026-12-04)
- `python3 scripts/test_vault_git_backup.py`: 31 OK; `uvx --python 3.9 python ...`: 31 OK; `py_compile` OK; `bash -n`, shellcheck exit 0; `git diff --check` clean; the two Verification greps clean.
- INVARIANTS in scope: secrets, no force push, hostnames (grep part), `WORK_ONLY_DIRS` (vault-git-backup part), bash 3.2 portability: PASS.
- `systemd-analyze --user verify` on the templates only reports the not-yet-installed `~/.local/bin/vault-git-backup` (expected).
- Not verified (needs real infra): real GitHub push with a deploy key, anti force-push branch rule, real hourly timer, Sprint 0 prerequisites.

### Review fix round 1 (orchestrator review, batch 3)
Code review (sonnet, diff-only): NEEDS CHANGES, no BLOCKING. Fixed by a sprint-executor (tests first, 10 red); the harness refused its compound verification command (worktree scoping), so the orchestrator finished the checks and committed.
1. Unknown-argument errors no longer echo the value (`bad_arg`), so `--remote=https://u:token@…` cannot leak: `test_unknown_argument_value_never_echoed`.
2-3. `canary_index` and `mass_deletion` write git output to files with explicit status checks and fail closed (reset, alert, code 4): `test_canary_diff_failure_fails_closed`, `test_mass_deletion_diff_failure_fails_closed`, `test_mass_deletion_ls_tree_failure_fails_closed`.
4. `git diff --cached --quiet`: 0 nothing, 1 changes, other = reset, alert, code 1: `test_cached_quiet_error_is_not_a_change`.
5. `backup.env` chmod/mv checked (init code 1): `test_init_fails_when_backup_env_cannot_be_secured`.
6. Leading `-` on URL, user or host refused (code 4): `test_ssh_url_with_leading_dash_refused`.
7. `GIT_SSH_COMMAND` adds `-o ControlMaster=no -o ControlPath=none` (no ssh master inheriting the lock fd).
8. Empty canary pattern file fails closed (code 4, no values): `test_empty_canary_fails_closed`.
9. `init` takes `backup-<instance>.lock` (`flock -n`, busy = code 1): `test_init_busy_lock_exits_1`. Consequence: `test_two_vaults_are_independent` now asserts that jsoyer's lock file is unchanged (mtime, inode) by the noxys run, instead of absent (orchestrator, same intent).
Fake git accepts `VBT_FAIL=<substring>` to fail one subcommand.
Open (not fixed, for the user) [mass-deletion part decided 2026-12-05, D24: pause then auto-accept after 24 h, `allow-deletions` one-shot file]: mass-deletion false positives (a one-file top-level directory deleted, or 1 deletion in a repo of fewer than 10 files, gives a permanent code 4 + hourly alert, no override flag); `network-online.target` does nothing in a user manager, so a `Persistent=true` catch-up at login before the network is up fails with code 1 + alert.
Verification (2026-12-04): 40 tests OK on py3 and py3.9; shellcheck, bash -n, diff --check, force/pull greps and bash 3.2 grep clean.
