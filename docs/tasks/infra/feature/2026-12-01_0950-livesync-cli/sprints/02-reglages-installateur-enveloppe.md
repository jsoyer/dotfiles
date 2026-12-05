# Sprint 2: Réglages, installateur d'instances, enveloppe et désinstallation (mode cli)

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 2 of 5
- **Depends on:** Sprint 1 (sprint 0 manuel requis seulement pour les essais réels)
- **Batch:** 2 (sequential)
- **Model:** sonnet
- **Estimated effort:** L

## Objective

Rendre le CLI utilisable **par coffre** en mode `cli` (sans démon), sur Linux et
macOS : modèle de réglages non secret commun (`settings.base.json`, défauts amont,
U18), générateur `livesync-settings` (réglages 0600 depuis l'élément 1Password
`LiveSync-<Nom>` ou stdin, jamais un secret exposé), installateur d'instances
`livesync-setup` (qui **délègue toute la charge utile à `livesync-update`**,
sprint 1, et ne construit jamais), enveloppe `livesync` qui bloque les commandes
destructrices et sérialise l'accès LevelDB, et désinstallation définitive. Le mode
démon arrive au sprint 3.

## File Boundaries

### Creates (new files)

- `dot_local/share/livesync-cli/settings.base.json` — modèle de réglages non secret commun aux coffres
- `dot_local/bin/executable_livesync-settings` — génération/validation des réglages (Python 3.9 stdlib)
- `scripts/test_livesync_settings.py` — tests unitaires (bac à sable, faux `op`)
- `dot_local/bin/executable_livesync-setup` — installateur d'instances idempotent (bash 3.2)
- `dot_local/bin/executable_livesync` — enveloppe instance-aware (bash 3.2)
- `dot_local/bin/executable_livesync-uninstall` — désinstallation + marqueur d'opt-out
- `scripts/test_livesync_cli.py` — tests unitaires (bac à sable, faux outils)

### Modifies (can touch)

- `.github/workflows/validate.yml` — ajouter `python3 scripts/test_livesync_settings.py` et `python3 scripts/test_livesync_cli.py` à l'étape des tests de scripts (près de `test_livesync_update.py`)

### Read-Only (reference but do NOT modify)

- `dot_local/share/livesync-cli/pin.env`, `dot_local/bin/executable_livesync-update` — sprint 1 (version épinglée, charge utile, interface `--install`/`--check`)
- `dot_local/bin/executable_dotfiles-generated-config` — modèle `stage()`/`publish()` atomiques 0600, `op_output()` sans fuite
- `dot_local/bin/executable_obsidian-update` — style `--help` par `sed`
- `dot_local/bin/executable_install-ai` — style des marqueurs d'état
- `scripts/test_generated_config.py`, `scripts/test_livesync_update.py` — modèles de tests à faux binaires dans un `PATH` de bac à sable

### Shared Contracts (consume from prior sprints or PRD)

**Charge utile (sprint 1, lecture seule) :** `livesync-update --install` construit
ou met à jour `~/.local/lib/livesync-cli/current` → `releases/<release>/` (avec
`dist/index.cjs`, `COMMIT`, `node-path`) ; codes 0/1/2/3/4 ; sur un récepteur
(`LIVESYNC_BUILD=0`) sans charge utile, code 0 « en attente de la poussée ».
`livesync-setup` **n'exécute jamais** `git clone`, `npm` ni ne touche `current` :
il appelle `livesync-update --install` (idempotent ; « à jour » sans réseau) et lit
`current/COMMIT`, `current/node-path`.

**`settings.base.json`** (non secret, relu en PR ; **décidé, U18** : valeurs par
défaut amont) : objet JSON des clés communes à tous les appareils (`encrypt`,
`usePathObfuscation`, `useDynamicIterationCount`, `E2EEAlgorithm`,
`customChunkSize`, `hashAlg`, `idDerivationVersion`, `idDerivationKey` : exactement
ces huit clés), valeurs lues dans `docs/settings.md` amont au SHA épinglé et citées
dans les Agent Notes (toute autre clé « identique entre appareils » repérée est
signalée dans les Agent Notes pour décision de Jérôme, pas ajoutée), valeurs par
défaut amont et `encrypt: true`. Aucune clé de méta-donnée (`_comment`, `_q3_*`),
aucune clé `couchDB_*`, `passphrase`, `deviceAndVaultName`.

**`livesync-settings`** : `render --instance <coffre> (--from-op [REF] | --from-stdin)` ;
`check --instance <coffre>`. Nom d'instance `^[a-z0-9][a-z0-9-]{0,31}$`. `REF` = nom
d'élément (jamais une URI `op://`, code 2), défaut `LiveSync-<Nom>` (initiale en
majuscule : `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis`), lue par
`op item get "LiveSync-<Nom>" --vault Private --fields
label=uri,label=user,label=password,label=dbname,label=passphrase --reveal --format
json` (sous-processus, sortie lue sur un tube ; aucun secret en argv). Entrée stdin :
cette même sortie (liste `{"label","value"}`) ou un objet
`{"uri","user","password","dbname","passphrase"}`. Validation : `uri`
(`http`/`https`), `user`, `password`, `dbname` non vides ; `passphrase` non vide si
`encrypt` vrai. Composition : `settings.base.json` (lu depuis
`~/.local/share/livesync-cli/settings.base.json`) + `couchDB_URI`, `couchDB_USER`,
`couchDB_PASSWORD`, `couchDB_DBNAME`, `passphrase` + surcharges
`deviceAndVaultName = <hostname -s>-<coffre>-cli`, `isConfigured = true`,
`usePluginSync = false`. Publication dans `~/.config/livesync-cli/<instance>/settings.json` :
verrou `fcntl.flock` Python sur `~/.local/state/livesync-cli/settings.lock`, fichier
temporaire 0600 dans le même répertoire, `os.replace`, répertoire 0700, ancien
fichier en `settings.json.bak` (0600) ; échec ⇒ ancien fichier intact, code 1.
Jamais d'affichage d'une valeur ; les erreurs citent seulement le **nom** du champ.
Codes 0 / 1 / 2. **`check`** : `settings=0600|bad|missing`,
`uri=<schéma>://<hôte>[:port]` (sans identifiants ni chemin), `dbname=`,
`encrypt=true|false`, `passphrase=set|missing`.

**Disposition des instances :**
- `~/.config/livesync-cli/<instance>/{settings.json,instance.env}` (0700/0600) ;
- `~/.local/share/livesync-cli/<instance>/db/` (0700) ;
- `~/.local/state/livesync-cli/{opt-out,opt-out.d/<instance>,settings.lock,<instance>.lock,<instance>.alerted}`.

**Modes (par coffre) :** exactement `off`, `cli`, `daemon`. Ce sprint implémente `cli` ;
`--mode daemon` sort en code 2 « mode daemon : sprint 3 » **jusqu'au sprint 3**.
**Profils poste** (jamais de démon) : `mac-personal`, `mac-pro`, `fedora-desktop`,
`fedora-atomic`, `toolbox`, `ubuntu-desktop`, `arch-desktop`, `omarchy`. macOS = toujours `cli`.

**`livesync-setup`** :
`livesync-setup [--mode cli|daemon] [--instance N] [--vault P] [--interval S]
[--no-node-install] [--force] [--dry-run] [--clear-host-opt-out]` (`--mode` omis ⇒
mode de `instance.env`, sinon `cli`) ; `livesync-setup --check [--instance N]` (sans
`--instance` : toutes les instances). Codes : 0 ok, 1 échec (dont échec de
`livesync-update`, code propagé dans le message), 2 usage, 3 verrou d'instance occupé
au-delà de 120 s (amorçage du sprint 3), 4 refus de sécurité. `--no-node-install`
est transmis à `livesync-update`. Sortie `--check` (une ligne `clé=valeur` par
contrôle, jamais une valeur secrète) : `version=` (release de `current/COMMIT`, ou
`missing`), `pinned=`, `node=<chemin> <version>`, `updater=current|stale|absent`
(compare `~/.local/bin/livesync-update` et `/usr/local/bin/livesync-update` s'il
existe, copie du crochet `agents-update`), `mode=`, `unit=absent` (sprint 2), lignes de
`livesync-settings check`, `vault=`, `opt_out=yes|no`.

**Enveloppe `livesync`** :
`livesync [--instance N] [--pause-daemon] <commande> [args…]` →
`"$node" "$LIB/current/dist/index.cjs" "$LIVESYNC_DB" --settings
"$CFG/settings.json" [--vault "$LIVESYNC_VAULT" pour `daemon`/`mirror`, mode `daemon` seulement] <commande> "$@"`,
`$node` lu dans `current/node-path` (jamais `node` du PATH ; rejet du choix de la
PR #90 `:63-66`). En mode `cli` : `mirror` refusé (code 4), `--vault` jamais passé.
`put`, `rm`, `resolve` : chemin sous un préfixe de `LIVESYNC_WRITE_PREFIXES`
(`instance.env`, séparateur `:`, défaut `Robot Workspace/:21 - AI-Memory/`), sinon code 2.
Interdites (code 2) : `daemon` hors `--daemon-exec`, `rebuild`, `fetch`,
`init-settings`, `setup`, toute sous-commande `remote-*` (motif : test sur
`remote-add|rm|set|activate|export` et un `remote-zzz` inventé), `p2p-host`. Chemin
contenant `..` ou commençant par `/` refusé (code 2) pour
`cat|cat-rev|put|rm|resolve|info|pull|pull-rev|push`. Instance par défaut : la seule
présente, sinon `$LIVESYNC_INSTANCE`, sinon code 2. `--pause-daemon` : accepté, sans
effet au sprint 2. Charge utile absente ⇒ code 1 « non installé : lancer livesync-setup ».
**Verrou d'instance** : `~/.local/state/livesync-cli/<instance>.lock` par `mkdir`
atomique, attente ≤ 120 s (`LIVESYNC_LOCK_WAIT`) puis code 3 ; verrou orphelin repris ;
Node en processus enfant (pas `exec`), code de sortie propagé.

**Hôte interdit** : `~/.config/livesync-cli/deny` ⇒ code 4 même avec `--force`.
**Profil exclu** : `mac-pro` (via `chezmoi data`) ⇒ code 4. **Aucun nom d'hôte** dans les scripts.

**Opt-out :** `~/.local/state/livesync-cli/opt-out` (hôte, `livesync-uninstall --all`)
ou `opt-out.d/<instance>` (`--instance N`) ; présent sans `--force` ⇒ code 4 ;
`--force --instance N` retire **seulement** `opt-out.d/<N>` ; marqueur d'hôte ⇒ code 4
« lancer d'abord `livesync-setup --clear-host-opt-out` » ; `--clear-host-opt-out`
(manuel) retire le seul marqueur d'hôte, code 0.

**Fixtures de test :** toute valeur factice de secret commence par `TEST-`.

### Consumed Invariants (from INVARIANTS.md)

- Version épinglée — `pin.env`
- Charge utile : un seul propriétaire, un seul chemin
- Aucun secret LiveSync dans le dépôt
- Opt-out définitif
- Commandes destructrices bloquées
- Modes
- Portabilité bash 3.2

## Tasks

- [x] Test d'abord (RED) dans `scripts/test_livesync_settings.py` et `scripts/test_livesync_cli.py` (bac à sable : `HOME` temporaire, `PATH` = faux `op`, `hostname`, `node`, `uname`, `chezmoi`, `systemctl`, **faux `livesync-update`** qui journalise argv et crée une charge utile factice `current/{dist/index.cjs,COMMIT,node-path}`) ; puis implémentation.
- [x] `settings.base.json` (contrat) ; test : JSON valide, exactement les huit clés, `encrypt` vrai, aucune clé secrète ni méta-donnée.
- [x] `livesync-settings render --from-stdin` (deux formats) et `--from-op` (faux `op` ; référence par défaut de `--instance noxys` = `LiveSync-Noxys`, surchargeable ; `REF` en `op://` ⇒ code 2) ; fusion ; `deviceAndVaultName = <hôte>-noxys-cli` ; instance invalide ⇒ code 2.
- [x] Validation : champ manquant ⇒ code 1, message citant le seul nom du champ ; `passphrase` vide avec `encrypt` vrai ⇒ code 1.
- [x] Publication : 0600/0700 ; `.bak` ; échec d'écriture simulé ⇒ ancien fichier intact ; deux `render` concurrents sérialisés.
- [x] `livesync-settings check` (contrat ; `https://user:pw@h:5984/x` → `uri=https://h:5984`) ; absent ⇒ `settings=missing`, code 0 ; mode ≠ 0600 ⇒ `settings=bad`. Python 3.9 : `from __future__ import annotations`, pas de `match`, pas de `X | Y` à l'exécution.
- [x] Secrets : aucun secret dans stdout/stderr ni dans argv du faux `op` ni du faux `node`.
- [x] `livesync-setup` délègue la charge utile : appelle `livesync-update --install` (avec `--no-node-install` si reçu) avant de créer l'instance ; échec ⇒ code 1, aucune instance écrite ; test : aucun appel à `git`/`npm` par `livesync-setup` (journal vide), un seul appel à `livesync-update` pour deux instances successives à jour (le second voit « à jour »).
- [x] Instance : `~/.config/livesync-cli/<instance>/` (0700), `instance.env` (0600) avec `LIVESYNC_MODE`, `LIVESYNC_VAULT` (absolu ; en `cli`, information seulement), `LIVESYNC_DB` développé (chemin littéral, ni `~` ni `$HOME`, car `EnvironmentFile` ne développe pas), `LIVESYNC_INTERVAL` vide, `LIVESYNC_WRITE_PREFIXES` vide ; refus code 2 si une valeur contient `"`, `$`, `` ` ``, `\` ou un saut de ligne.
- [x] Garde poste : `--mode daemon` ⇒ code 4 sur macOS, profil poste (`chezmoi data --format json` quand chezmoi est présent), environnement graphique (`XDG_CURRENT_DESKTOP`/`WAYLAND_DISPLAY`/`DISPLAY`) ou config Obsidian (`~/.config/obsidian`, `~/Library/Application Support/obsidian`, `~/.var/app/md.obsidian.Obsidian`). Coffre réservé aux postes (U14) : `POSTE_ONLY_VAULTS="varonis"` refusé (code 4) en `daemon` et, en `cli`, quand aucun critère poste n'est vrai (CT simulé ⇒ code 4).
- [x] Réglages absents ⇒ instance créée, message « lancer `livesync-settings render --instance N --from-op` ou `--from-stdin` », code 0, `--check` `settings=missing`.
- [x] Opt-out, `deny`, `mac-pro` : contrats ci-dessus ; tests (marqueur d'un coffre ne bloque pas un autre ; après `--all` puis `--clear-host-opt-out`, les `opt-out.d/*` restent).
- [x] `--dry-run` : aucune écriture sous `HOME`, `livesync-update` appelé avec `--dry-run`.
- [x] `--check` : format du contrat ; aucune valeur de `couchDB_PASSWORD`/`passphrase`/`couchDB_USER` dans stdout/stderr ; `updater=stale` quand les deux copies diffèrent (test).
- [x] `livesync` : résolution d'instance, interdits, refus `..`/absolu, Node de `current/node-path` en processus enfant (test : le faux `node` reçoit `index.cjs`, la base, `--settings`, la commande, dans cet ordre ; argv sans valeur de réglage) ; charge utile absente ⇒ code 1.
- [x] Verrou d'instance : faux `node` qui dort ⇒ second appel attend puis code 3 (`LIVESYNC_LOCK_WAIT=1`) ; libéré après succès et après échec ; orphelin repris.
- [x] Plusieurs coffres : `--instance noxys` puis `--instance jsoyer` ⇒ deux répertoires/bases/verrous distincts ; `livesync` sans `--instance` avec deux instances et sans `LIVESYNC_INSTANCE` ⇒ code 2.
- [x] Mode `cli` : `livesync mirror` ⇒ code 4 ; jamais `--vault` ; `put`/`rm`/`resolve` hors préfixes ⇒ code 2.
- [x] `livesync-uninstall [--instance N|--all] [--purge] [--yes]` (aucun sélecteur ⇒ code 2) : laisse `~/.local/bin/livesync` ; retire `~/.local/lib/livesync-cli/` seulement avec `--all` ou quand il ne reste aucun `instance.env` d'une instance m ≠ N (sans `--purge`, celui de N est conservé mais ne compte pas) ; `--purge` (confirmation ou `--yes`) retire aussi `~/.config/livesync-cli/<instance>` et `~/.local/share/livesync-cli/<instance>` ; ne touche **jamais** le dossier coffre ; écrit `opt-out.d/<instance>` ou `opt-out` (date ISO + `reason=uninstall`) ; arrête `livesync-mirror@*.service` si `systemctl --user` existe (sans erreur si absentes) ; tests : un coffre sur deux laisse l'autre actif ; le dernier retire la charge utile.
- [x] Aucun nom d'hôte du parc (liste de l'invariant) dans les scripts de ce sprint (test textuel).
- [x] Portabilité bash 3.2 (`livesync-setup`, `livesync`, `livesync-uninstall`) : motifs interdits de l'invariant + `bash -n` ; `stat` portable (GNU `-c %a`, BSD `-f %Lp`).
- [x] `--help` en en-tête de chaque script ; aucun secret d'exemple réaliste.
- [x] `.github/workflows/validate.yml` : les deux nouveaux fichiers de tests.

## Acceptance Criteria

- [x] `python3 scripts/test_livesync_settings.py` (≥ 12 tests) et `python3 scripts/test_livesync_cli.py` (≥ 20 tests) passent.
- [x] `python3 -m py_compile dot_local/bin/executable_livesync-settings` ; `bash -n` sur les trois scripts bash.
- [x] `livesync-setup` ne construit jamais : aucune commande `git`/`npm` (test) ; toute la charge utile passe par `livesync-update`.
- [x] Aucun secret ni valeur de réglage dans argv des faux binaires ni dans stdout/stderr.
- [x] `--mode daemon` ⇒ code 4 sur un environnement poste simulé, code 2 ailleurs (temporaire jusqu'au sprint 3).
- [x] Marqueurs d'opt-out écrits par `livesync-uninstall` et respectés par `livesync-setup`.
- [x] Commandes interdites refusées (code 2) ; `livesync daemon` direct ⇒ code 2.
- [x] Deux commandes base simultanées sérialisées (verrou).
- [x] Trois instances (`noxys`, `jsoyer`, `varonis`) coexistent sans partager réglages, base ni verrou.

## Verification

- [x] `python3 scripts/test_livesync_settings.py && python3 scripts/test_livesync_cli.py`
- [x] `python3 -m py_compile dot_local/bin/executable_livesync-settings`
- [x] `bash -n dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync dot_local/bin/executable_livesync-uninstall`
- [x] `! grep -nE '(^|[^-])(npm (ci|install)|git clone)' dot_local/bin/executable_livesync-setup dot_local/bin/executable_livesync`
- [x] Tests existants inchangés : `python3 scripts/test_livesync_update.py && python3 scripts/test_obsidian_update.py && python3 scripts/test_generated_config.py`

## Agent Notes

### Sources de `settings.base.json` (U18, valeurs par défaut amont)

Valeurs relevées par l'orchestrateur à l'amont au SHA épinglé `43cc575f` : `docs/settings.md`
et `@vrtmrz/livesync-commonlib` 0.8.1, `dist/common/models/setting.const.defaults.js`
(dépendance du CLI). Huit clés exactement : `encrypt: true` (forcé par le contrat, défaut
amont `false`), `usePathObfuscation: false`, `useDynamicIterationCount: false`,
`E2EEAlgorithm: "v2"`, `customChunkSize: 0`, `hashAlg: "xxhash64"`, `idDerivationVersion: 0`,
`idDerivationKey: ""`.

**À décider par Jérôme (NON ajoutées)** : autres clés « identiques entre appareils » vues à
l'amont : `chunkSplitterVersion` (défaut `"v3-rabin-karp"`), `encryptInternalMetadata`
(défaut schéma `false`, `true` pour les nouveaux coffres), `minimumChunkSize` (20),
`doNotUseFixedRevisionForChunks` (true), `handleFilenameCaseSensitive` (undefined),
`pathNormalizationVersion` (le CLI en crée un nouveau coffre avec 1).
`idDerivationVersion: 0` + `idDerivationKey` vide = identifiants hérités liés à la phrase E2EE ;
l'amont génère pour un nouveau coffre une clé de dérivation aléatoire et privée : elle ne doit
jamais entrer dans le dépôt (et si elle est adoptée, elle doit venir de 1Password comme les autres secrets).

### Suivi : écart 1Password (à traiter, non conçu ici)

Le plan `onepassword-connect` (Sprint 1 fusionné, `dot_local/bin/executable_secret-read`) déplace
les éléments LiveSync-Noxys / LiveSync-Jsoyer vers `op://Infra`, lus par `secret-read --item` ;
LiveSync-Varonis reste dans Private. Ce sprint implémente le contrat tel qu'écrit
(`op item get ... --vault Private`) : `livesync-settings render --from-op` devra être
rebranché sur `secret-read` (et le coffre par instance) quand ce plan sera livré. [Décidé le 2026-12-05, D23 : fait, `--from-op` lit `op://Infra/LiveSync-<Nom>/<champ>` via `secret-read --batch`.]

### Décisions
- `--instance` est obligatoire pour installer (code 2 sinon) ; `--check` sans instance liste toutes les instances (`instance=<n>` en tête de bloc) puis `host_opt_out=`.
- Un appel à `livesync-update --install` par invocation de `livesync-setup` (idempotent, « up to date » au second) : le test vérifie 2 appels pour 2 instances, aucun `git`/`npm`. `--force` n'est pas transmis à `livesync-update`.
- Réglages : le répertoire d'instance n'est jamais élargi, seulement resserré en 0700 ; l'échec d'écriture est testé par un répertoire en lecture seule (aucune variable d'environnement de test).
- `--check` compare `~/.local/bin/livesync-update` à `$LIVESYNC_SYSTEM_UPDATER` (défaut `/usr/local/bin/livesync-update`), variable ajoutée pour pouvoir tester `updater=stale`.
- `livesync` : rejet des chemins à composant `..` (un nom comme `a..b.md` reste permis) ; `LIVESYNC_WRITE_PREFIXES` ne vient que d'`instance.env` (jamais de l'environnement) ; réglages absents ⇒ code 1 ; `mirror` ⇒ code 4 dans tous les modes (daemon : sprint 3) ; `--daemon-exec` ⇒ code 2 jusqu'au sprint 3 ; `LIVESYNC_INSTANCE` prime sur « l'unique instance ».
- Le code 3 de `livesync-setup` (verrou d'instance) est réservé : rien ne le produit avant l'amorçage du sprint 3.
- Profil poste lu par `chezmoi data --format json` (clé `machine_profile`, comme `.chezmoi.toml.tmpl`).
- `stat` n'est utilisé nulle part dans les scripts bash (pas de portabilité à gérer).

### Hypothèses
- 🟢 Clé `machine_profile` du profil chezmoi (lue dans `.chezmoi.toml.tmpl`).
- 🟡 `mac-pro` n'est détecté que si chezmoi fournit le profil (le contrat dit « via chezmoi data »).
- 🟡 Pour les commandes à chemin, le contrôle `..`/absolu s'applique à tous les arguments non-option.

### Problèmes / hors périmètre
- Aucun fichier hors périmètre modifié. `validate.yml` : exactement deux lignes ajoutées après `test_livesync_update.py`.
- L'environnement a refusé de façon intermittente certaines commandes shell composées ; les contrôles grep concernés (portabilité, noms d'hôtes, absence de build) sont aussi couverts par `SourceTest`.

### Security fix round (wrapper)
1. **Arity**: `livesync` validates an exact argument count per command (sync 0; ls 0..1; cat/info/put/rm 1; cat-rev/resolve/pull 2; pull-rev 3; push 2) and every positional by its role (vault path, write-target vault path, rev `^[0-9]+-[0-9a-f]+$`, local name); wrong count or value => code 2.
2. **Allowlist** replaces the denylist: sync, ls, cat, cat-rev, info, put, rm, resolve, pull, pull-rev, push (`sync` is allowlisted because the PRD has agents run `livesync sync` before reading). `mirror` stays code 4; every other word (daemon, rebuild, remote-*, p2p-*, unknown) is code 2. Any argument after the command starting with `-` (the upstream CLI parses --settings/--vault/--force/--write-settings anywhere in argv), including `--` after the command, is code 2; `--` before the command stays allowed.
3. **Paths by role**: vault paths are non-empty, relative, without `.`/`..` component or control character; write targets (put, rm, resolve **and the push destination**) must also match LIVESYNC_WRITE_PREFIXES. Spec gap fixed: `push` writes into the vault DB, so it is treated as a write although the spec lists only put/rm/resolve. Local files (pull, pull-rev, push) are confined to `~/.local/share/livesync-cli/<instance>/exchange/` (created 0700): relative name, no `..`/`.`, no dot-prefixed component, parent must already exist and resolve (`cd -P`/`pwd -P`) inside the real exchange dir, symlink targets refused, push source must be a regular file; node receives the absolute exchange path. Residual risk: a same-user TOCTOU race between the check and node (dir is 0700).
4. Existing tests changed: `test_wrapper_contract_tokens` asserted the token `rebuild` in the script text (denylist); the allowlist no longer names it, so it now asserts `pull-rev`. Other existing tests unchanged. New tests: `test_arity_is_exact_per_command`, `test_put_rm_resolve_validate_every_positional`, `test_only_allowlisted_commands_reach_node`, `test_option_after_the_command_is_refused_and_node_never_called`, `test_vault_paths_reject_dot_control_and_empty`, `test_pull_and_push_local_paths_are_confined_to_the_exchange_dir`, `test_pull_gets_the_absolute_exchange_path`, `test_push_requires_a_regular_file_inside_exchange_and_a_write_prefix`. Tests were written together with the fix (not observed red first).

### Review fix round 1 (bash scripts)
1. **Lock takeover race (HIGH)**: reaping a stale lock is serialized by `mkdir "$LOCKDIR.reap"` (a guard older than ~1 min is removable); under the guard the pid is re-read and staleness re-checked before `mv`+`rm`, then the guard is released. `release_lock` removes the lock only if `$LOCKDIR/pid` equals `$$`. Tests: `test_concurrent_takeover_of_a_stale_lock_never_overlaps_inside_node` (3 wrappers, fake node fails if an overlap marker dir exists), `test_release_does_not_delete_a_lock_that_is_not_ours`.
2. **SIGKILL leaves Node running (MEDIUM)**: `exec 3<&0`, Node started in background with `<&3`, its pid written to `$LOCKDIR/node`, `wait` propagates the code, TERM/INT/HUP are forwarded to Node. A lock is stale only when neither wrapper pid nor node pid is alive (`kill -0` or `ps -p`). Tests: `test_put_still_gets_stdin_and_exit_code_is_propagated`, `test_lock_with_dead_wrapper_but_live_node_is_not_taken_over`, `test_sigkill_of_the_wrapper_keeps_the_lock_while_node_runs`. `ps` added to the sandbox system tools.
3. **Purge vs vault inside instance dirs (MEDIUM)**: `livesync-uninstall --purge` parses `LIVESYNC_VAULT` (never sourced) and exits 2, nothing removed, when it equals or lies under `$CONF/<n>` or `$DATA/<n>` (trailing slashes stripped, physical `cd -P` comparison when the dirs exist). `livesync-setup` refuses (exit 2) a `--vault` equal to or under `~/.config/livesync-cli`, `~/.local/share/livesync-cli`, `~/.local/lib/livesync-cli`. Tests: `test_purge_refuses_a_vault_inside_the_instance_directories`, `test_vault_inside_the_livesync_directories_is_refused`. Residual: a not-yet-existing vault path reached only through a symlinked parent is compared textually only.
4. **Uninstall locking (MEDIUM)**: purge takes each purged instance's lock (same protocol, `LIVESYNC_LOCK_WAIT` default 10 s) else exit 3 "instance busy"; before removing the payload, exit 3 if any `$STATE/*.lock` (other than ours) is live. Order: validate (exit 2) → confirm → locks / busy checks (exit 3) → stop units → marker → purge → payload. Tests: `test_purge_busy_instance_is_code_3_and_nothing_changes`, `test_payload_is_kept_while_any_instance_is_locked`. For `--all --purge`, data directories without instance.env are locked and purged too.
5. **Glob in prefixes (LOW)**: `set -f`/`set +f` around the `LIVESYNC_WRITE_PREFIXES` loop (kept from the earlier edit). Test: `test_write_prefix_with_a_glob_character_does_not_glob_match` (cwd contains `Other`, prefix `*`).
6. **safe_value (LOW)**: also rejects any `[[:cntrl:]]`. Test: `test_vault_with_a_control_character_is_refused` (tab, 0x01, 0x7f).
7. **Absolute LIVESYNC_DB (LOW)**: setup refuses (exit 2) a non-absolute DB; the wrapper exits 2 on a non-absolute `LIVESYNC_DB` from instance.env. Tests: `test_instance_env_db_is_absolute_and_a_relative_one_is_refused`, `test_relative_db_in_instance_env_is_refused`.
8. **Opt-out marker order (LOW)**: setup removes `opt-out.d/<n>` (--force) only after instance.env is in place. Test: `test_vault_opt_out_marker_survives_a_failed_install` (read-only config dir; skipped as root).
9. **Help (LOW)**: setup `--help` header documents `LIVESYNC_SHARE` and `LIVESYNC_SYSTEM_UPDATER`. Test: `test_setup_help_documents_its_environment_variables`.
10. **Purge state (LOW)**: purge also removes `$STATE/<n>.lock` and `$STATE/<n>.alerted`. Test: `test_purge_removes_the_lock_and_alerted_state_of_the_instance`.

### Review fix round 2 (vault guard)
`inside_dir` (setup and uninstall, identical) is now fail closed: it answers "inside" for a relative path, a `.`/`..`/`//` component or an unresolvable ancestor; otherwise the longest existing ancestor is resolved with `cd -P` and the missing tail re-added, so a not-yet-existing vault behind a symlinked parent is caught (this closes the residual risk of round 1 item 3). `phys_dir` removed. Side effect: a vault of exactly `/` is refused. `livesync-setup` also checks the final `VAULT` (`--vault` or LIVESYNC_VAULT from an existing instance.env) right after it is known, before any write or livesync-update call; the early `--vault` check stays. No LIVESYNC_VAULT environment variable is read by setup (only parsed from instance.env), so nothing else to cover. Tests: `test_vault_guard_is_fail_closed_on_dot_components_and_symlinks`, `test_protected_vault_from_an_existing_instance_env_is_refused`, `test_purge_vault_guard_is_fail_closed_on_dot_components_and_symlinks`.

Known limit: the stdin-forwarding fake node and the TERM forwarding assume Node dies on SIGTERM (true for the real Node); the tests terminate the whole process group.

Follow-up (sprint 1 code, read-only here): `livesync-update --install` honours the host opt-out (exit 4) but not opt-out.d/<n>; after `livesync-uninstall --instance N` removed the payload as the last vault, a hook-driven `livesync-update --install` would reinstall the payload (no instance recreated). To decide in a later sprint.

### Vérifications
Python 3.9 (`uvx --python 3.9 python`) : 21 tests (settings) et 50 tests (cli) OK ; shellcheck sur les 3 scripts bash : exit 0 ; tests existants (update 100, obsidian 11, generated_config) OK.

### Review fix round 1 (livesync-settings)
- A `settings.json` that is not a regular file (symlink) makes `render` exit 1 with nothing written; the `.bak` is read with `O_NOFOLLOW` into a 0600 temp, then `os.replace`. `check` reports `settings=bad` for it.
- Config, state and instance dirs must be real directories (`lstat`); `settings.lock` is opened with `O_NOFOLLOW` at 0600.
- `render` rejects a uri with userinfo, a bad port or an empty host, and strips uri/user/dbname (never password/passphrase). Credentials in a uri are only possible in a hand-edited `settings.json`, and `check` still redacts them (`test_check_reports_redacted_uri` adapted accordingly).
- `hostname -s` must exit 0 and match `^[A-Za-z0-9][A-Za-z0-9._-]{0,62}$`, else the socket name, else exit 1. `main()` ends with a catch-all printing the exception class only (exit 1, no traceback).

### Orchestrator verification (2026-12-03, final tip before merge)
settings 33, cli 77, update 100, obsidian 11, generated_config 26 tests OK on Python 3 and (settings/cli/update) on `uvx --python 3.9`; py_compile, bash -n, shellcheck, `git diff --check` clean; INVARIANTS greps in scope (secrets, hostnames, bash 3.2, destructive commands, opt-out/deny) green. Not verified (needs real infra): real `op` item read, real CouchDB sync, real Node payload, macOS run.
