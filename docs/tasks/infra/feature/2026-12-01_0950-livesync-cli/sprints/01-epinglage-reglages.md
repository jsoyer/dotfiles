# Sprint 1: Épinglage et réglages

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 1 of 5
- **Depends on:** None (sprint 0 manuel requis seulement pour les essais réels)
- **Batch:** 1 (sequential)
- **Model:** sonnet
- **Estimated effort:** S

## Objective

Poser les données partagées par tous les sprints suivants : la version amont
épinglée (`pin.env`), le modèle de réglages non secret commun (`settings.base.json`,
valeurs par défaut amont, décision U18) et le générateur de réglages
`livesync-settings`, qui écrit un `settings.json` 0600 par coffre depuis l'élément
1Password `LiveSync-<coffre>` (ou stdin) sans jamais exposer un secret.
L'installateur, l'enveloppe et la désinstallation arrivent au sprint 2.

## File Boundaries

### Creates (new files)

- `dot_local/share/livesync-cli/pin.env` — version épinglée amont + `NODE_MIN`
- `dot_local/share/livesync-cli/runtime/package.json` — copie du `src/apps/cli/package.json` amont au SHA épinglé
- `dot_local/share/livesync-cli/runtime/package-lock.json` — lockfile à nous des dépendances d'exécution (`npm install --package-lock-only --omit=dev` dans `runtime/`, relu)
- `dot_local/share/livesync-cli/settings.base.json` — modèle de réglages non secret commun aux coffres
- `dot_local/bin/executable_livesync-settings` — génération/validation des réglages (Python 3.9 stdlib)
- `scripts/test_livesync_settings.py` — tests unitaires (bac à sable, faux `op`)

### Modifies (can touch)

- `.github/workflows/validate.yml` — ajouter `python3 scripts/test_livesync_settings.py` à l'étape des tests de scripts (près de `test_obsidian_update.py`, `:67`)

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_dotfiles-generated-config` — modèle `stage()`/`publish()` atomiques 0600, `op_output()` sans fuite
- `scripts/test_generated_config.py` — modèle de tests à faux binaires dans un `PATH` de bac à sable

### Shared Contracts (consume from prior sprints or PRD)

**Amont (vérifié 2026-12-01) :** tag `1.0.53-cli` = commit
`43cc575f90106cc301e2a3264356bef7b531311c` ; `engines.node >= 22.22`.

**`pin.env`** (format `CLE=valeur`, sourçable en bash 3.2, aucune autre syntaxe) :
```
LIVESYNC_REPO=https://github.com/vrtmrz/obsidian-livesync
LIVESYNC_TAG=1.0.53-cli
LIVESYNC_COMMIT=43cc575f90106cc301e2a3264356bef7b531311c
NODE_MIN=22.22.0
```

**`settings.base.json`** (non secret, relu en PR ; **décidé, U18 (ex-Q3)** : valeurs par
défaut amont) : objet JSON des clés communes à tous les appareils (`encrypt`,
`usePathObfuscation`, `useDynamicIterationCount`, `E2EEAlgorithm`,
`customChunkSize`, `hashAlg`, `idDerivationVersion`, `idDerivationKey` : exactement
ces huit clés (catégories citées par la spec §8 et D4 : chiffrement, `usePathObfuscation`,
`idDerivation*`, découpage), valeurs lues dans
`docs/settings.md` amont au SHA épinglé et citées dans les Agent Notes ; toute autre
clé « identique entre appareils » repérée dans ce document est signalée dans les
Agent Notes pour décision de Jérôme (hors de ce PRD), pas ajoutée ici ; le test vérifie que l'ensemble des clés
est exactement ces huit),
valeurs par défaut amont et `encrypt: true`. Aucune clé de méta-donnée (`_comment`,
`_q3_*`). Test : ne contient aucune clé `couchDB_*`, `passphrase`,
`deviceAndVaultName`.

**`livesync-settings`** : `render --instance <coffre> (--from-op [REF] | --from-stdin)` ;
`check --instance <coffre>`. Nom d'instance = nom de coffre,
`^[a-z0-9][a-z0-9-]{0,31}$`. `REF` = nom d'élément (jamais une URI `op://`, code 2),
défaut `LiveSync-<Nom>` (nom d'instance avec initiale en majuscule, le reste
inchangé : `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis` ; notation
documentaire `op://Private/LiveSync-<Nom>`), lue par `op item get "LiveSync-<Nom>"
--vault Private --fields label=uri,label=user,label=password,label=dbname,label=passphrase
--reveal --format json` (sous-processus, sortie lue sur un tube ; aucun secret en
argv). Entrée stdin : cette même sortie (liste de champs `{"label","value"}`) ou un
objet `{"uri","user","password","dbname","passphrase"}`. Validation : `uri`
(`http`/`https`), `user`, `password`, `dbname` non vides ; `passphrase` non vide si
`settings.base.json` a `encrypt` vrai. Composition : `settings.base.json` (lu depuis
`~/.local/share/livesync-cli/settings.base.json`) + `couchDB_URI`, `couchDB_USER`,
`couchDB_PASSWORD`, `couchDB_DBNAME`, `passphrase` + surcharges `deviceAndVaultName
= <hostname court>-<coffre>-cli`, `isConfigured = true`, `usePluginSync = false`.
Publication dans `~/.config/livesync-cli/<instance>/settings.json` : verrou
`fcntl.flock` Python (stdlib, présent sur macOS ; pas le binaire `flock`) sur
`~/.local/state/livesync-cli/settings.lock`, fichier temporaire 0600 dans le même
répertoire, `os.replace`, répertoire 0700, ancien fichier conservé en
`settings.json.bak` (0600) ; échec ⇒ ancien fichier intact, code 1. Jamais
d'affichage d'une valeur ; les messages d'erreur citent seulement le **nom** du
champ. Codes 0 / 1 / 2.

**`check`** (consommé par `livesync-setup --check` au sprint 2) : une ligne
`clé=valeur` par contrôle, sortie neutre, jamais une valeur secrète :
`settings=0600|bad|missing`, `uri=<schéma>://<hôte>[:port]` (sans identifiants ni
chemin), `dbname=`, `encrypt=true|false`, `passphrase=set|missing`.

**Fixtures de test :** toute valeur factice de secret (`couchDB_PASSWORD`, `passphrase`, `couchDB_USER`) commence par `TEST-` (ex. `"passphrase": "TEST-passphrase"`) — l'invariant « Aucun secret LiveSync dans le dépôt » s'appuie dessus.

### Consumed Invariants (from INVARIANTS.md)

- Version épinglée — `pin.env`
- Aucun secret LiveSync dans le dépôt

## Tasks

- [ ] Test d'abord (RED) dans `scripts/test_livesync_settings.py` pour chaque point ci-dessous (bac à sable : `HOME` temporaire, `PATH` = répertoire de faux `op` et `hostname` qui journalisent argv + stdin dans un fichier) ; puis implémentation.
- [ ] `pin.env` : valeurs §Shared Contracts ; test : chaque ligne correspond à `^[A-Z0-9_]+=[^ $\`]*$`, `LIVESYNC_COMMIT` = 40 hex, `LIVESYNC_TAG` finit par `-cli`.
- [ ] `runtime/` : `package.json` identique à l'amont au SHA épinglé ; `package-lock.json` généré par `npm install --package-lock-only --omit=dev` ; `pin.env` gagne `LIVESYNC_RUNTIME_PKG_SHA256` ; test : SHA-256 de `runtime/package.json` = cette valeur, lockfile JSON valide, `lockfileVersion` ≥ 3, chaque entrée `packages` a `resolved` en `https://registry.npmjs.org/` et `integrity` en `sha512-`.
- [ ] `settings.base.json` : valeurs par défaut amont du tag épinglé + `encrypt: true` ; test : JSON valide, aucune clé secrète ni de méta-donnée (`_comment`, `_q3_*`).
- [ ] `livesync-settings render --from-stdin` (les deux formats d'entrée) et `--from-op` (faux `op` qui imprime la sortie `op item get … --format json` ; test que la référence par défaut pour `--instance noxys` est l'élément `LiveSync-Noxys`, surchargeable par `--from-op REF` ; `REF` commençant par `op://` ⇒ code 2) ; fusion avec `settings.base.json` ; `deviceAndVaultName = <hôte>-noxys-cli` ; nom d'instance invalide ⇒ code 2.
- [ ] Validation : champ manquant ⇒ code 1, message citant le nom du champ seulement ; `passphrase` vide avec `encrypt` vrai ⇒ code 1.
- [ ] Publication : 0600/0700 ; `.bak` ; échec d'écriture simulé ⇒ ancien fichier intact ; deux `render` concurrents sérialisés par le verrou.
- [ ] Secrets : test que le secret n'apparaît ni dans stdout/stderr ni dans argv du faux `op`.
- [ ] `livesync-settings check --instance N` : lignes du contrat (`settings=`, `uri=` sans identifiants — ex. `https://user:pw@h:5984/x` → `uri=https://h:5984`, `dbname=`, `encrypt=`, `passphrase=set|missing`) ; test qu'aucune valeur de `couchDB_PASSWORD`/`passphrase`/`couchDB_USER` n'apparaît ; fichier absent ⇒ `settings=missing`, code 0 ; mode ≠ 0600 ⇒ `settings=bad`.
- [ ] Python 3.9 : `from __future__ import annotations`, pas de `match`, pas de `X | Y` hors annotations ; `--help` en en-tête, aucun secret d'exemple réaliste.
- [ ] `.github/workflows/validate.yml` : ajouter `python3 scripts/test_livesync_settings.py`.

## Acceptance Criteria

- [ ] `python3 scripts/test_livesync_settings.py` passe (≥ 12 tests couvrant chaque tâche).
- [ ] `python3 -m py_compile dot_local/bin/executable_livesync-settings` passe.
- [ ] Aucun secret ni valeur de réglage dans argv du faux `op` ni dans stdout/stderr (tests dédiés).
- [ ] `settings.base.json` ne contient ni clé secrète ni méta-donnée ; `pin.env` sourçable en bash 3.2.

## Verification

- [ ] `python3 scripts/test_livesync_settings.py`
- [ ] `python3 -m py_compile dot_local/bin/executable_livesync-settings`
- [ ] `grep -qE '^LIVESYNC_COMMIT=[0-9a-f]{40}$' dot_local/share/livesync-cli/pin.env`
- [ ] `python3 -c "import json; d=json.load(open('dot_local/share/livesync-cli/settings.base.json')); assert d['encrypt'] is True and {'encrypt','usePathObfuscation','useDynamicIterationCount','E2EEAlgorithm','customChunkSize','hashAlg','idDerivationVersion','idDerivationKey'} == set(d) and not [k for k in d if k.startswith(('couchDB_', '_')) or k in ('passphrase', 'deviceAndVaultName')]"`
- [ ] Tests existants inchangés : `python3 scripts/test_obsidian_update.py && python3 scripts/test_generated_config.py`

## Agent Notes

_(rempli par le sprint-executor)_
