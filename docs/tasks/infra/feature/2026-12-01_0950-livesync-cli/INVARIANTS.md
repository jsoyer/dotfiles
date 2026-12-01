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
- **Postconditions:** la construction refuse un `HEAD` amont différent de `LIVESYNC_COMMIT`.
- **Invariants:** tag `*-cli` + SHA de 40 hex ; `NODE_MIN` ≥ 22.22.0.
- **Verify:** `f=dot_local/share/livesync-cli/pin.env; grep -qE '^LIVESYNC_TAG=[0-9.]+-cli$' $f && grep -qE '^LIVESYNC_COMMIT=[0-9a-f]{40}$' $f && grep -qE '^NODE_MIN=22[.](2[2-9]|[3-9][0-9])[.][0-9]+$' $f`
- **Fix:** remettre le couple tag/SHA lu sur `gh api repos/vrtmrz/obsidian-livesync/tags`.
- **Cible:** sprint 1.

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
- **Cible:** sprint 4 (garde d'exécution dès le sprint 1).

## Aucun nom d'hôte codé ; hôte interdit
- **Owner:** données chezmoi `[data.livesync]` (`deny`, `vaults`) et marqueur `~/.config/livesync-cli/deny` (lu par `dot_local/bin/executable_livesync-setup`, posé par `.chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl`)
- **Preconditions:** ce qui distingue un hôte (coffres, miroir, sauvegarde, interdiction) est une donnée par hôte ou un argument (`agent-host-setup --livesync`), jamais une liste dans un script ou une unité ; le profil `mac-pro` est exclu par nom de **profil**.
- **Postconditions:** marqueur `deny` présent ⇒ `livesync-setup` sort en code 4, même avec `--force` ; `deny = true` ⇒ le rendu chezmoi pose le marqueur et n'appelle pas `livesync-setup`.
- **Invariants:** aucun nom d'hôte du parc dans les scripts et unités LiveSync ; changer d'hébergement (VPS, arrêt de Proxmox) ne demande aucune modification de code.
- **Verify:** `grep -q 'livesync-cli/deny' dot_local/bin/executable_livesync-setup && grep -q 'livesync-cli/deny' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && for f in livesync livesync-setup livesync-settings livesync-uninstall update-livesync-cli vault-git-backup; do test -f dot_local/bin/executable_$f || exit 1; done && ls dot_local/share/livesync-cli/*.service dot_local/share/livesync-cli/*.timer >/dev/null && ! grep -nE 'penelope|looping|diabolo|satanas|gha-runner|vps-noxys-ovh|fedora-pve|noxysdevbot|vmi3622893|bbh-network' dot_local/bin/executable_livesync dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync-settings dot_local/bin/executable_livesync-uninstall dot_local/bin/executable_update-livesync-cli dot_local/bin/executable_vault-git-backup dot_local/share/livesync-cli/*.service dot_local/share/livesync-cli/*.timer .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && python3 scripts/test_livesync_cli.py && LIVESYNC_REQUIRE_CHEZMOI=1 python3 scripts/test_livesync_chezmoi.py`
- **Fix:** remplacer la liste codée par une donnée chezmoi ; sur un hôte touché à tort, `livesync-uninstall --all --purge --yes` et régénérer le mot de passe CouchDB du coffre (spec §10, Rotation).
- **Cible:** sprint 4 (marqueur lu par `livesync-setup` dès le sprint 1).

## Opt-out définitif
- **Owner:** `dot_local/bin/executable_livesync-uninstall`
- **Preconditions:** tout chemin d'installation automatique (script chezmoi, `update-livesync-cli`, `vault-git-backup run`) teste le marqueur d'hôte `~/.local/state/livesync-cli/opt-out` et celui du coffre `opt-out.d/<instance>`.
- **Postconditions:** marqueur de coffre présent ⇒ aucune réinstallation de ce coffre sans `livesync-setup --force --instance N` manuel ; marqueur d'hôte présent ⇒ aucune réinstallation sans `livesync-setup --clear-host-opt-out` manuel (jamais retiré par `--force --instance`).
- **Invariants:** le script chezmoi n'appelle jamais `--force` ni `--clear-host-opt-out`.
- **Verify:** `grep -q 'livesync-cli/opt-out' dot_local/bin/executable_livesync-uninstall && grep -q 'opt-out.d' dot_local/bin/executable_livesync-uninstall && grep -q 'opt-out' dot_local/bin/executable_livesync-setup && grep -q 'opt-out.d' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && grep -q 'opt-out' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && ! grep -q -- '--force' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && ! grep -q -- '--clear-host-opt-out' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl && grep -q -- '--clear-host-opt-out' dot_local/bin/executable_livesync-setup && python3 scripts/test_livesync_cli.py`
- **Fix:** ajouter le test du marqueur avant toute action ; retirer `--force` du chemin automatique.
- **Cible:** sprint 4 (désinstallation et setup dès le sprint 1).

## Commandes destructrices bloquées
- **Owner:** `dot_local/bin/executable_livesync`
- **Preconditions:** les agents passent par `livesync`, pas par `node …/index.cjs`.
- **Postconditions:** `rebuild`, `fetch`, `init-settings`, `setup`, `remote-*`, `p2p-host` ⇒ code 2 ; commandes base avec démon actif ⇒ code 3 ; en mode `cli`, `mirror` ⇒ code 4 et `put`/`rm`/`resolve` hors `LIVESYNC_WRITE_PREFIXES` ⇒ code 2 ; démon et commandes base partagent le verrou d'instance (jamais deux Node sur une base).
- **Invariants:** aucun de nos scripts n'appelle `rebuild` ; `fetch` n'apparaît que dans l'amorçage de `livesync-setup` (coffre vide).
- **Verify:** `grep -qw rebuild dot_local/bin/executable_livesync && grep -q LIVESYNC_WRITE_PREFIXES dot_local/bin/executable_livesync && grep -q '\.lock' dot_local/bin/executable_livesync && python3 scripts/test_livesync_cli.py && python3 scripts/test_livesync_daemon.py`
- **Fix:** remettre la commande dans la liste d'interdits ; retirer l'appel destructeur.
- **Cible:** sprint 2.

## Pas de push forcé
- **Owner:** `dot_local/bin/executable_vault-git-backup`
- **Preconditions:** un seul hôte pousse chaque coffre (donnée `backup = true` sur l'entrée du coffre, `backup.env`).
- **Postconditions:** conflit ⇒ `rebase --abort`, alerte, aucun push.
- **Invariants:** aucune option de forçage sur `git push`.
- **Verify:** `test -f dot_local/bin/executable_vault-git-backup && ! grep -nE 'push[^|;]*(--force|--force-with-lease| -f( |$)|\+HEAD|\+refs)' dot_local/bin/executable_vault-git-backup && python3 scripts/test_vault_git_backup.py`
- **Fix:** retirer l'option ; résoudre le conflit à la main sur l'hôte de sauvegarde.
- **Cible:** sprint 3.

## Modes
- **Owner:** `dot_local/bin/executable_livesync-setup` (`cli`, `daemon`) ; `off` = coffre absent de `[data.livesync].vaults` (spec §12)
- **Preconditions:** les consommateurs (script chezmoi, `agent-host-setup`, `update-livesync-cli`) ne passent que `cli` ou `daemon`.
- **Postconditions:** toute autre valeur de `--mode` ⇒ code 2.
- **Invariants:** exactement `off`, `cli`, `daemon` ; `daemon` jamais sur un poste.
- **Verify:** `grep -qw cli dot_local/bin/executable_livesync-setup && grep -qw daemon dot_local/bin/executable_livesync-setup && grep -q 'vaults' .chezmoi.toml.tmpl && python3 scripts/test_livesync_cli.py`
- **Fix:** réaligner les valeurs acceptées.
- **Cible:** sprint 4 (`livesync-setup` dès le sprint 1).

## Portabilité bash 3.2
- **Owner:** scripts bash LiveSync (`livesync`, `livesync-setup`, `livesync-uninstall` déployés sur macOS ; `update-livesync-cli`, `vault-git-backup` alignés par cohérence)
- **Preconditions:** bash 3.2 d'origine sur Mac.
- **Postconditions:** les scripts tournent sans bash4-isme.
- **Invariants:** pas de `declare -A`, `mapfile`, `readarray`, `${x,,}`, `${x^^}`, `&>>`.
- **Verify:** `for f in livesync livesync-setup livesync-uninstall update-livesync-cli vault-git-backup; do test -f dot_local/bin/executable_$f || exit 1; done && ! grep -nE 'declare -A|mapfile|readarray|[$][{][A-Za-z_]+(,,|\^\^)[}]|&>>' dot_local/bin/executable_livesync dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync-uninstall dot_local/bin/executable_update-livesync-cli dot_local/bin/executable_vault-git-backup`
- **Fix:** remplacer par `tr`, boucles `while read`, redirections explicites.
- **Cible:** sprint 3 (scripts du sprint 1 dès le sprint 1).

## Tests câblés en CI
- **Owner:** `.github/workflows/validate.yml`
- **Preconditions:** chaque sprint crée son fichier de tests.
- **Postconditions:** la CI lance les 4 fichiers.
- **Invariants:** aucun test LiveSync hors CI.
- **Verify:** `for t in test_livesync_cli test_livesync_daemon test_vault_git_backup test_livesync_chezmoi; do grep -q "scripts/$t" .github/workflows/validate.yml || exit 1; done`
- **Fix:** ajouter la ligne manquante à l'étape « Host tool scripts ».
- **Cible:** sprint 4 (`test_livesync_cli` dès le sprint 1).
