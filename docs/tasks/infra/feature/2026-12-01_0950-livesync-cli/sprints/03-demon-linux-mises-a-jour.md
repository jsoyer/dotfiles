# Sprint 3: Mode démon Linux, mises à jour, agentsvc

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 3 of 5
- **Depends on:** Sprints 1, 2
- **Batch:** 3 (parallèle avec le sprint 4, aucun fichier commun)
- **Model:** sonnet
- **Estimated effort:** M

## Objective

Ajouter le mode `daemon` (Linux, unité utilisateur `livesync-mirror@<instance>.service`)
avec amorçage sûr d'un coffre vide, linger auto-activé quand c'est possible, les
gardes « dossier de travail `Varonis/` » et « dossier Syncthing », la garde « une seule instance LevelDB » dans
l'enveloppe, la mise à jour pilotée par `pin.env` avec retour arrière et alerte,
et la cible `agentsvc livesync`.

## File Boundaries

### Creates (new files)

- `dot_local/share/livesync-cli/livesync-mirror@.service` — modèle d'unité utilisateur, copié par `livesync-setup`
- `dot_local/share/livesync-cli/update-livesync-cli.service` — service oneshot de mise à jour
- `dot_local/share/livesync-cli/update-livesync-cli.timer` — minuterie hebdomadaire
- `dot_local/bin/executable_update-livesync-cli` — reconstruction au pin, test, bascule, rollback, alerte
- `scripts/test_livesync_daemon.py` — tests du mode démon, de la mise à jour et d'agentsvc

### Modifies (can touch)

- `dot_local/bin/executable_livesync-setup` — implémenter `--mode daemon` (remplace le refus temporaire du sprint 2), installation des unités, linger, amorçage
- `dot_local/bin/executable_livesync` — garde démon actif (code 3), `--pause-daemon`, `--daemon-exec`
- `dot_local/bin/executable_livesync-uninstall` — arrêt/désactivation/suppression des unités et de la minuterie
- `dot_local/bin/executable_agentsvc` — cible `livesync`
- `scripts/test_livesync_cli.py` — seulement le test du refus temporaire « `--mode daemon` ⇒ code 2 » du sprint 2, à remplacer par le comportement définitif

### Read-Only (reference but do NOT modify)

- `dot_local/share/livesync-cli/pin.env` — version épinglée (sprint 1)
- `scripts/test_t3_paseo.py` (`:446`), `scripts/test_happy_setup.py` (`:85`) — lisent `agentsvc` : ne pas casser
- `dot_local/bin/executable_agent-alert` — interface d'alerte (`agent-alert [--title T] [--priority high] "message"`)
- `dot_local/bin/executable_cursor-setup` — modèle linger (`:342-345`)
- `dot_local/bin/executable_agents-update` — modèle de rollback et d'alerte

### Shared Contracts (consume from prior sprints or PRD)

**Amont :** commande par défaut `daemon` = scan miroir puis synchro continue
(flux `_changes`, ou `--interval N` en sondage) ; sort proprement sur
SIGTERM. `mirror` ne propage pas les suppressions ; le démon, lui, les propage (surveillance
du dossier par chokidar).
`fetch --force --write-settings --vault <v>` (README amont : `--write-settings` écrit les
migrations de réglages dans le fichier passé à `--settings`, ici
`~/.config/livesync-cli/<instance>/settings.json`, **jamais** dans le coffre — à
vérifier au premier test réel : si un fichier de réglages apparaît dans le coffre,
retirer l'option et le consigner) remplace la base locale par l'état
distant et écrit les fichiers dans le coffre. « Use one CLI process at a time for
each database directory » (LevelDB exclusif). Unité amont : `Type=exec`,
`Restart=on-failure`, `RestartSec=10`, `TimeoutStartSec=300`,
`LimitNOFILE=65536`, `WantedBy=default.target`.

**Disposition (sprint 2) :** `~/.local/lib/livesync-cli/{releases/<release>,current,previous}`,
`releases/<release>/node-path`, `~/.config/livesync-cli/<instance>/{settings.json,instance.env}`
(`LIVESYNC_MODE`, `LIVESYNC_VAULT`, `LIVESYNC_DB`, `LIVESYNC_INTERVAL`),
`~/.local/state/livesync-cli/{opt-out,opt-out.d/<instance>,update.log,settings.lock,<instance>.lock,<instance>.alerted}`. Profils poste (jamais de
démon) : `mac-personal`, `mac-pro`, `fedora-desktop`, `fedora-atomic`, `toolbox`,
`ubuntu-desktop`, `arch-desktop`, `omarchy`. Codes `livesync-setup` : 0/1/2/4.

**Unité `livesync-mirror@.service`** (installée dans `~/.config/systemd/user/`) :
```
[Unit]
Description=Self-hosted LiveSync CLI daemon (%i)
After=network-online.target
Wants=network-online.target
[Service]
Type=exec
EnvironmentFile=%h/.config/livesync-cli/%i/instance.env
ExecStart=%h/.local/bin/livesync --instance %i --daemon-exec
Restart=on-failure
RestartSec=10
TimeoutStartSec=300
LimitNOFILE=65536
UMask=0077
NoNewPrivileges=yes
RestartPreventExitStatus=4
ExecStopPost=%h/.local/bin/livesync --instance %i --alert-on-exit
[Install]
WantedBy=default.target
```
`--daemon-exec` (réservé à l'unité, refusé si `$INVOCATION_ID` est vide) refuse
d'abord (code 4, message renvoyant au sprint 0, spec U16) si un dossier de
`WORK_ONLY_DIRS="Varonis"` existe sous `$LIVESYNC_VAULT` (`RestartPreventExitStatus=4`
évite la boucle ; `--alert-on-exit` alerte), puis lance
`exec "$node" index.cjs "$LIVESYNC_DB" --settings "$CFG/settings.json" --vault "$LIVESYNC_VAULT"
[--interval "$LIVESYNC_INTERVAL"] daemon` (`$CFG` = `~/.config/livesync-cli/<instance>`,
sprint 2 ; `$node` = chemin absolu lu dans `releases/<release>/node-path`, jamais
`node` du PATH), **après** avoir pris le verrou d'instance du
sprint 2 (`<instance>.lock`, attente ≤ 120 s puis code 3) et y avoir inscrit son PID :
`exec` conserve ce PID, donc le verrou reste valide toute la vie du démon et devient
orphelin (repris) dès que le processus meurt.

**Gardes du mode démon** (spec §12, code 4, avant toute écriture) : chemin
`$VAULT/<d>` pour chaque `d` de `WORK_ONLY_DIRS="Varonis"` (constante partagée avec
`vault-git-backup`, aucun nom d'hôte) ; `.stfolder` dans le coffre ou dans un parent
jusqu'à `$HOME` inclus (dossier Syncthing : deux synchroniseurs) ; *base existante*
avec *coffre vide* (spec §12 ; le premier scan propagerait des suppressions),
contrôlé aussi au démarrage de `--daemon-exec`.

**Linger** (spec §8) : `loginctl show-user "$USER" -p Linger` ; si `no` :
`loginctl enable-linger "$USER"` (sans sudo ; polkit l'autorise souvent pour soi,
et en root il réussit) puis `sudo -n loginctl enable-linger "$USER"` ; échec des
deux ⇒ l'unité est quand même activée, puis sortie **code 1** avec la ligne exacte
`sudo loginctl enable-linger <utilisateur>` et `agent-alert` (sans secret). En
root (CT) : même unité utilisateur (gestionnaire utilisateur de root), jamais
`--system`.

**`update-livesync-cli`** : `[--check] [--dry-run]` ; codes 0/1 ;
`update-livesync-cli.timer` : `OnCalendar=Sun 05:30`, `RandomizedDelaySec=30m`,
`Persistent=true`. Alerte : `agent-alert --title "livesync-cli <hôte>" --priority
high "<message sans secret>"` (sans `--category`, compatible avant/après migration
Telegram) ; absence d'`agent-alert` ⇒ message sur stderr seulement.

**agentsvc :** cible `livesync`, portée `--user` : `livesync-mirror@*.service`,
`update-livesync-cli.timer`, `vault-git-backup@.timer` (ce dernier peut être
absent : afficher `absent`).

**Fixtures de test :** toute valeur factice de secret (`couchDB_PASSWORD`, `passphrase`, `couchDB_USER`) commence par `TEST-` (ex. `"passphrase": "TEST-passphrase"`) — l'invariant « Aucun secret LiveSync dans le dépôt » s'appuie dessus.

### Consumed Invariants (from INVARIANTS.md)

- Pas de démon sur un poste
- Commandes destructrices bloquées
- Opt-out définitif
- Version épinglée
- Portabilité bash 3.2 (scripts communs avec macOS)

## Tasks

- [ ] `update-livesync-cli --refresh-lock` (manuel, jamais par la minuterie) : régénère `runtime/package.json` depuis l'amont au SHA de `pin.env` et `runtime/package-lock.json` par `npm install --package-lock-only --omit=dev`, met à jour `LIVESYNC_RUNTIME_PKG_SHA256`, n'installe rien ; le résultat est relu et committé avec le bump. Test : faux `npm` reçoit `--package-lock-only`, aucun `npm ci` lancé.
- [ ] Test d'abord (RED) dans `scripts/test_livesync_daemon.py` (même bac à sable que le sprint 2 : faux `systemctl`, `loginctl`, `sudo`, `node`, `npm`, `git`, `agent-alert` qui journalisent argv) ; puis implémentation.
- [ ] Modèles d'unité/minuterie dans `dot_local/share/livesync-cli/` (contenu exact du contrat). Test : clés présentes, `UMask=0077`, `NoNewPrivileges=yes`, pas de `--debug`, pas de secret.
- [ ] Gardes `Varonis/` et Syncthing (contrat ci-dessus) dans `livesync-setup --mode daemon` **avant** toute écriture et dans `--daemon-exec` au démarrage ; tests : `$VAULT/Varonis/x.md` ⇒ code 4, aucune unité installée ; `.stfolder` dans le coffre puis dans `$HOME` ⇒ code 4 ; `--daemon-exec` avec `Varonis/` ⇒ code 4 sans lancer Node ; base existante + coffre vide ⇒ code 4 (setup et `--daemon-exec`), sans `fetch` ; mode `cli` non concerné.
- [ ] `livesync-setup --mode daemon` (Linux seulement ; garde poste du sprint 2 conservée **avant** toute action, code 4) : remplacer le refus temporaire « sprint 3 » ; vault par défaut `~/vaults/<instance>` (0700) ; copie des modèles depuis `~/.local/share/livesync-cli/` vers `~/.config/systemd/user/` (pas de liens) ; `systemctl --user daemon-reload`.
- [ ] Amorçage sûr : si la base `LIVESYNC_DB` est une *base vide* (définition spec §12) **et** que le coffre est vide (aucune entrée hors `.git`) ⇒ `node index.cjs <db> --settings … --vault <v> fetch --force --write-settings` (appel direct, pas via `livesync`, **sous le verrou** `~/.local/state/livesync-cli/<instance>.lock` pris par `livesync-setup` autour du `fetch`, même règle d'attente/code 3 ; test) ; si la base est vide et le coffre **non vide** ⇒ code 4 « coffre non vide sans base : risque d'écraser des notes plus récentes ; vider le dossier ou utiliser un autre --vault » ; si c'est une *base existante* (§12) ⇒ jamais de fetch ; coffre vide ⇒ code 4 (garde ci-dessus), coffre non vide ⇒ activation. Après le `fetch`, garde `Varonis/` relancée : présent ⇒ code 4, aucune activation, message « base distante encore porteuse de `Varonis/` : supprimer le coffre et la base locale, terminer le sprint 0 » (test). Réglages absents ⇒ ni fetch ni activation, message, code 0 (`--check` montre `settings=missing`).
- [ ] Activation : linger selon le contrat (tests : `loginctl enable-linger` sans sudo réussit ⇒ pas de `sudo` appelé ; sans sudo échoue et `sudo -n` réussit ⇒ code 0 ; les deux échouent ⇒ unité quand même activée, code 1, stdout contient exactement `sudo loginctl enable-linger <utilisateur>`, une alerte ; `USER=root` ⇒ unité utilisateur, aucun `--system`) ; `systemctl --user enable --now livesync-mirror@<instance>.service` ; vérification `is-active` après 2 s (sinon code 1 avec `journalctl --user -u … -n 20` conseillé, sans l'afficher) ; installation de `update-livesync-cli.service/.timer` et `enable --now` du timer.
- [ ] `livesync --alert-on-exit` (réservé à l'unité, refusé si `$INVOCATION_ID` est vide) : si `$SERVICE_RESULT` ≠ `success`, appelle `agent-alert` (s'il est dans le PATH, sinon ligne dans `update.log`) avec instance + `$SERVICE_RESULT`/`$EXIT_STATUS` seulement (aucun réglage) ; au plus une alerte par 6 h et par instance (horodatage dans `~/.local/state/livesync-cli/<instance>.alerted`) ; toujours code 0. Tests : succès ⇒ pas d'alerte ; échec ⇒ une alerte ; deux échecs rapprochés ⇒ une seule.
- [ ] Concurrence LevelDB : test où un faux démon (`--daemon-exec` avec `INVOCATION_ID` posé et faux `node` qui dort) détient le verrou ⇒ `livesync cat` sans démon actif selon `systemctl` attend puis code 3 (`LIVESYNC_LOCK_WAIT=1`) ; `--pause-daemon` n'exécute la commande qu'après libération du verrou ; verrou d'un PID mort repris.
- [ ] `--check` : `unit=active|inactive|absent` pour l'instance, `linger=yes|no`, `update_timer=active|absent`.
- [ ] Dans `scripts/test_livesync_cli.py`, remplacer **uniquement** le test du refus temporaire (« `--mode daemon` hors poste ⇒ code 2 ») par une assertion du comportement définitif (garde poste toujours code 4) ; aucun autre test du sprint 2 n'est modifié ni supprimé.
- [ ] `livesync` : pour les commandes base (`sync`, `ls`, `cat`, `cat-rev`, `put`, `push`, `pull`, `pull-rev`, `info`, `rm`, `resolve`, `mirror`), si `systemctl --user is-active livesync-mirror@<instance>.service` ⇒ code 3 « démon actif : utiliser les fichiers de <vault> ou --pause-daemon » ; `--pause-daemon` : `stop`, attente de la libération du verrou d'instance (≤ 120 s), prise du verrou, `trap` qui libère le verrou puis `start` à la sortie (y compris erreur/INT/TERM), exécution sans `exec`, code retour de la commande préservé ; refusé (code 2) quand l'unité n'existe pas.
- [ ] `update-livesync-cli` (Linux ; bash 3.2-compatible) : lit `pin.env` ; si `current` = `releases/$LIVESYNC_RELEASE` (clé tag + commit, spec §12 ; un changement de commit seul n'est donc jamais « à jour ») et `--check`/test OK ⇒ code 0 « à jour » ; sinon lance `livesync-setup --mode <mode de chaque instance> --instance <n>` en mode « reconstruire seulement » (`LIVESYNC_SETUP_BUILD_ONLY=1`) (une seule construction pour toutes les instances) puis redémarre chaque `livesync-mirror@*.service` active ; si une unité ne reste pas active 10 s après ⇒ `current` remis sur `previous`, redémarrage, alerte, code 1. Respecte l'opt-out (marqueur d'hôte ⇒ code 0 silencieux ; marqueur `opt-out.d/<instance>` ⇒ cette instance n'est ni reconstruite ni redémarrée). Journal `~/.local/state/livesync-cli/update.log` : horodatage, ancienne/nouvelle version, résultat, jamais de secret. `--dry-run` n'écrit rien.
- [ ] `livesync-setup` accepte `LIVESYNC_SETUP_BUILD_ONLY=1` (construction + bascule, sans toucher aux instances/unités) — test.
- [ ] `livesync-uninstall` : `systemctl --user disable --now livesync-mirror@<inst>.service` (ou toutes avec `--all`) ; `update-livesync-cli.timer` et suppression des fichiers d'unité copiés **seulement** avec `--all` ou si N est la dernière instance (même prédicat que le sprint 2 : aucun `instance.env` d'une instance m ≠ N ; test : `--instance noxys` laisse `livesync-mirror@jsoyer` actif) ; `daemon-reload` ; marqueur d'opt-out (sprint 2) ; ne touche pas `vault-git-backup@.timer` (le sprint 4 a son propre `--uninstall-timer`) mais l'affiche s'il est présent.
- [ ] `agentsvc` : ajouter `livesync` à l'en-tête, à la liste des cibles (`:25`, `:38-39`), `status` (lignes par unité trouvée, `absent` sinon), `update` → `update-livesync-cli`, `restart` → `systemctl --user restart 'livesync-mirror@*.service'`, `logs` → `journalctl --user -u 'livesync-mirror@*' -f`. Vérifier que `scripts/test_t3_paseo.py` et `scripts/test_happy_setup.py` restent verts.
- [ ] Aucun appel à `rebuild` dans aucun script ; `fetch` **appelé** seulement dans le chemin d'amorçage de `livesync-setup` (test par recherche de texte limitée aux appels, motif `fetch --force`, qui ne doit apparaître que dans `livesync-setup` ; la liste d'interdits de l'enveloppe, qui nomme `fetch`, n'est pas un appel).

## Acceptance Criteria

- [ ] `python3 scripts/test_livesync_daemon.py` passe (amorçage coffre vide, refus coffre non vide, garde poste, gardes `Varonis/` et Syncthing, unité, linger (trois issues), garde LevelDB, `--pause-daemon` qui redémarre même en erreur, update OK, update KO ⇒ rollback + alerte, opt-out, agentsvc).
- [ ] `python3 scripts/test_livesync_cli.py`, `python3 scripts/test_t3_paseo.py`, `python3 scripts/test_happy_setup.py` restent verts.
- [ ] `grep -c 'rebuild' dot_local/bin/executable_livesync-setup dot_local/bin/executable_update-livesync-cli` ne montre que des lignes de refus/commentaires (test dédié).
- [ ] Aucune valeur de réglage dans argv des faux binaires ni dans `update.log`.
- [ ] Jamais deux processus Node sur la même base : démon et commandes base partagent le verrou d'instance (test).
- [ ] La ligne `exec` du démon utilise le chemin absolu de `node-path` (test : aucun `exec node ` nu dans `livesync`).
- [ ] Après l'amorçage (`fetch --write-settings`, faux binaire qui réécrit le fichier `--settings`) : `settings.json` reste en 0600 (re-`chmod` si besoin) et aucun fichier de réglages n'apparaît dans le coffre (test).
- [ ] Deux instances (`noxys`, `jsoyer`) sur un même hôte : deux unités `livesync-mirror@noxys`/`@jsoyer`, deux bases, deux verrous ; l'arrêt de l'une ne touche pas l'autre ; une mise à jour ne construit qu'une fois et redémarre les deux (test).
- [ ] Arrêt en échec du démon ⇒ une alerte `agent-alert` (limitée à 1 / 6 h / instance), testée.

## Verification

- [ ] `python3 scripts/test_livesync_daemon.py`
- [ ] `python3 scripts/test_livesync_cli.py && python3 scripts/test_t3_paseo.py && python3 scripts/test_happy_setup.py`
- [ ] `bash -n dot_local/bin/executable_update-livesync-cli dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync dot_local/bin/executable_livesync-uninstall dot_local/bin/executable_agentsvc`
- [ ] `systemd-analyze --user verify` sur les modèles si disponible (sinon noter BLOCKED)

## Agent Notes

_(rempli par le sprint-executor)_
