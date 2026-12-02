# INVARIANTS — livesync-cli

Contrats transverses du PRD `spec.md` (§12, §13). Chaque `Verify` sort en 0 si
l'invariant tient. Chemins relatifs à la racine du dépôt dotfiles. Tous sauf « Aucun
secret LiveSync dans le dépôt » échouent aujourd'hui (fichiers absents) : la ligne
« Cible » indique le sprint après lequel la commande doit passer et rester verte.

Convention de test : toute valeur factice de secret dans un test commence par
`TEST-` (ex. `"passphrase": "TEST-passphrase"`), ce qui permet à l'invariant
« Aucun secret » de distinguer fixtures et fuites.

## Version épinglée
- **Owner:** `dot_local/share/livesync-cli/pin.env`
- **Preconditions:** tout script qui construit ou met à jour le CLI lit `pin.env` ; aucune version en dur ailleurs.
- **Postconditions:** `livesync-update` refuse (code 4) un `HEAD` amont ou une release poussée dont le commit diffère de `LIVESYNC_COMMIT` ; jamais de « dernier tag » (rejet de la PR #90, spec §21).
- **Invariants:** tag `*-cli` + SHA de 40 hex ; `NODE_MIN` ≥ 22.22.0.
- **Verify:** `f=dot_local/share/livesync-cli/pin.env; grep -qE '^LIVESYNC_TAG=[0-9]+[.][0-9]+[.][0-9]+(-patch[0-9]+)?-cli$' $f && grep -qE '^LIVESYNC_COMMIT=[0-9a-f]{40}$' $f && grep -qE '^NODE_MIN=22[.](2[2-9]|[3-9][0-9])[.][0-9]+$' $f && grep -qE '^LIVESYNC_RUNTIME_PKG_SHA256=[0-9a-f]{64}$' $f`
- **Fix:** remettre le couple tag/SHA lu sur `gh api repos/vrtmrz/obsidian-livesync/tags`.
- **Cible:** sprint 1.

## Charge utile : un seul propriétaire, un seul chemin
- **Owner:** `dot_local/bin/executable_livesync-update` (repris de la PR #90, spec D15)
- **Preconditions:** `livesync-setup`, le script chezmoi, `agentsvc update livesync` et le crochet `agents-update` délèguent toute construction, bascule ou retour arrière à `livesync-update`.
- **Postconditions:** une seule disposition `~/.local/lib/livesync-cli/{src/<tag>,releases/<release>,current,previous}` ; dépendances d'exécution par `npm ci` sur `dot_local/share/livesync-cli/runtime/package-lock.json` ; un récepteur (`LIVESYNC_BUILD=0`) ne lance jamais `npm`.
- **Invariants:** aucun autre script ne clone l'amont ni ne lance `npm ci`/`npm install` ; pas de `update-livesync-cli`.
- **Verify:** `test -f dot_local/bin/executable_livesync-update && test -f dot_local/share/livesync-cli/runtime/package-lock.json && ! test -e dot_local/bin/executable_update-livesync-cli && test -f dot_local/bin/executable_livesync-setup && ! grep -nE '(^|[^-])(npm (ci|install)|git clone)' dot_local/bin/executable_livesync-setup && python3 scripts/test_livesync_update.py`
- **Fix:** déplacer la construction dans `livesync-update` ; `livesync-setup` appelle `livesync-update --install`.
- **Cible:** sprint 2 (`livesync-update` et son test dès le sprint 1).

## Bump proposé, jamais fusionné automatiquement
- **Owner:** `.github/workflows/livesync-bump.yml` (spec D19, U20)
- **Preconditions:** l'épinglage ne change que par une PR relue ; le robot n'a que `GITHUB_TOKEN`.
- **Postconditions:** au plus une PR ouverte `livesync/pin-bump` ; la CI `validate.yml` tourne sur la branche par `workflow_dispatch` ; Jérôme fusionne.
- **Invariants:** aucune fusion automatique, aucun secret ajouté, permissions minimales (`permissions: {}` au niveau du workflow ; `contents`, `pull-requests`, `actions` en écriture au job) ; `git push --force-with-lease` seulement vers `livesync/pin-bump`.
- **Verify:** `f=.github/workflows/livesync-bump.yml; test -f $f && ! grep -nE 'gh pr merge|--auto|secrets[.]|set -x' $f && grep -q 'permissions: {}' $f && grep -q 'gh workflow run validate.yml' $f && grep -q -- '--refresh-lock' $f && LIVESYNC_REQUIRE_CHEZMOI=1 python3 scripts/test_livesync_chezmoi.py`
- **Fix:** retirer la fusion ou le secret ; revenir au contrat spec §12.
- **Cible:** sprint 5.

## Clé de poussée confinée par rrsync
- **Owner:** `dot_local/bin/executable_livesync-update` (dépôt et activation, spec D17, U21) ; `dot_local/bin/README.md` (ligne `authorized_keys`)
- **Preconditions:** un récepteur n'autorise la clé de son constructeur que par `command="/usr/bin/rrsync -wo <home>/.local/share/livesync-cli/incoming",restrict,from="…"` (ou `/usr/local/bin/rrsync`, repli spec §12).
- **Postconditions:** le constructeur n'exécute aucune commande distante (seul `rsync --server` passe, écriture seule dans `incoming/`) ; le récepteur active lui-même, après contrôle de la release, du commit, de l'OS, de l'architecture et du Node majeur.
- **Invariants:** aucune clé de poussée documentée sans `command="/usr/(local/)?bin/rrsync -wo` (chemin absolu) ; aucun `--activate-pushed`, `--rsync-path` ni `--copy-dest` dans `livesync-update` ; `<release>.ready` jamais sourcé.
- **Verify:** `f=dot_local/bin/executable_livesync-update; r=dot_local/bin/README.md; test -f $f && test -f $r && grep -q -- '--activate-incoming' $f && ! grep -nE -- '--activate-pushed|--rsync-path|--copy-dest' $f && test -f dot_local/share/livesync-cli/livesync-incoming.path && grep -qE 'command="/usr/(local/)?bin/rrsync -wo /' $r && ! grep -E 'from="[^"]*".*ssh-(ed25519|rsa)' $r | grep -vE 'command="/usr/(local/)?bin/rrsync -wo /' && python3 scripts/test_livesync_update.py && python3 scripts/test_livesync_chezmoi.py`
- **Fix:** retirer l'appel distant ; documenter la ligne `rrsync -wo` ; sur un récepteur, remplacer toute ligne de la clé sans `command=` et la recréer si elle a pu servir de shell.
- **Cible:** sprint 5 (README) ; partie `livesync-update` dès le sprint 1.

## Aucun secret LiveSync dans le dépôt
- **Owner:** §10 du PRD (tous les sprints)
- **Preconditions:** les réglages viennent de 1Password ou de stdin, jamais d'un fichier suivi ; les fixtures utilisent le préfixe `TEST-`.
- **Postconditions:** aucun mot de passe CouchDB ni phrase E2EE réels dans l'arbre suivi (hors historique `docs/tasks/**` et fixture fleet préexistante).
- **Invariants:** aucune affectation non vide de `couchDB_PASSWORD` ou `passphrase` hors fixtures `TEST-`.
- **Verify:** `! (git grep -nE "[\"'](couchDB_PASSWORD|passphrase)[\"'][[:space:]]*:[[:space:]]*[\"'][^\"']+" -- . ':!docs/tasks' ':!scripts/test_fleet_report.py' | grep -v 'TEST-')` (exclusion : fixture de masquage fleet préexistante `"passphrase": "z"`, sans rapport avec LiveSync)
- **Fix:** retirer la valeur, la faire tourner (mot de passe CouchDB, et phrase E2EE via `rebuild` depuis un poste), purger l'historique si poussée.
- **Cible:** toujours vert (doit le rester à chaque sprint).

## Pas de démon sur un poste
- **Owner:** `.chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl` (rendu) et `dot_local/bin/executable_livesync-setup` (garde d'exécution)
- **Preconditions:** les profils poste sont exactement `mac-personal mac-pro fedora-desktop fedora-atomic toolbox ubuntu-desktop arch-desktop omarchy` ; macOS est toujours poste.
- **Postconditions:** un rendu pour un profil poste ne contient jamais `--mode daemon` ; `livesync-setup --mode daemon` sort en code 4 sur un environnement poste.
- **Invariants:** le plugin Obsidian reste le seul synchroniseur du coffre d'un poste.
- **Verify:** `python3 scripts/test_livesync_cli.py && LIVESYNC_REQUIRE_CHEZMOI=1 python3 scripts/test_livesync_chezmoi.py && for p in mac-personal mac-pro fedora-desktop fedora-atomic toolbox ubuntu-desktop arch-desktop omarchy; do grep -q "$p" dot_local/bin/executable_livesync-setup || exit 1; done`
- **Fix:** réaligner la liste dans le modèle et dans `livesync-setup` ; `systemctl --user disable --now 'livesync-mirror@*'` sur le poste concerné.
- **Cible:** sprint 5 (garde d'exécution dès le sprint 2).

## Aucun nom d'hôte codé ; hôte interdit
- **Owner:** données chezmoi `[data.livesync]` (`deny`, `vaults`) et marqueur `~/.config/livesync-cli/deny` (lu par `dot_local/bin/executable_livesync-setup`, posé par `.chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl`)
- **Preconditions:** ce qui distingue un hôte (coffres, miroir, sauvegarde, interdiction, rôle constructeur/récepteur `build`/`push_to`) est une donnée par hôte ou un argument (`agent-host-setup --livesync`), jamais une liste dans un script ou une unité ; le profil `mac-pro` est exclu par nom de **profil**.
- **Postconditions:** marqueur `deny` présent ⇒ `livesync-setup` sort en code 4, même avec `--force` ; `deny = true` ⇒ le rendu chezmoi pose le marqueur et n'appelle pas `livesync-setup`.
- **Invariants:** aucun nom d'hôte du parc dans les scripts et unités LiveSync ; changer d'hébergement (VPS, arrêt de Proxmox) ne demande aucune modification de code.
- **Verify:** `grep -q 'livesync-cli/deny' dot_local/bin/executable_livesync-setup && grep -q 'livesync-cli/deny' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && for f in livesync livesync-setup livesync-settings livesync-uninstall livesync-update vault-git-backup; do test -f dot_local/bin/executable_$f || exit 1; done && ls dot_local/share/livesync-cli/*.service dot_local/share/livesync-cli/*.timer >/dev/null && ! grep -nE 'REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|openbot|orcadev|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST' dot_local/bin/executable_livesync dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync-settings dot_local/bin/executable_livesync-uninstall dot_local/bin/executable_livesync-update dot_local/bin/executable_vault-git-backup dot_local/share/livesync-cli/*.service dot_local/share/livesync-cli/*.timer .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && python3 scripts/test_livesync_cli.py && LIVESYNC_REQUIRE_CHEZMOI=1 python3 scripts/test_livesync_chezmoi.py`
- **Fix:** remplacer la liste codée par une donnée chezmoi ; sur un hôte touché à tort, `livesync-uninstall --all --purge --yes` et régénérer le mot de passe CouchDB du coffre (spec §10, Rotation).
- **Cible:** sprint 5 (marqueur lu par `livesync-setup` dès le sprint 2).

## Opt-out définitif
- **Owner:** `dot_local/bin/executable_livesync-uninstall`
- **Preconditions:** tout chemin d'installation automatique (script chezmoi, `livesync-update --install`/`--activate-incoming`, `vault-git-backup run`) teste le marqueur d'hôte `~/.local/state/livesync-cli/opt-out` et celui du coffre `opt-out.d/<instance>`.
- **Postconditions:** marqueur de coffre présent ⇒ aucune réinstallation de ce coffre sans `livesync-setup --force --instance N` manuel ; marqueur d'hôte présent ⇒ aucune réinstallation sans `livesync-setup --clear-host-opt-out` manuel (jamais retiré par `--force --instance`).
- **Invariants:** le script chezmoi n'appelle jamais `--force` ni `--clear-host-opt-out`.
- **Verify:** `grep -q 'livesync-cli/opt-out' dot_local/bin/executable_livesync-uninstall && grep -q 'opt-out.d' dot_local/bin/executable_livesync-uninstall && grep -q 'opt-out' dot_local/bin/executable_livesync-setup && grep -q 'opt-out.d' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && grep -q 'opt-out' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && ! grep -q -- '--force' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && ! grep -q -- '--clear-host-opt-out' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && grep -q -- '--clear-host-opt-out' dot_local/bin/executable_livesync-setup && grep -q 'opt-out' dot_local/bin/executable_livesync-update && python3 scripts/test_livesync_cli.py`
- **Fix:** ajouter le test du marqueur avant toute action ; retirer `--force` du chemin automatique.
- **Cible:** sprint 5 (désinstallation et setup dès le sprint 2).

## Commandes destructrices bloquées
- **Owner:** `dot_local/bin/executable_livesync`
- **Preconditions:** les agents passent par `livesync`, pas par `node …/index.cjs`.
- **Postconditions:** `rebuild`, `fetch`, `init-settings`, `setup`, `remote-*`, `p2p-host` ⇒ code 2 ; commandes base avec démon actif ⇒ code 3 ; en mode `cli`, `mirror` ⇒ code 4 et `put`/`rm`/`resolve` hors `LIVESYNC_WRITE_PREFIXES` ⇒ code 2 ; démon et commandes base partagent le verrou d'instance (jamais deux Node sur une base).
- **Invariants:** aucun de nos scripts n'appelle `rebuild` ; `fetch` n'apparaît que dans l'amorçage de `livesync-setup` (coffre vide).
- **Verify:** `grep -qw rebuild dot_local/bin/executable_livesync && grep -q LIVESYNC_WRITE_PREFIXES dot_local/bin/executable_livesync && grep -q '\.lock' dot_local/bin/executable_livesync && python3 scripts/test_livesync_cli.py && python3 scripts/test_livesync_daemon.py`
- **Fix:** remettre la commande dans la liste d'interdits ; retirer l'appel destructeur.
- **Cible:** sprint 3.

## Pas de push forcé
- **Owner:** `dot_local/bin/executable_vault-git-backup`
- **Preconditions:** un seul hôte pousse chaque coffre (donnée `backup = true` sur l'entrée du coffre, `backup.env`).
- **Postconditions:** push refusé ⇒ alerte, code 1, aucun forçage, refait au passage suivant ; le coffre n'est jamais écrit (commit seul : `reset --mixed`, jamais `pull`/`rebase`/`merge`/`checkout`) ; l'historique n'est jamais réécrit.
- **Invariants:** aucune option de forçage sur `git push` ; aucune commande git qui écrit l'arbre de travail.
- **Verify:** `test -f dot_local/bin/executable_vault-git-backup && ! grep -nE 'push[^|;]*(--force|--force-with-lease| -f( |$)|\+HEAD|\+refs)' dot_local/bin/executable_vault-git-backup && ! (grep -vE '^[[:space:]]*#' dot_local/bin/executable_vault-git-backup | grep -nE 'git[^|;]* (pull|rebase|merge|checkout|filter-repo|filter-branch)( |$)') && python3 scripts/test_vault_git_backup.py`
- **Fix:** retirer l'option ou la commande ; repartir de `reset --mixed origin/<branche>`.
- **Cible:** sprint 4.

## Dossier de travail jamais miroité ni sauvegardé
- **Owner:** constante `WORK_ONLY_DIRS="Varonis"` dans `dot_local/bin/executable_livesync-setup`, `dot_local/bin/executable_livesync` (`--daemon-exec`) et `dot_local/bin/executable_vault-git-backup` (spec §12, U16)
- **Preconditions:** sprint 0 (a)–(c) fait par Jérôme ; `varonis` reste réservé aux postes (U14).
- **Postconditions:** un chemin `Varonis/` dans un coffre en mode `daemon` ⇒ `livesync-setup --mode daemon` et `--daemon-exec` code 4 ; dans le coffre ou l'arbre d'`origin` ⇒ `vault-git-backup init`/`run` code 4.
- **Invariants:** même valeur de constante dans les trois scripts ; mode `cli` non concerné.
- **Verify:** `for f in livesync-setup livesync vault-git-backup; do grep -q 'WORK_ONLY_DIRS="Varonis"' dot_local/bin/executable_$f || exit 1; done && grep -q 'RestartPreventExitStatus=4' 'dot_local/share/livesync-cli/livesync-mirror@.service' && python3 scripts/test_livesync_daemon.py && python3 scripts/test_vault_git_backup.py`
- **Fix:** réaligner la constante ; sur l'hôte touché, retirer le dossier et la base locale, finir le sprint 0.
- **Cible:** sprint 4 (`livesync-setup` et `livesync` dès le sprint 3).

## Modes
- **Owner:** `dot_local/bin/executable_livesync-setup` (`cli`, `daemon`) ; `off` = coffre absent de `[data.livesync].vaults` (spec §12)
- **Preconditions:** les consommateurs (script chezmoi, `agent-host-setup`) ne passent que `cli` ou `daemon`.
- **Postconditions:** toute autre valeur de `--mode` ⇒ code 2.
- **Invariants:** exactement `off`, `cli`, `daemon` ; `daemon` jamais sur un poste.
- **Verify:** `grep -qw cli dot_local/bin/executable_livesync-setup && grep -qw daemon dot_local/bin/executable_livesync-setup && grep -q 'vaults' .chezmoi.toml.tmpl && python3 scripts/test_livesync_cli.py`
- **Fix:** réaligner les valeurs acceptées.
- **Cible:** sprint 5 (`livesync-setup` dès le sprint 2).

## Portabilité bash 3.2
- **Owner:** scripts bash LiveSync (`livesync`, `livesync-setup`, `livesync-uninstall`, `livesync-update` déployés sur macOS ; `vault-git-backup` aligné par cohérence)
- **Preconditions:** bash 3.2 d'origine sur Mac.
- **Postconditions:** les scripts tournent sans bash4-isme.
- **Invariants:** pas de `declare -A`, `mapfile`, `readarray`, `${x,,}`, `${x^^}`, `&>>`, `|&`, `[[ -v` ; ni `mv -T`, `sort -V`, `readlink -f` (bogues de la PR #90, spec §21).
- **Verify:** `for f in livesync livesync-setup livesync-uninstall livesync-update vault-git-backup; do test -f dot_local/bin/executable_$f || exit 1; done && ! grep -nE 'declare -A|mapfile|readarray|[$][{][A-Za-z_]+(,,|\^\^)[}]|&>>|[|]&|\[\[ -v|mv -T|sort -V|readlink -f' dot_local/bin/executable_livesync dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync-uninstall dot_local/bin/executable_livesync-update dot_local/bin/executable_vault-git-backup`
- **Fix:** remplacer par `tr`, boucles `while read`, redirections explicites.
- **Cible:** sprint 4 (`livesync-update` dès le sprint 1, scripts du sprint 2 dès le sprint 2).

## Tests câblés en CI
- **Owner:** `.github/workflows/validate.yml`
- **Preconditions:** chaque sprint crée son fichier de tests.
- **Postconditions:** la CI lance les 6 fichiers.
- **Invariants:** aucun test LiveSync hors CI.
- **Verify:** `for t in test_livesync_update test_livesync_settings test_livesync_cli test_livesync_daemon test_vault_git_backup test_livesync_chezmoi; do grep -q "scripts/$t" .github/workflows/validate.yml || exit 1; done`
- **Fix:** ajouter la ligne manquante à l'étape « Host tool scripts ».
- **Cible:** sprint 5 (`test_livesync_update` dès le sprint 1, `test_livesync_settings` et `test_livesync_cli` dès le sprint 2).
