# Sprint 3: Mode démon Linux et agentsvc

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
l'enveloppe, et la cible `agentsvc livesync`. La mise à jour (bump, redémarrage des
unités, retour arrière, alerte) appartient à `livesync-update` (sprint 1, D15/D16) :
ce sprint ne crée **ni** `update-livesync-cli` **ni** minuterie de mise à jour.

## File Boundaries

### Creates (new files)

- `dot_local/share/livesync-cli/livesync-mirror@.service` — modèle d'unité utilisateur, copié par `livesync-setup`
- `scripts/test_livesync_daemon.py` — tests du mode démon et d'agentsvc

### Modifies (can touch)

- `dot_local/bin/executable_livesync-setup` — implémenter `--mode daemon` (remplace le refus temporaire du sprint 2), installation des unités, linger, amorçage
- `dot_local/bin/executable_livesync` — garde démon actif (code 3), `--pause-daemon`, `--daemon-exec`
- `dot_local/bin/executable_livesync-uninstall` — arrêt/désactivation/suppression des unités
- `dot_local/bin/executable_agentsvc` — cible `livesync`
- `scripts/test_livesync_cli.py` — seulement le test du refus temporaire « `--mode daemon` ⇒ code 2 » du sprint 2, à remplacer par le comportement définitif

### Read-Only (reference but do NOT modify)

- `dot_local/share/livesync-cli/pin.env`, `dot_local/bin/executable_livesync-update` — version épinglée et charge utile (sprint 1 ; redémarre déjà les unités `livesync-mirror@*` actives après un bump et revient en arrière si l'une ne reste pas active)
- `scripts/test_t3_paseo.py` (`:446`), `scripts/test_happy_setup.py` (`:85`) — lisent `agentsvc` : ne pas casser
- `dot_local/bin/executable_agent-alert` — interface d'alerte (`agent-alert [--title T] [--priority high] "message"`)
- `dot_local/bin/executable_cursor-setup` — modèle linger (`:342-345`)
- `dot_local/bin/executable_agents-update` — crochet `ExecStopPost` de `livesync-update` (sprint 1), lu pour la ligne `--check` `update_hook=`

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

**Disposition (sprints 1 et 2) :** `~/.local/lib/livesync-cli/{releases/<release>,current,previous}`,
`current/node-path`, `~/.config/livesync-cli/<instance>/{settings.json,instance.env}`
(`LIVESYNC_MODE`, `LIVESYNC_VAULT`, `LIVESYNC_DB`, `LIVESYNC_INTERVAL`),
`~/.local/state/livesync-cli/{opt-out,opt-out.d/<instance>,settings.lock,<instance>.lock,<instance>.alerted}` ; récepteur (sprint 1, U21) : `~/.local/share/livesync-cli/incoming/`, unités `livesync-incoming.path`/`.service`. Profils poste (jamais de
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

**Mises à jour (sprint 1, lecture seule) :** déclencheurs = script chezmoi (sprint 5),
crochet `ExecStopPost=-/usr/local/bin/livesync-update` d'`agents-update` là où sa
minuterie existe, ou à la main (spec D16). Alerte du démon : `agent-alert --title
"livesync-cli <hôte>" --priority high "<message sans secret>"` (sans `--category`) ;
absence d'`agent-alert` ⇒ ligne dans `~/.local/state/livesync-cli/<instance>.log`.

**agentsvc :** cible `livesync`, portée `--user` : `livesync-mirror@*.service`,
`vault-git-backup@*.timer` (peut être absent : afficher `absent`) ; `update` →
`livesync-update`.

**Fixtures de test :** toute valeur factice de secret (`couchDB_PASSWORD`, `passphrase`, `couchDB_USER`) commence par `TEST-` (ex. `"passphrase": "TEST-passphrase"`) — l'invariant « Aucun secret LiveSync dans le dépôt » s'appuie dessus.

### Consumed Invariants (from INVARIANTS.md)

- Pas de démon sur un poste
- Commandes destructrices bloquées
- Opt-out définitif
- Version épinglée
- Charge utile : un seul propriétaire, un seul chemin
- Portabilité bash 3.2 (scripts communs avec macOS)

## Tasks

- [x] Test d'abord (RED) dans `scripts/test_livesync_daemon.py` (même bac à sable que le sprint 2 : faux `systemctl`, `loginctl`, `sudo`, `node`, `livesync-update`, `agent-alert` qui journalisent argv) ; puis implémentation.
- [x] Modèle d'unité `livesync-mirror@.service` dans `dot_local/share/livesync-cli/` (contenu exact du contrat). Test : clés présentes, `UMask=0077`, `NoNewPrivileges=yes`, pas de `--debug`, pas de secret.
- [x] Gardes `Varonis/` et Syncthing (contrat ci-dessus) dans `livesync-setup --mode daemon` **avant** toute écriture et dans `--daemon-exec` au démarrage ; tests : `$VAULT/Varonis/x.md` ⇒ code 4, aucune unité installée ; `.stfolder` dans le coffre puis dans `$HOME` ⇒ code 4 ; `--daemon-exec` avec `Varonis/` ⇒ code 4 sans lancer Node ; base existante + coffre vide ⇒ code 4 (setup et `--daemon-exec`), sans `fetch` ; mode `cli` non concerné.
- [x] `livesync-setup --mode daemon` (Linux seulement ; garde poste du sprint 2 conservée **avant** toute action, code 4) : remplacer le refus temporaire « sprint 3 » ; vault par défaut `~/vaults/<instance>` (0700) ; copie des modèles depuis `~/.local/share/livesync-cli/` vers `~/.config/systemd/user/` (pas de liens) ; `systemctl --user daemon-reload`.
- [x] Amorçage sûr : si la base `LIVESYNC_DB` est une *base vide* (définition spec §12) **et** que le coffre est vide (aucune entrée hors `.git`) ⇒ `node index.cjs <db> --settings … --vault <v> fetch --force --write-settings` (appel direct, pas via `livesync`, **sous le verrou** `~/.local/state/livesync-cli/<instance>.lock` pris par `livesync-setup` autour du `fetch`, même règle d'attente/code 3 ; test) ; si la base est vide et le coffre **non vide** ⇒ code 4 « coffre non vide sans base : risque d'écraser des notes plus récentes ; vider le dossier ou utiliser un autre --vault » ; si c'est une *base existante* (§12) ⇒ jamais de fetch ; coffre vide ⇒ code 4 (garde ci-dessus), coffre non vide ⇒ activation. Après le `fetch`, garde `Varonis/` relancée : présent ⇒ code 4, aucune activation, message « base distante encore porteuse de `Varonis/` : supprimer le coffre et la base locale, terminer le sprint 0 » (test). Réglages absents ⇒ ni fetch ni activation, message, code 0 (`--check` montre `settings=missing`).
- [x] Activation : linger selon le contrat (tests : `loginctl enable-linger` sans sudo réussit ⇒ pas de `sudo` appelé ; sans sudo échoue et `sudo -n` réussit ⇒ code 0 ; les deux échouent ⇒ unité quand même activée, code 1, stdout contient exactement `sudo loginctl enable-linger <utilisateur>`, une alerte ; `USER=root` ⇒ unité utilisateur, aucun `--system`) ; `systemctl --user enable --now livesync-mirror@<instance>.service` ; vérification `is-active` après 2 s (sinon code 1 avec `journalctl --user -u … -n 20` conseillé, sans l'afficher) ; aucune minuterie de mise à jour installée (test : aucun fichier `*update*` sous `~/.config/systemd/user/`).
- [x] `livesync --alert-on-exit` (réservé à l'unité, refusé si `$INVOCATION_ID` est vide) : si `$SERVICE_RESULT` ≠ `success`, appelle `agent-alert` (s'il est dans le PATH, sinon ligne dans `<instance>.log`) avec instance + `$SERVICE_RESULT`/`$EXIT_STATUS` seulement (aucun réglage) ; au plus une alerte par 6 h et par instance (horodatage dans `~/.local/state/livesync-cli/<instance>.alerted`) ; toujours code 0. Tests : succès ⇒ pas d'alerte ; échec ⇒ une alerte ; deux échecs rapprochés ⇒ une seule.
- [x] Concurrence LevelDB : test où un faux démon (`--daemon-exec` avec `INVOCATION_ID` posé et faux `node` qui dort) détient le verrou ⇒ `livesync cat` sans démon actif selon `systemctl` attend puis code 3 (`LIVESYNC_LOCK_WAIT=1`) ; `--pause-daemon` n'exécute la commande qu'après libération du verrou ; verrou d'un PID mort repris.
- [x] `--check` : `unit=active|inactive|absent` pour l'instance, `linger=yes|no`, `update_hook=yes|no` (informatif : `ExecStopPost=-/usr/local/bin/livesync-update` présent dans `/etc/systemd/system/agents-update.service` ; n'entre pas dans « vert », spec §12).
- [x] Dans `scripts/test_livesync_cli.py`, remplacer **uniquement** le test du refus temporaire (« `--mode daemon` hors poste ⇒ code 2 ») par une assertion du comportement définitif (garde poste toujours code 4) ; aucun autre test du sprint 2 n'est modifié ni supprimé.
- [x] `livesync` : pour les commandes base (`sync`, `ls`, `cat`, `cat-rev`, `put`, `push`, `pull`, `pull-rev`, `info`, `rm`, `resolve`, `mirror`), si `systemctl --user is-active livesync-mirror@<instance>.service` ⇒ code 3 « démon actif : utiliser les fichiers de <vault> ou --pause-daemon » ; `--pause-daemon` : `stop`, attente de la libération du verrou d'instance (≤ 120 s), prise du verrou, `trap` qui libère le verrou puis `start` à la sortie (y compris erreur/INT/TERM), exécution sans `exec`, code retour de la commande préservé ; refusé (code 2) quand l'unité n'existe pas.
- [x] Intégration avec `livesync-update` (sprint 1, lecture seule) : test de bout en bout dans le bac à sable avec le **vrai** `livesync-update` et de faux `git`/`npm`/`node`/`systemctl` : deux unités `livesync-mirror@noxys`/`@jsoyer` actives, `pin.env` changé ⇒ une seule construction, deux redémarrages ; faux `systemctl` qui rend `@jsoyer` inactive ⇒ `current` remis sur `previous`, une alerte.
- [x] `livesync-uninstall` : `systemctl --user disable --now livesync-mirror@<inst>.service` (ou toutes avec `--all`) ; suppression du modèle d'unité copié **seulement** avec `--all` ou si N est la dernière instance (même prédicat que le sprint 2 : aucun `instance.env` d'une instance m ≠ N ; test : `--instance noxys` laisse `livesync-mirror@jsoyer` actif) ; avec `--all` seulement : `systemctl --user disable --now livesync-incoming.path` et suppression de `livesync-incoming.path`/`.service` copiés et de `~/.local/share/livesync-cli/incoming/` (récepteur, U21 ; test) ; `daemon-reload` ; marqueur d'opt-out (sprint 2) ; ne touche pas `vault-git-backup@.timer` (le sprint 4 a son propre `--uninstall-timer`) mais l'affiche s'il est présent.
- [x] `agentsvc` : ajouter `livesync` à l'en-tête, à la liste des cibles (`:25`, `:38-39`), `status` (lignes par unité trouvée, `absent` sinon), `update` → `livesync-update`, `restart` → `systemctl --user restart 'livesync-mirror@*.service'`, `logs` → `journalctl --user -u 'livesync-mirror@*' -f`. Vérifier que `scripts/test_t3_paseo.py` et `scripts/test_happy_setup.py` restent verts.
- [x] Aucun appel à `rebuild` dans aucun script ; `fetch` **appelé** seulement dans le chemin d'amorçage de `livesync-setup` (test par recherche de texte limitée aux appels, motif `fetch --force`, qui ne doit apparaître que dans `livesync-setup` ; la liste d'interdits de l'enveloppe, qui nomme `fetch`, n'est pas un appel).

## Acceptance Criteria

- [x] `python3 scripts/test_livesync_daemon.py` passe (amorçage coffre vide, refus coffre non vide, garde poste, gardes `Varonis/` et Syncthing, unité, linger (trois issues), garde LevelDB, `--pause-daemon` qui redémarre même en erreur, bump via `livesync-update` OK, KO ⇒ rollback + alerte, opt-out, agentsvc).
- [x] `python3 scripts/test_livesync_cli.py`, `python3 scripts/test_t3_paseo.py`, `python3 scripts/test_happy_setup.py` restent verts.
- [x] `grep -c 'rebuild' dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync-update` ne montre que des lignes de refus/commentaires (test dédié).
- [x] Aucune valeur de réglage dans argv des faux binaires ni dans les journaux `~/.local/state/livesync-cli/*.log`.
- [x] Jamais deux processus Node sur la même base : démon et commandes base partagent le verrou d'instance (test).
- [x] La ligne `exec` du démon utilise le chemin absolu de `node-path` (test : aucun `exec node ` nu dans `livesync`).
- [x] Après l'amorçage (`fetch --write-settings`, faux binaire qui réécrit le fichier `--settings`) : `settings.json` reste en 0600 (re-`chmod` si besoin) et aucun fichier de réglages n'apparaît dans le coffre (test).
- [x] Deux instances (`noxys`, `jsoyer`) sur un même hôte : deux unités `livesync-mirror@noxys`/`@jsoyer`, deux bases, deux verrous ; l'arrêt de l'une ne touche pas l'autre ; un bump par `livesync-update` ne construit qu'une fois et redémarre les deux (test).
- [x] Arrêt en échec du démon ⇒ une alerte `agent-alert` (limitée à 1 / 6 h / instance), testée.

## Verification

- [x] `python3 scripts/test_livesync_daemon.py`
- [x] `python3 scripts/test_livesync_cli.py && python3 scripts/test_livesync_update.py && python3 scripts/test_t3_paseo.py && python3 scripts/test_happy_setup.py` (NB : `scripts/test_happy_setup.py` n existe plus, Happy retiré le 2026-12-02 ; les trois autres sont verts)
- [x] `bash -n dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync dot_local/bin/executable_livesync-uninstall dot_local/bin/executable_agentsvc`
- [x] `systemd-analyze --user verify` sur les modèles si disponible (sinon noter BLOCKED)

## Agent Notes

**Décisions**
- `--daemon-exec` / `--alert-on-exit` : refusés (code 2) si `$INVOCATION_ID` est vide, sans commande ni autre mode. `--daemon-exec` exige `LIVESYNC_MODE=daemon` (sinon 4), vérifie aussi `.stfolder` (en plus de `Varonis/` et « base existante + coffre vide »), puis prend le verrou et `exec "$NODE"` (chemin absolu de `current/node-path`). Les fonctions de verrou ont été remontées avant la politique de commandes pour que le dispatch des modes réservés à l'unité les trouve.
- `--pause-daemon` : l'unité n'est relancée (`start`) que si elle était active avant (un arrêt volontaire n'est pas défait). « Unité inexistante » = instance pas en mode `daemon` ⇒ code 2. Sans `systemctl` (macOS, hôte sans systemd) l'option reste sans effet, ce qui garde intact le test S2 `test_pause_daemon_is_accepted_and_inert`. Le garde « démon actif ⇒ code 3 » ne s'applique qu'aux instances `daemon` (pas d'appel systemctl sur un hôte `cli`).
- `livesync-setup --mode daemon` sans `systemctl` ou hors Linux ⇒ code 2 (après les gardes poste, code 4). Cela garde aussi le test S2 `FAKE_PROFILE=debian ⇒ 2` inchangé. Seul le test « refus temporaire sprint 3 » de `test_livesync_cli.py` a été remplacé.
- Réglages absents : l'instance (`instance.env`) est écrite, mais ni `fetch`, ni copie d'unité, ni activation (code 0, relancer le setup après le rendu des réglages).
- Après un `fetch` dont la base distante est vide (coffre vide, base non vide) : code 4, pas d'activation (même garde que `--daemon-exec`).
- `--check` imprime `linger=` et `update_hook=` dans la partie globale (informatifs). Variables d'environnement de test documentées dans l'en-tête de `livesync-setup` : `LIVESYNC_ACTIVATE_WAIT` (2 s par défaut avant `is-active`), `LIVESYNC_AGENTS_UPDATE_UNIT`.
- `livesync-uninstall` : `stop` (existant, test S2 conservé) puis `disable --now` ; modèle d'unité supprimé quand `REMOVE_LIB=1` (même prédicat que la charge utile) ; récepteur (`livesync-incoming.*`, `incoming/`) seulement avec `--all` ; timers `vault-git-backup@*` listés, jamais touchés.
- `agentsvc` : instances listées par `list-units --all` plus les liens `*.wants` (une unité arrêtée mais activée reste visible) ; `update all` appelle aussi `livesync-update`.

**Hypothèses**
- 🟡 `fetch --write-settings` n'écrit pas dans le coffre (README amont) : à vérifier au premier vrai amorçage ; le test n'exerce que le faux binaire, `settings.json` est re-`chmod 600` après le `fetch`.
- 🟡 La sortie `stdout` du `fetch` est jetée (aucun réglage dans un journal) ; `stderr` passe.
- 🟢 `systemd-analyze --user verify` sur le modèle : code 0, aucun avertissement.

**Problèmes / hors périmètre**
- `scripts/test_happy_setup.py` (Verification + AC) n'existe plus (Happy retiré le 2026-12-02) : non exécutable ; `test_t3_paseo.py` (32 tests) reste vert.
- Aucun fichier hors périmètre modifié. `validate.yml` non touché (sprint 5) ; l'invariant « Dossier de travail » exige aussi `vault-git-backup` (sprint 4).
- Non traité : repasser une instance de `daemon` à `cli` ne désactive pas l'unité (le démon se refuse alors en code 4 au redémarrage).

### Review fix round 1 (orchestrator review, batch 3)
Code review (sonnet, diff-only): NEEDS CHANGES, no BLOCKING. Fixed by a sprint-executor (tests first, 8 red before the fix); the harness then refused its compound verification command (worktree scoping), so the orchestrator ran the checks and committed.
1. HIGH, setup bootstrap lock without `$STATE`: `acquire_lock` now creates `$STATE` (0700). The test did not reproduce (setup already creates `$STATE` earlier); kept as defence in depth.
2. MEDIUM: "DB empty AND vault empty" re-checked after the instance lock is taken; otherwise code 4, no fetch.
3. MEDIUM: failed fetch removes the DB directory only when it did not exist before this run (`DB_PREEXISTED`), else prints the exact `rm -rf '<db>'` instruction; exit 1.
4. MEDIUM: `unit_owned` (`systemctl --user show -p ActiveState --value`: active, activating, reloading; falls back to `is-active`) is used for the code-3 refusal and `--pause-daemon`, which covers the `activating (auto-restart)` window.
5. LOW: `abort_fetch` does `kill -TERM`, `wait`, then releases the lock.
6. LOW: `--alert-on-exit` runs before the instance.env requirement and always exits 0.
7. LOW: `livesync-uninstall` sets `XDG_RUNTIME_DIR` when missing and warns when `disable --now` fails.
Test harness: fake `node` now writes the fake DB to `$2` (the DB path), not `$1` (`index.cjs`), so `FAKE_FETCH_DB` really populates the DB; fake `systemctl` supports `show -p ActiveState` and a forced disable failure. Orchestrator: SC2015 in `acquire_lock` fixed.
Left open (LOW, not fixed) [StartLimit part fixed 2026-12-05, D25: `StartLimitIntervalSec=300`, `StartLimitBurst=5`]: `livesync-mirror@.service` has no `StartLimitIntervalSec`/`StartLimitBurst`, so a missing payload (exit 1) retries every 10 s; `agentsvc restart/update` with the `livesync-mirror@*` glob is a no-op when no instance is loaded. Switching an instance from daemon back to cli does not disable its unit. [Fixed 2026-12-05, D26: `livesync-setup --mode cli` disables an enabled or active `livesync-mirror@<instance>.service`.]
Verification (2026-12-04): daemon 96, cli 77, update 100, settings 33 OK on py3 and py3.9; t3_paseo 32 OK; shellcheck -x, bash -n, diff --check, bash 3.2 grep clean. `scripts/test_happy_setup.py` no longer exists (Happy retired 2026-12-02).
