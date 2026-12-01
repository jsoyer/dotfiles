# Sprint 1: Fondations — épinglage, installateur, enveloppe, réglages, désinstallation

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 1 of 4
- **Depends on:** None (sprint 0 manuel requis seulement pour les essais réels)
- **Batch:** 1 (sequential)
- **Model:** sonnet
- **Estimated effort:** L

## Objective

Installer le CLI officiel Self-hosted LiveSync (`vrtmrz/obsidian-livesync`,
`src/apps/cli`) construit depuis un tag épinglé, en **mode `cli`** (sans démon),
sur Linux et macOS, pour **plusieurs coffres** (une instance par coffre), avec un
`settings.json` 0600 par coffre généré depuis l'élément 1Password
`LiveSync-<coffre>` (ou stdin) et un modèle non secret commun,
une enveloppe `livesync` qui bloque les commandes destructrices, et une
désinstallation définitive (marqueur d'opt-out). Le mode démon arrive au sprint 2.

## File Boundaries

### Creates (new files)

- `dot_local/share/livesync-cli/pin.env` — version épinglée amont + `NODE_MIN`
- `dot_local/share/livesync-cli/settings.base.json` — modèle de réglages non secret commun aux coffres
- `dot_local/bin/executable_livesync-setup` — installateur idempotent (bash 3.2)
- `dot_local/bin/executable_livesync` — enveloppe instance-aware (bash 3.2)
- `dot_local/bin/executable_livesync-settings` — génération/validation des réglages (Python 3.9 stdlib)
- `dot_local/bin/executable_livesync-uninstall` — désinstallation + marqueur d'opt-out
- `scripts/test_livesync_cli.py` — tests unitaires (bac à sable, faux outils)

### Modifies (can touch)

- `.github/workflows/validate.yml` — ajouter `python3 scripts/test_livesync_cli.py` à l'étape des tests de scripts (près de `test_obsidian_update.py`, `:67`)

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_dotfiles-generated-config` — modèle `locked()` (flock), `stage()`/`publish()` atomiques 0600, `op_output()` sans fuite
- `dot_local/bin/executable_obsidian-update` — détection mise / `~/.npm-global`, style `--help` par `sed`
- `.chezmoiscripts/03-configure/run_onchange_after_install-mise-tools.sh.tmpl` — installation autonome de mise vérifiée SHA-256 (`install_standalone_mise`, à reproduire)
- `dot_local/bin/executable_cursor-setup` — modèle `linger` (`:342-345`), style log/ok/warn
- `dot_local/bin/executable_install-ai` — style des marqueurs d'état
- `scripts/test_obsidian_update.py`, `scripts/test_generated_config.py` — modèles de tests à faux binaires dans un `PATH` de bac à sable

### Shared Contracts (consume from prior sprints or PRD)

**Amont (vérifié 2026-12-01) :** tag `1.0.53-cli` = commit
`43cc575f90106cc301e2a3264356bef7b531311c` ; `engines.node >= 22.22` ;
construction `npm ci` à la racine puis `npm run build -w self-hosted-livesync-cli`
→ `src/apps/cli/dist/index.cjs` (+ morceaux hachés voisins) ; dépendances
d'exécution à réinstaller à côté du bundle : copier `src/apps/cli/package.json`
dans la charge utile puis `npm install --omit=dev --no-package-lock --no-audit --no-fund --prefix
<charge>` (méthode de `deploy/install.sh` amont ; exception explicite à la règle
`npm ci` de la spec §8, ce paquet n'ayant pas de lockfile propre), copier `dist/`, test de démarrage =
`node <charge>/dist/index.cjs --help` **puis** une commande de lecture sur une base
temporaire vide (`<tmpdb> ls`, qui charge le module natif LevelDB) ; échec de l'un
ou l'autre ⇒ pas de bascule. Usage :
`node index.cjs <database-path> [--settings f] [--vault p] [--interval N] <cmd>`.
« Use one CLI process at a time for each database directory. »

**`pin.env`** (format `CLE=valeur`, sourçable en bash 3.2, aucune autre syntaxe) :
```
LIVESYNC_REPO=https://github.com/vrtmrz/obsidian-livesync
LIVESYNC_TAG=1.0.53-cli
LIVESYNC_COMMIT=43cc575f90106cc301e2a3264356bef7b531311c
NODE_MIN=22.22.0
```

**`settings.base.json`** (non secret, relu en PR) : objet JSON des clés communes à
tous les appareils (`encrypt`, `usePathObfuscation`, `useDynamicIterationCount`,
`E2EEAlgorithm`, `customChunkSize`, `hashAlg`, etc. selon `docs/settings.md` amont
au tag épinglé) avec les valeurs par défaut amont et `encrypt: true` ; marqué
« à confirmer, Q3 » dans un champ `_comment`. Test : ne contient aucune clé
`couchDB_*`, `passphrase`, `deviceAndVaultName`.

**Disposition :**
- `~/.local/lib/livesync-cli/src/<tag>/` (clone amont, `--depth 1 --branch <tag>`,
  puis vérification `git rev-parse HEAD` = `LIVESYNC_COMMIT`, sinon code 4) ;
- `~/.local/lib/livesync-cli/releases/<release>/{dist/,node_modules/,package.json,node-path}` ;
- clé `<release>` = `<tag>-<commit12>` (spec §12) ;
- `~/.local/lib/livesync-cli/current` → `releases/<release>` (lien symbolique, échange
  atomique `ln -sfn` sur un lien temporaire puis `mv -f`) ; `previous` → ancienne ;
- `~/.config/livesync-cli/<instance>/{settings.json,instance.env}` (0700/0600) ;
- `~/.local/share/livesync-cli/<instance>/db/` (0700) ;
- `~/.local/state/livesync-cli/{opt-out,opt-out.d/<instance>,update.log,settings.lock,<instance>.lock,<instance>.alerted}`.

**Modes (par coffre) :** exactement `off`, `cli`, `daemon`. Ce sprint implémente `cli` ;
`--mode daemon` sort en code 2 « mode daemon : sprint 2 » **jusqu'au sprint 2**
(qui remplace ce refus). **Profils poste** (jamais de démon) — utilisés dès ce
sprint par la garde : `mac-personal`, `mac-pro`, `fedora-desktop`, `fedora-atomic`,
`toolbox`, `ubuntu-desktop`, `arch-desktop`, `omarchy`. macOS = toujours `cli`.

**`livesync-setup`** :
`livesync-setup [--mode cli|daemon] [--instance N] [--vault P] [--interval S]
[--no-node-install] [--from-bundle TAR] [--make-bundle OUT] [--force] [--dry-run]` (`--mode` omis ⇒ mode de `instance.env`, sinon `cli` ; `--check` sans `--instance` ⇒ toutes les instances, spec §12) ; `livesync-setup
--check [--instance N]`. Codes : 0 ok, 1 échec, 2 usage, 4 refus de sécurité.
Nom d'instance = nom de coffre, `^[a-z0-9][a-z0-9-]{0,31}$` (aucun défaut ; coffres connus U12 : `noxys`, `jsoyer`, `varonis`).
Plusieurs instances coexistent ; la construction du CLI est partagée. Sortie `--check`
(une ligne `clé=valeur` par contrôle, jamais une valeur secrète) : `version=`,
`node=<chemin> <version>`, `mode=`, `unit=absent` (sprint 1), `settings=0600|bad|missing`,
`uri=<schéma>://<hôte>[:port]` (sans identifiants ni chemin), `dbname=`,
`encrypt=true|false`, `passphrase=set|missing`, `vault=`, `opt_out=yes|no`.

**Enveloppe `livesync`** :
`livesync [--instance N] [--pause-daemon] <commande> [args…]` →
`"$node" "$LIB/current/dist/index.cjs" "$LIVESYNC_DB" --settings
"$CFG/settings.json" [--vault "$LIVESYNC_VAULT" pour les commandes `daemon` et `mirror`, mode `daemon` seulement] <commande> "$@"`.
En mode `cli` : `mirror` refusé (code 4), `--vault` jamais passé (le plugin reste seul à
écrire dans le dossier Obsidian). `put`, `rm`, `resolve` : chemin obligatoirement sous un
préfixe de `LIVESYNC_WRITE_PREFIXES` (`instance.env`, séparateur `:`, défaut
`Robot Workspace/:21 - AI-Memory/`), sinon code 2.
Interdites (code 2, message) : `daemon` hors `--daemon-exec`, `rebuild`, `fetch`, `init-settings`, `setup`,
`remote-add`, `remote-rm`, `remote-set`, `remote-activate`, `remote-export`,
`p2p-host`. Chemin de note contenant `..` ou commençant par `/` refusé (code 2)
pour `cat|cat-rev|put|rm|resolve|info|pull|pull-rev|push` (argument « chemin coffre »).
Instance par défaut : la seule présente sous `~/.config/livesync-cli/`, sinon
`$LIVESYNC_INSTANCE`, sinon code 2. `--pause-daemon` : accepté et sans effet au
sprint 1 (le sprint 2 l'implémente).
**Verrou d'instance** (LevelDB exclusif) : toute commande qui ouvre la base prend
`~/.local/state/livesync-cli/<instance>.lock` par `mkdir` atomique (portable
macOS), attente ≤ 120 s (`LIVESYNC_LOCK_WAIT`) puis code 3 « base occupée » ;
verrou orphelin (PID inscrit mort) repris ; Node lancé en processus enfant (pas
`exec`) pour que le `trap` libère le verrou ; code de sortie de Node propagé.
**Élément 1Password** : nom d'instance en minuscules (`noxys`) ↔ élément
`LiveSync-<Nom>` (`LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis`) : initiale
en majuscule, le reste inchangé ; `--from-op` sans REF utilise cet élément, `--from-op REF` le surcharge.

**Hôte interdit** : marqueur `~/.config/livesync-cli/deny` présent ⇒ code 4 quel que
soit le mode, **même avec `--force`** (posé par chezmoi depuis la donnée
`livesync.deny`, sprint 4, ou à la main). **Aucun nom d'hôte** dans les scripts.
**Profil exclu** : `mac-pro` (via `chezmoi data`) ⇒ code 4.

**`livesync-settings`** : `render --instance <coffre> (--from-op [REF] | --from-stdin)` ;
`check --instance <coffre>`. `REF` = nom d'élément (jamais une URI `op://`, code 2), défaut `LiveSync-<Nom>` (notation documentaire `op://Private/LiveSync-<Nom>`),
lue par `op item get "LiveSync-<Nom>" --vault Private --fields
label=uri,label=user,label=password,label=dbname,label=passphrase --reveal --format
json` (sous-processus, sortie lue sur un tube ; aucun secret en argv). Entrée stdin :
cette même sortie (liste de champs `{"label","value"}`) ou un objet
`{"uri","user","password","dbname","passphrase"}`. Validation : `uri`
(`http`/`https`), `user`, `password`, `dbname` non vides ; `passphrase` non vide si
`settings.base.json` a `encrypt` vrai. Composition : `settings.base.json` (lu depuis
`~/.local/share/livesync-cli/settings.base.json`) + `couchDB_URI`, `couchDB_USER`,
`couchDB_PASSWORD`, `couchDB_DBNAME`, `passphrase` + surcharges `deviceAndVaultName
= <hostname court>-<coffre>-cli`, `isConfigured = true`, `usePluginSync = false`.
Publication : verrou `fcntl.flock` Python (stdlib, présent sur macOS ; pas le binaire
`flock`) sur `~/.local/state/livesync-cli/settings.lock`, fichier temporaire 0600 dans le même
répertoire, `os.replace`, répertoire 0700, ancien fichier conservé en
`settings.json.bak` (0600) ; échec ⇒ ancien fichier intact, code 1. Jamais
d'affichage d'une valeur ; les messages d'erreur citent seulement le **nom** du
champ. Codes 0 / 1 / 2.

**Opt-out :** `~/.local/state/livesync-cli/opt-out` (hôte entier, écrit par
`livesync-uninstall --all`) ou `~/.local/state/livesync-cli/opt-out.d/<instance>`
(un coffre, écrit par `livesync-uninstall --instance N`) ; si l'un
des deux concerne l'instance, `livesync-setup` sans `--force` ⇒ code 4 « désinstallé volontairement le <date> ; relancer avec --force » ;
`--force --instance N` supprime **seulement** `opt-out.d/<N>` ; si le marqueur d'hôte
existe ⇒ code 4 « lancer d'abord `livesync-setup --clear-host-opt-out` » (test) ;
`--clear-host-opt-out` (manuel) retire le seul marqueur d'hôte, code 0 (test : après
`--all` puis `--clear-host-opt-out`, les `opt-out.d/*` éventuels restent). Le marqueur
d'un coffre n'empêche pas d'installer un autre coffre (test).

**Fixtures de test :** toute valeur factice de secret (`couchDB_PASSWORD`, `passphrase`, `couchDB_USER`) commence par `TEST-` (ex. `"passphrase": "TEST-passphrase"`) — l'invariant « Aucun secret LiveSync dans le dépôt » s'appuie dessus.

### Consumed Invariants (from INVARIANTS.md)

- Version épinglée — `pin.env`
- Aucun secret LiveSync dans le dépôt
- Opt-out définitif
- Commandes destructrices bloquées
- Modes
- Portabilité bash 3.2

## Tasks

- [ ] Test d'abord (RED) dans `scripts/test_livesync_cli.py` pour chaque point ci-dessous (bac à sable : `HOME` temporaire, `PATH` = répertoire de faux `git`, `npm`, `node`, `op`, `uname`, `hostname`, `systemctl`, `loginctl`, `mise`, `brew`, `dnf`, `apt-get`, `apt-cache`, `pacman`, `sudo`, `curl` qui journalisent argv + stdin dans un fichier) ; puis implémentation.
- [ ] `pin.env` : valeurs §Shared Contracts ; test : chaque ligne correspond à `^[A-Z0-9_]+=[^ $\`]*$`, `LIVESYNC_COMMIT` = 40 hex, `LIVESYNC_TAG` finit par `-cli`.
- [ ] `livesync-setup` — Node (spec §8, U11), dans l'ordre : (1) `$LIVESYNC_NODE` ; (2) gestionnaire de paquets du système, **tenté même si mise est présent**, avec lecture de la version candidate **avant** toute installation et installation seulement si elle est ≥ `NODE_MIN` : macOS `brew info --json=v2 node` puis `brew install node` ou `brew upgrade node` ; Fedora `dnf info nodejs` puis `sudo -n dnf install -y nodejs` ; Debian/Ubuntu `apt-cache policy nodejs` puis `sudo -n apt-get install -y nodejs` (aucun dépôt ajouté) ; Arch `pacman -Si nodejs` puis `sudo -n pacman -S --needed --noconfirm nodejs` ; `sudo -n` refusé ⇒ étape sautée avec un avertissement ; puis `command -v node` ; (3) mise : s'il est absent, installation du binaire de la dernière release GitHub dans `~/.local/bin/mise` avec vérification SHA-256 contre `SHASUMS256.txt` (même logique que `install_standalone_mise`, refus si l'empreinte diffère) ; puis `mise install node@22` et `mise where node@22` + `/bin/node`. Chaque candidat doit être ≥ `NODE_MIN` (comparaison numérique portable, pas `sort -V` absent sur macOS) ; aucun candidat ⇒ code 1 avec message actionnable. `--no-node-install` : étapes (2) et (3) en détection seule. Le chemin **absolu** retenu (après `readlink`/`cd -P`, pas un shim mise) est écrit dans `releases/<release>/node-path`. Tests : paquet système ≥ min ⇒ retenu sans appel à mise même si mise existe ; candidat < min (apt, dnf, pacman ou brew) ⇒ aucune installation par le gestionnaire, repli mise ; mise absent ⇒ installation vérifiée puis `mise install` ; empreinte fausse ⇒ code 1, rien installé ; `sudo -n` en échec ⇒ repli mise.
- [ ] Construction : clone `--depth 1 --branch "$LIVESYNC_TAG"` dans `src/<tag>` (réutilisé s'il existe et que `HEAD` = commit) ; contrôle `git rev-parse HEAD` = `LIVESYNC_COMMIT` sinon code 4 ; `npm ci` puis `npm run build -w self-hosted-livesync-cli` avec le Node retenu en tête de `PATH` ; charge utile préparée dans `releases/.staging.XXXX` puis renommée `releases/<release>` ; test de démarrage (`--help` puis lecture d'une base temporaire, voir plus haut) ; bascule `current` ; ancienne cible gardée dans `previous` ; échec du test ⇒ `current` inchangé, staging supprimé, code 1. Si `npm ci` échoue sur le module natif, consigner dans les Agent Notes la cause et la dépendance système nécessaire (Q5), sans l'installer automatiquement.
- [ ] `--from-bundle TAR` : archive contenant `dist/`, `package.json` et un fichier `COMMIT` ; refus (code 4) si `COMMIT` ≠ `LIVESYNC_COMMIT` ; puis `npm install --omit=dev --no-package-lock` local (même exception §8) et même test/bascule. (Commande documentée pour produire l'archive : `livesync-setup --make-bundle OUT.tar` sur un hôte qui a construit.)
- [ ] Idempotence : la construction écrit aussi `releases/<release>/COMMIT` (contrôle) ; si `current` pointe sur `releases/$LIVESYNC_RELEASE` (spec §12) et que le test passe ⇒ aucune reconstruction (« à jour ») ; test où seul `LIVESYNC_COMMIT` change ⇒ nouvelle clé ⇒ reconstruction **sur le chemin autorisé à construire** (première installation, macOS, `--from-bundle` ou `LIVESYNC_SETUP_BUILD_ONLY=1` appelé par `update-livesync-cli`) ; sous Linux avec charge utile existante sans ces conditions ⇒ règle « propriété du bump » ci-dessous.
- [ ] Propriété du bump (spec §6) : sous Linux, si une charge utile existe déjà (`current` présent) mais ne correspond pas au pin, et que `LIVESYNC_SETUP_BUILD_ONLY` n'est pas posé, `livesync-setup` **ne construit ni ne bascule** : message « mise à jour : lancer `update-livesync-cli` », `current` inchangé, suite de l'installation de l'instance, code 0 ; seules la première installation (aucune charge utile), macOS et `--from-bundle TAR` (action explicite de l'opérateur, même test et même bascule) construisent ou basculent directement ; test : après un retour arrière, un `livesync-setup` simple ne reconstruit pas.
- [ ] Instance : création `~/.config/livesync-cli/<instance>/` (0700), `instance.env` (0600) avec `LIVESYNC_MODE`, `LIVESYNC_VAULT` (chemin absolu ; en mode `cli`, `--vault` facultatif = dossier du coffre Obsidian, information seulement), `LIVESYNC_DB=$HOME/.local/share/livesync-cli/<instance>/db` écrit **développé** (chemin absolu littéral, ni `~` ni `$HOME` dans le fichier, car `EnvironmentFile` de systemd ne développe pas ; test), `LIVESYNC_INTERVAL` vide, `LIVESYNC_WRITE_PREFIXES` vide (= défaut spec §2) ; valeurs écrites sans interprétation shell (refus code 2 si elles contiennent `"`, `$`, `` ` ``, `\` ou un saut de ligne).
- [ ] Garde poste : `--mode daemon` refusé (code 4) sur macOS ; quand `chezmoi` est présent et que `chezmoi data --format json` donne un `machine_profile` de la liste poste (sans chezmoi, comme sur les CT, ce contrôle est sauté) ; ou quand un environnement graphique est détecté (`$XDG_CURRENT_DESKTOP`/`$WAYLAND_DISPLAY`/`$DISPLAY` non vides) ou qu'une config Obsidian existe (`~/.config/obsidian`, `~/Library/Application Support/obsidian`, `~/.var/app/md.obsidian.Obsidian`). Pas de contournement dans ce sprint. Coffre réservé aux postes (spec U14) : constante `POSTE_ONLY_VAULTS="varonis"` ; une telle instance est refusée (code 4) en `--mode daemon` et, en `--mode cli`, quand aucun critère poste ci-dessus n'est vrai (macOS, profil poste, environnement graphique ou config Obsidian) ; tests (CT simulé sans chezmoi ni écran ⇒ code 4). (Au sprint 1, `--mode daemon` sort de toute façon en code 2 après cette garde.)
- [ ] Réglages absents à l'installation ⇒ installation du binaire faite, message « lancer `livesync-settings render --instance N --from-op …` ou `--from-stdin` », code 0 ; `--check` affiche `settings=missing`.
- [ ] Opt-out : marqueur présent sans `--force` ⇒ code 4 ; `--force --instance N` supprime `opt-out.d/<N>` seulement ; marqueur d'hôte ⇒ code 4 même avec `--force`, retiré seulement par `--clear-host-opt-out` ; tests.
- [ ] `--dry-run` : imprime les actions, ne touche rien (test : aucune écriture sous `HOME`).
- [ ] `--check` : format ligne `clé=valeur`, test qu'aucune valeur de `couchDB_PASSWORD`/`passphrase`/`couchDB_USER` du faux `settings.json` n'apparaît dans stdout/stderr ; `uri=` sans identifiants (ex. `https://user:pw@h:5984/x` → `uri=https://h:5984`).
- [ ] `livesync` : résolution d'instance, liste d'interdits, refus `..`/absolu, lancement du Node de `node-path` en processus enfant (pas `exec`) (test : le faux `node` reçoit `index.cjs`, la base, `--settings`, la commande, dans cet ordre ; argv ne contient jamais une valeur de réglage).
- [ ] Verrou d'instance (contrat ci-dessus) : test avec un faux `node` qui dort ⇒ second appel attend puis code 3 avec `LIVESYNC_LOCK_WAIT=1` ; verrou libéré après sortie normale et après échec de Node ; verrou orphelin repris.
- [ ] Hôte interdit : marqueur `~/.config/livesync-cli/deny` ⇒ `livesync-setup` code 4 (avec et sans `--force`) ; faux `chezmoi data` avec `machine_profile=mac-pro` ⇒ code 4 ; test textuel : aucun nom d'hôte du parc (`penelope`, `looping`, `diabolo`, `gha-runner`, `vps-noxys-ovh`, `satanas`) dans les scripts de ce sprint.
- [ ] Plusieurs coffres : `livesync-setup --instance noxys` puis `--instance jsoyer` ⇒ une seule construction, deux répertoires de réglages/bases/verrous distincts ; `livesync` sans `--instance` avec deux instances et sans `LIVESYNC_INSTANCE` ⇒ code 2.
- [ ] Mode `cli` : `livesync mirror` ⇒ code 4 ; argv du faux `node` ne contient jamais `--vault` ; `put`/`rm`/`resolve` hors `LIVESYNC_WRITE_PREFIXES` ⇒ code 2, sous un préfixe ⇒ transmis.
- [ ] `--make-bundle OUT.tar` : archive `dist/`, `package.json`, `COMMIT` de `current` (refus code 1 si rien n'est construit) ; test aller-retour `--make-bundle` puis `--from-bundle`.
- [ ] `livesync-settings check` affiche `base=amont-non-confirmé` tant que `settings.base.json` porte la marque `"_q3_confirmed": false` (défaut Q3, spec §14) et `base=confirmé` sinon ; la clé `_q3_confirmed` n'est jamais copiée dans `settings.json` ; test.
- [ ] `livesync-settings` : `render --from-stdin` (les deux formats d'entrée) et `--from-op` (faux `op` qui imprime la sortie `op item get … --format json` ; test que la référence par défaut pour `--instance noxys` est l'élément `LiveSync-Noxys`, nom d'élément = nom d'instance avec initiale en majuscule, surchargeable par `--from-op`) ; fusion avec `settings.base.json` ; `deviceAndVaultName = <hôte>-noxys-cli` ; validation (champ manquant ⇒ code 1, message citant le nom du champ seulement) ; 0600/0700 ; `.bak` ; échec d'écriture simulé ⇒ ancien fichier intact ; test que le secret n'apparaît ni dans stdout/stderr ni dans argv du faux `op` ; test que `settings.base.json` ne contient aucune clé secrète. Python 3.9 : `from __future__ import annotations`, pas de `match`, pas de `X | Y` hors annotations.
- [ ] `livesync-uninstall [--instance N|--all] [--purge] [--yes]` (aucun sélecteur ⇒ code 2, test) : laisse `~/.local/bin/livesync` en place (fichier géré par chezmoi ou copié depuis le clone ; sans charge utile il sort en code 1 « non installé ») et retire `~/.local/lib/livesync-cli/` seulement avec `--all` ou selon le prédicat suivant (portée : `--instance N` ne retire que ce qui appartient à N (unité `livesync-mirror@N`, avec `--purge` sa config et sa base) ; la charge utile partagée `~/.local/lib/livesync-cli/`, le modèle d'unité et `update-livesync-cli.timer` ne sont retirés qu'avec `--all` ou quand il ne reste aucun `~/.config/livesync-cli/<m>/instance.env` avec m ≠ N (sans `--purge`, l'`instance.env` de N est conservé mais ne compte pas) ; tests : désinstaller un coffre sur deux laisse l'autre actif ; désinstaller le dernier coffre retire la charge utile)) ; avec `--purge` (et confirmation ou `--yes`) retire aussi `~/.config/livesync-cli/<instance>` et `~/.local/share/livesync-cli/<instance>` ; ne touche **jamais** le dossier coffre ; écrit le marqueur `opt-out.d/<instance>` avec `--instance N`, ou `opt-out` (hôte) avec `--all` (date ISO + `reason=uninstall`) ; prévoit l'arrêt des unités `livesync-mirror@*.service` si `systemctl --user` existe (désactivation sans erreur si absentes — le sprint 2 crée les unités).
- [ ] Portabilité : aucun `declare -A`, `${x,,}`, `${x^^}`, `mapfile`, `readarray`, `&>>`, `|&`, `[[ -v`, tableau vide sous `set -u` sans `${a[@]+"${a[@]}"}` dans `livesync-setup`, `livesync`, `livesync-uninstall` ; test par expressions régulières sur le texte + `bash -n`. `stat` portable (GNU `-c %a`, BSD `-f %Lp`).
- [ ] `--help` de chaque script : en-tête de commentaires (style `obsidian-update`) ; aucun secret d'exemple réaliste.
- [ ] `.github/workflows/validate.yml` : ajouter `python3 scripts/test_livesync_cli.py`.

## Acceptance Criteria

- [ ] `python3 scripts/test_livesync_cli.py` passe (≥ 25 tests couvrant chaque tâche).
- [ ] `bash -n` passe pour les trois scripts bash ; `python3 -m py_compile dot_local/bin/executable_livesync-settings` passe.
- [ ] Aucun secret ni valeur de réglage dans argv des faux binaires ni dans stdout/stderr (tests dédiés).
- [ ] `--mode daemon` ⇒ code 4 sur un environnement poste simulé, code 2 ailleurs (temporaire jusqu'au sprint 2).
- [ ] Marqueurs d'opt-out (`opt-out.d/<instance>` pour `--instance`, `opt-out` pour `--all`) écrits par `livesync-uninstall` et respectés par `livesync-setup` ; le marqueur d'un coffre ne bloque pas un autre coffre.
- [ ] `livesync daemon` appelé directement (hors `--daemon-exec`) ⇒ code 2, dans tous les modes (test).
- [ ] Commandes interdites refusées par `livesync` (code 2).
- [ ] Deux commandes base simultanées sur un poste sont sérialisées (verrou), jamais en parallèle sur la même base.
- [ ] Marqueur `deny` et profil `mac-pro` refusés (code 4) par `livesync-setup` ; aucun nom d'hôte codé dans les scripts.
- [ ] Trois instances (`noxys`, `jsoyer`, `varonis`) coexistent sans partager réglages, base ni verrou.
- [ ] En mode `cli`, aucune commande n'écrit dans le dossier Obsidian ; écritures limitées aux préfixes autorisés.

## Verification

- [ ] `python3 scripts/test_livesync_cli.py`
- [ ] `bash -n dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync dot_local/bin/executable_livesync-uninstall`
- [ ] `python3 -m py_compile dot_local/bin/executable_livesync-settings`
- [ ] `grep -qE '^LIVESYNC_COMMIT=[0-9a-f]{40}$' dot_local/share/livesync-cli/pin.env`
- [ ] Tests existants inchangés : `python3 scripts/test_obsidian_update.py && python3 scripts/test_generated_config.py`

## Agent Notes

_(rempli par le sprint-executor)_
