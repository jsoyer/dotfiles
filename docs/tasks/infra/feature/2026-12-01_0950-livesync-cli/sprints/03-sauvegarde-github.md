# Sprint 3: Sauvegarde GitHub unique (`vault-git-backup`)

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 3 of 4
- **Depends on:** Sprint 1
- **Batch:** 2 (parallèle avec le sprint 2, aucun fichier commun)
- **Model:** sonnet
- **Estimated effort:** M

## Objective

Une seule machine (l'hôte de sauvegarde `penelope`, en mode démon — désigné par
la donnée, jamais par un nom codé) commite et pousse périodiquement **chaque**
coffre LiveSync qui lui est confié vers son propre dépôt GitHub (une instance
`vault-git-backup@<coffre>` par coffre), sans jamais forcer, sans
supprimer les entrées cachées suivies (`.obsidian/`), sans commiter de secret ; les
autres clones du dépôt passent en lecture seule.

**Indépendance vis-à-vis du sprint 2 :** ce sprint ne lit que `instance.env` (contrat du
sprint 1) ; les tests écrivent à la main un `instance.env` avec `LIVESYNC_MODE=daemon`
dans le bac à sable. Aucun code du sprint 2 n'est appelé, d'où l'exécution en parallèle.

## File Boundaries

### Creates (new files)

- `dot_local/bin/executable_vault-git-backup` — `init`, `run`, `--readonly-clone`, `--install-timer`, `--uninstall-timer` (bash, Linux)
- `dot_local/share/livesync-cli/vault-git-backup@.service` — oneshot utilisateur
- `dot_local/share/livesync-cli/vault-git-backup@.timer` — horaire
- `scripts/test_vault_git_backup.py` — tests avec vrai `git` et dépôt nu local

### Modifies (can touch)

- (aucun)

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_livesync-setup` — disposition des instances (`~/.config/livesync-cli/<instance>/instance.env` : `LIVESYNC_VAULT`, `LIVESYNC_MODE`)
- `dot_local/bin/executable_livesync-settings` — emplacement de `settings.json` (canari de secret)
- `dot_local/bin/executable_agent-alert` — interface d'alerte
- `dot_local/bin/executable_agents-update` — modèle `--install-timer`
- `scripts/test_livesync_cli.py` — utilitaires de bac à sable réutilisables (copier, ne pas importer si cela couple les tests)

### Shared Contracts (consume from prior sprints or PRD)

**Contexte :** un dépôt par coffre (spec §3, U12) : `noxys` → `noxys-eu/noxys-obsidian-vault`
(branche `main`, `.obsidian/` commité, commits aussi par `cursor[bot]`) ; `jsoyer` →
`jsoyer/obsidian-vault` ; `varonis` → aucun (postes seulement, spec U14 ; le
script n'en sait rien : il ne connaît que `--instance` et `--remote`). LiveSync **exclut les entrées cachées** (`.git`,
`.obsidian`, `.gitignore`…) : le coffre de l'hôte démon ne contient que les notes ;
les entrées cachées suivies par git doivent donc être **restaurées depuis `HEAD`**
et jamais commitées comme supprimées. Aucune tâche de sauvegarde n'existe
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
  <branch>` ; `git reset --mixed origin/<branch>` (index = GitHub, arbre de
  travail = LiveSync intact) ; `git checkout -- <entrées cachées suivies>` ;
  **canari complet** : recherche des valeurs `couchDB_PASSWORD`/`passphrase` dans
  tout l'arbre suivi (`git grep -F -f <fichier 0600> HEAD`) ; un résultat ⇒ code 4,
  alerte (chemins seulement), rien écrit — remédiation manuelle : rotation du secret
  et purge de l'historique ; écrit `backup.env`. Refus (code 4) si `.git` existe avec un autre `origin`, ou si
  `URL` contient des identifiants (`https://…@`, `…:token@`) : seules les URL SSH
  (`git@github.com:…`) ou HTTPS sans identifiants sont acceptées. Authentification
  par défaut : une clé de déploiement **par dépôt** `~/.ssh/vault-backup-<instance>_ed25519` (0600,
  hors du coffre, limitée au dépôt de ce coffre) via `GIT_SSH_COMMAND="ssh -i … -o
  IdentitiesOnly=yes"` écrit dans `backup.env` (`VAULT_BACKUP_SSH_KEY=<chemin>`) ;
  `init` refuse (code 4) une clé dont le mode n'est pas 0600 ou située sous le
  coffre. Création de la clé et règle GitHub anti force-push : sprint 0 (spec §10).
- `vault-git-backup run [--instance N] [--dry-run]` : verrou `flock -n` (déjà pris ⇒
  code 0 « en cours ») ; restaurer les entrées cachées suivies manquantes
  (`git ls-files -d` filtré sur les chemins dont un composant commence par `.`) ;
  `git add -A -- . ':(exclude,glob)**/.*' ':(exclude,glob).*'` ; **canari** : lire
  `couchDB_PASSWORD` et `passphrase` de `settings.json` (Python stdlib, valeurs
  jamais affichées) et refuser (code 4, alerte) si l'une figure dans un fichier
  **modifié ou ajouté par ce commit** (`git diff --cached --name-only
  --diff-filter=AM`, puis `git grep --cached -F -f <fichier temporaire 0600> --
  <ces chemins>` ; un fichier inchangé depuis `HEAD`, p. ex. `.obsidian/`, ne
  bloque pas indéfiniment la sauvegarde), ou si un chemin indexé
  contient `.livesync`, `settings.json` ou `-livesync-v2` ; **garde de suppression massive** (déclenchée si **au moins une** des trois
  conditions est vraie, un test par condition) : (a) plus de 20 suppressions
  de fichiers suivis non cachés dans l'index, **ou** (b) suppressions > 10 % de ces
  fichiers, **ou** (c) la disparition complète d'un dossier de premier niveau présent dans `HEAD` (quelle
  que soit sa taille) ⇒ code 4,
  alerte (nombre seulement), rien commité, `git reset` de l'index ; si rien à commiter **et** `HEAD` n'est pas en avance sur `origin/<branch>` (après `git fetch origin` ; test du commit laissé par un conflit ⇒ poussé au passage suivant) ⇒
  code 0 ; si rien à commiter mais `HEAD` en avance (commit laissé par un conflit
  précédent) ⇒ on saute le commit et on enchaîne `pull --rebase` puis `push` ;
  sinon `git commit -m "vault: backup <hôte> <AAAA-MM-JJTHH:MMZ>"` (auteur :
  `user.name`/`user.email` de la config git locale du coffre, défaut
  `vault-backup <hôte>` / `vault-backup@<hôte>.local`) ; `git pull --rebase origin
  <branch>` ; conflit ⇒ `git rebase --abort`, alerte (hôte + chemins en conflit,
  pas de contenu), code 1, commit local conservé pour le passage suivant ;
  `git push origin HEAD:<branch>` **sans** `--force`/`--force-with-lease`/`+` ;
  échec ⇒ alerte, code 1.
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
- Codes : 0 ok / rien à faire, 1 échec ou conflit (alerté), 2 usage, 4 refus
  (`run` sans `backup.env`, canari, suppression massive, `init` sur mauvais origin ou URL à identifiants,
  instance non démon).
- Alerte : `agent-alert --title "vault-git-backup <hôte>" --priority high "<message
  sans secret ni contenu de note>"` ; absence d'`agent-alert` ⇒ stderr.
- **Un seul hôte** : `run` refuse (code 4) si `backup.env` est absent (seul `init`
  le crée) — l'unicité du pousseur **par coffre** est assurée par la donnée chezmoi
  `backup = true` de l'entrée de ce coffre, posée sur un seul hôte (sprint 4) et par la procédure manuelle (spec §20).

**Fixtures de test :** toute valeur factice de secret (`couchDB_PASSWORD`, `passphrase`, `couchDB_USER`) commence par `TEST-` (ex. `"passphrase": "TEST-passphrase"`) — l'invariant « Aucun secret LiveSync dans le dépôt » s'appuie dessus.

### Consumed Invariants (from INVARIANTS.md)

- Pas de `--force` git
- Aucun secret LiveSync dans le dépôt (et dans le dépôt du coffre)
- Opt-out définitif (`run` sort en code 0 silencieux si le marqueur d'hôte `~/.local/state/livesync-cli/opt-out` ou celui du coffre `opt-out.d/<instance>` existe)

## Tasks

- [ ] Test d'abord (RED) dans `scripts/test_vault_git_backup.py` : vrai `git` (configuré dans le bac à sable : `HOME` temporaire, `GIT_CONFIG_GLOBAL` vide, `init.defaultBranch=main`), dépôt nu local comme `origin`, faux `agent-alert` qui journalise argv ; puis implémentation.
- [ ] `init` : cas nominal (le dépôt nu contient `.obsidian/app.json` + `a.md` ; le coffre contient `a.md` modifié + `b.md`) ⇒ après `init`, `.obsidian/app.json` présent dans l'arbre, `git status --porcelain` montre `a.md` modifié et `b.md` nouveau, rien de supprimé. Refus si autre `origin` ; refus si instance non démon.
- [ ] `init` refuse (code 4) `https://u:p@h/r.git` et `https://tok@h/r.git` sans rien écrire (ni `.git/config`, ni `backup.env`) et sans afficher l'URL complète ; accepte `git@h:r.git` et `https://h/r.git`. Clé `VAULT_BACKUP_SSH_KEY` en 0644 ou sous le coffre ⇒ code 4 ; en 0600 ⇒ `GIT_SSH_COMMAND` utilisé par `fetch`/`push` (vérifié via un faux `ssh` ou l'environnement du faux `git`).
- [ ] `run` nominal ⇒ un commit au message attendu, poussé ; second `run` sans changement ⇒ aucun commit.
- [ ] Entrées cachées : supprimer `.obsidian/app.json` de l'arbre avant `run` ⇒ restauré, jamais commité comme supprimé ; un nouveau fichier caché (`.trash/x.md`) n'est pas indexé.
- [ ] Canari complet à `init` : la valeur de `passphrase` présente dans un fichier déjà commité du dépôt nu ⇒ `init` code 4, pas de `backup.env`, alerte sans la valeur.
- [ ] Canari : un fichier contenant la valeur de `passphrase` du faux `settings.json` ⇒ code 4, rien commité, alerte sans la valeur (vérifier argv du faux `agent-alert` et stdout/stderr) ; chemin `.livesync/…` ou `x-livesync-v2/…` jamais indexé.
- [ ] Conflit : commit concurrent sur le dépôt nu touchant la même ligne ⇒ `rebase --abort`, code 1, alerte, aucun push, commit local conservé ; après résolution manuelle simulée, `run` suivant pousse.
- [ ] Remote avancé sans conflit (commit `cursor[bot]` sur un autre fichier) ⇒ rebase + push OK.
- [ ] Aucune option de forçage : test par recherche de texte (`--force`, `-f ` après `push`, `+HEAD`, `+refs`, `--force-with-lease`) sur le script.
- [ ] `run --instance jsoyer` sans `backup.env` (coffre non confié à cet hôte) ⇒ code 4, aucun appel git réseau.
- [ ] Suppression massive : dépôt nu avec `Varonis/` (25 notes) absent du coffre ⇒ code 4, alerte, aucun commit ni push ; dossier `Varonis/` de 2 notes absent ⇒ code 4 aussi ; 3 suppressions sur 100 fichiers dans des dossiers qui gardent d'autres fichiers ⇒ commit normal.
- [ ] Verrou : second `run` concurrent ⇒ code 0 « en cours ».
- [ ] `--readonly-clone` : URL de push = `DISABLED`, `git push` échoue ensuite ; idempotent.
- [ ] `--install-timer` / `--uninstall-timer` avec faux `systemctl` : modèles copiés, `enable --now vault-git-backup@noxys.timer` puis `@jsoyer.timer` ; retrait de `noxys` laisse `jsoyer` actif ; aucun drop-in.
- [ ] Deux coffres : `init` de `noxys` et de `jsoyer` vers deux dépôts nus distincts, chacun avec sa clé ; `run --instance noxys` ne touche ni le dépôt ni le verrou de `jsoyer`.
- [ ] Aucun nom d'hôte du parc (`penelope`, `satanas`…) dans le script ni dans les unités (test textuel).
- [ ] Opt-out : marqueur présent ⇒ `run` code 0 sans action.
- [ ] `--help` (en-tête de commentaires), `bash -n`, pas de bash4-isme (même règle que le sprint 1 par cohérence).

## Acceptance Criteria

- [ ] `python3 scripts/test_vault_git_backup.py` passe (≥ 14 tests couvrant chaque tâche).
- [ ] Aucun chemin d'exécution ne pousse avec forçage (test textuel + test fonctionnel du conflit).
- [ ] Les entrées cachées suivies ne sont jamais commitées comme supprimées.
- [ ] `init` refuse toute URL de remote contenant des identifiants et toute clé de déploiement non 0600 ou située dans le coffre.
- [ ] Aucun secret ni contenu de note dans argv d'`agent-alert`, stdout/stderr ou `backup-<instance>.log`.

## Verification

- [ ] `python3 scripts/test_vault_git_backup.py`
- [ ] `bash -n dot_local/bin/executable_vault-git-backup`
- [ ] `! grep -nE 'push[^|;]*(--force|--force-with-lease| -f( |$)|\+HEAD|\+refs)' dot_local/bin/executable_vault-git-backup`

## Agent Notes

_(rempli par le sprint-executor)_
