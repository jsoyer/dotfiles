# Sprint 5: Intégration chezmoi, CT d'agents, CI, bump automatisé et documentation

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 5 of 5
- **Depends on:** Sprints 1, 2, 3, 4
- **Batch:** 4 (sequential)
- **Model:** sonnet
- **Estimated effort:** M
- **Gate de clôture :** grille de déploiement manuelle (§ Deployment grid) remplie par Jérôme après fusion

## Objective

Rendre l'installation pilotable par machine **et par coffre** : liste chezmoi
`[data.livesync].vaults` (vide par défaut, jamais de démon sur un profil poste),
marqueur d'hôte interdit, script `run_onchange` qui appelle `livesync-setup` /
`livesync-settings` / `vault-git-backup --install-timer` pour chaque coffre en
respectant l'opt-out, installation sur les CT d'agents (sans chezmoi) via
`agent-host-setup --livesync NAME[,NAME…]`, câblage CI de tous les tests,
workflow hebdomadaire de **bump d'épinglage proposé** (`livesync-bump.yml`, spec D19 :
une seule PR, fusion manuelle), documentation. **Aucun nom d'hôte** dans les modèles ni les scripts : tout ce qui
distingue un hôte est une donnée (y compris le rôle constructeur/récepteur de
`livesync-update`, données `build` et `push_to` écrites dans
`~/.config/livesync-cli/update.env`). Reprises de la PR #90 (spec §21) : l'étape 9
d'`agent-host-setup` (hunk appliqué puis placé derrière `--livesync`) et la section
README « Self-hosted LiveSync CLI: livesync-update » (réécrite) ; le hunk
`.chezmoiignore.tmpl` de la PR #90 est **rejeté** (`livesync-update` sert aussi sur macOS).

## File Boundaries

### Creates (new files)

- `.chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl` — installation pilotée par les données chezmoi
- `scripts/test_livesync_chezmoi.py` — rendu des modèles par profil, ignore, CT, docs, workflow de bump
- `.github/workflows/livesync-bump.yml` — bump d'épinglage hebdomadaire proposé en PR (spec §12, D19)

### Modifies (can touch)

- `.chezmoi.toml.tmpl` — bloc `[data.livesync]`
- `.chezmoiignore.tmpl` — Windows : tout LiveSync ignoré ; non-Linux : scripts/unités Linux seulement ignorés
- `.github/workflows/validate.yml` — tests des sprints 3–5 + données `livesync` dans la config chezmoi factice (`:101-125`)
- `dot_local/bin/executable_agent-host-setup` — option `--livesync NAME[,NAME…]` (étape 9, reprise du hunk de la PR #90 `e69e776a`, rendue opt-in)
- `scripts/test_agent_host_setup.py` — cas `--livesync` (dry-run, check)
- `dot_local/bin/README.md` — section « Self-hosted LiveSync CLI » + liste de copie CT (`:1137-1150`)
- `docs/GENERATED_CONFIG.md` — section « LiveSync settings »

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_livesync-setup`, `dot_local/bin/executable_livesync`, `dot_local/bin/executable_livesync-settings`, `dot_local/bin/executable_livesync-uninstall` — interfaces (sprints 1–3)
- `dot_local/bin/executable_livesync-update`, `dot_local/share/livesync-cli/runtime/package-lock.json` — sprint 1 (charge utile, `update.env`)
- `dot_local/bin/executable_vault-git-backup` — sprint 4
- `dot_local/share/livesync-cli/pin.env`, `dot_local/share/livesync-cli/settings.base.json` — hachages à inclure dans le script `run_onchange` (liste complète : contrat « commentaires de hachage » ci-dessous)
- `.chezmoiscripts/03-configure/run_onchange_generate-secrets.sh.tmpl` — modèle : `lookPath "op"`, compte `op` connecté, pas d'invite sous `CHEZMOI_AUTOUPDATE=1`
- `.chezmoiscripts/02-install/run_onchange_after_15-install-docker.sh.tmpl` — modèle d'opt-in par donnée
- `.github/workflows/aictx-auto-release.yml` — seul robot existant (modèle `RELEASE_PAT` : **non** repris, D19 choisit `GITHUB_TOKEN` + `workflow_dispatch`)
- `scripts/test_chezmoi_consistency.py` — garde « les scripts d'apply se basent sur `machine_profile` » (`:75`) : à respecter
- `scripts/test_livesync_cli.py`, `scripts/test_livesync_daemon.py`, `scripts/test_vault_git_backup.py` — à câbler dans la CI

### Shared Contracts (consume from prior sprints or PRD)

**Données chezmoi** (spec §11 ; nouvelle table `[data.livesync]` de
`.chezmoi.toml.tmpl`, écrite pour tous les profils ; le contenu de `vaults` suit
les règles « Première génération » ci-dessous, la valeur par défaut est
`vaults = []` ; l'exemple suivant est **seulement** le résultat sur un hôte sans écran
après réponse « oui » à l'invite) :
```toml
[data.livesync]
    deny = false
    build = true      # false = récepteur (LIVESYNC_BUILD=0, chien de garde sensible à l'E/S comme `REDACTED-HOST`, ou mémoire < 1 900 000 kio, D18)
    push_to = []      # hôtes SSH récepteurs poussés par ce constructeur (données, jamais code)
    vaults = [
      { name = "noxys",  path = "", mirror = true, backup = false },
      { name = "jsoyer", path = "", mirror = true, backup = false },
    ]
```
- **Conservation :** si la configuration existante contient déjà `livesync`
  (`dig "livesync" "vaults" "" .` non vide), le modèle **réémet tel quel** `deny` et `vaults`
  (y compris `backup = true` posé à la main sur `REDACTED-HOST`, ou un coffre ajouté par
  Jérôme) ; aucune invite. Test de rendu obligatoire avec `--init` et des données
  existantes ; si ce test montre que chezmoi ne réexpose pas la table au modèle de config ⇒
  **refus** (spec §2 « jamais de réparation automatique », §15 « option la plus
  restrictive ») : sprint marqué `BLOCKED`, cause consignée dans les Agent Notes,
  question posée à Jérôme ; jamais de modèle livré qui régénère `vaults = []` par
  dessus des données existantes (cela effacerait `backup = true` sans alerte) ;
  jamais de contournement par une liste d'hôtes.
- **Première génération (aucune donnée existante) :**
  - profil de paquets `base`, profils `windows`, `alpine`, `freebsd`, `mac-pro`, ou variable `CI` ⇒
    (les tests de rendu qui attendent une liste remplie s'exécutent avec `CI`
    retiré de l'environnement du sous-processus chezmoi, `env -u CI` ; un test
    dédié vérifie `CI=true` ⇒ liste vide)
    `vaults = []`, `deny = false`, sans invite ;
  - sinon `promptBoolOnce . "livesync_enable" "Installer le CLI LiveSync ?"` (défaut
    faux ⇒ `vaults = []`) ; si vrai :
    - **profil poste** (`mac-personal`, `fedora-desktop`, `fedora-atomic`, `toolbox`,
      `ubuntu-desktop`, `arch-desktop`, `omarchy`) ⇒ `noxys`, `jsoyer`, `varonis`
      avec `mirror = false` (CLI seul) ;
    - **autre profil** (sans écran, profils `daemon` permis du spec §12 : `rpi`, `debian`,
      `ubuntu-server`, `fedora-server`, `arch-server`, `arch-container` ; `alpine`,
      `freebsd`, `windows` restent à `off` forcé par `livesync-setup`) ⇒ `noxys`, `jsoyer`
      avec `mirror = true` ; **`varonis` jamais** (postes seulement, spec U14) ;
  - `backup = false` partout ; `deny = false`.
- `build` (défaut `true`) et `push_to` (défaut `[]`, entrées `^[A-Za-z0-9._@-]+$`, sinon
  ignorées avec un message) ne sont **jamais** générés autrement qu'à leur défaut :
  saisie manuelle (grille : `REDACTED-HOST` récepteur, son constructeur lui pousse la
  charge utile) ; conservés tels quels comme `vaults`.
- Les modèles lisent toujours via `dig "livesync" "vaults" list .` (une config sans
  le bloc ne casse pas le rendu). Nom invalide (hors `^[a-z0-9][a-z0-9-]{0,31}$`)
  ⇒ entrée ignorée avec un message dans le script rendu.

**Script `run_onchange_after_livesync-cli.sh.tmpl`** :
- **`deny` est évalué en premier**, avant toute garde de profil (seule exception :
  `.chezmoi.os` ∉ {linux, darwin}) : `deny = true` ⇒ le script crée `~/.config/livesync-cli/deny` (0600, contenu :
  « posé par chezmoi ») et sort en code 0 **sans aucun autre appel** ; le marqueur
  n'est jamais retiré automatiquement (retrait manuel documenté) ;
- ensuite, rendu vide (hors marqueur) si profil `alpine`, `freebsd` ou `mac-pro` ; le
  profil de paquets `base` n'est **pas** exclu : il n'a qu'une liste vide à la
  génération, et une liste saisie à la main est installée (amorçage A, spec U17/D13) ;
- `vaults` vide ⇒ aucune installation (hors marqueur), mais le contrôle « retiré de
  la liste » ci-dessous s'exécute quand même (il est fait avant toute sortie
  anticipée autre que `deny`, profil exclu et opt-out d'hôte) ;
- **`update.env`** : si la liste contient au moins une entrée valide, le script écrit
  `~/.config/livesync-cli/update.env` (0600, publication atomique) avec
  `LIVESYNC_BUILD=0|1` et `LIVESYNC_PUSH_TO="…"` depuis `build`/`push_to` ; liste vide
  ⇒ fichier non touché ;
- **propriétaire du bump** (spec §6, D15) : si une charge utile existe déjà
  (`~/.local/lib/livesync-cli/current`), que `livesync-update` est présent **et**
  que la liste contient au moins une entrée valide (hors opt-out), le script
  l'appelle **une fois avant la boucle** (Linux et macOS : reconstruction ou attente
  de poussée, bascule, redémarrage des instances actives, retour arrière, alerte,
  poussée aux récepteurs) ; les `livesync-setup` qui suivent voient « à jour » ;
- commentaires de hachage : `pin.env`, `runtime/package.json`,
  `runtime/package-lock.json`, `settings.base.json`, et les scripts
  `livesync-update`, `livesync-setup`, `livesync`, `livesync-settings`, `livesync-uninstall`,
  `vault-git-backup`, la politique `vault-gitignore`, et les modèles d'unités (`livesync-mirror@.service`,
  `vault-git-backup@.service/.timer`) (un bump relance le script) ;
- opt-out : si `~/.local/state/livesync-cli/opt-out` (hôte) existe ⇒ message
  « désinstallé volontairement », `exit 0` ; sinon, par entrée, si
  `~/.local/state/livesync-cli/opt-out.d/$name` existe ⇒ ce coffre est sauté avec
  un message, les autres sont traités (jamais `--force`) ;
- pour **chaque** entrée : mode effectif = `daemon` si `mirror = true`, Linux,
  profil hors liste poste **et**, à l'exécution, aucune des variables
  `XDG_CURRENT_DESKTOP`/`WAYLAND_DISPLAY`/`DISPLAY` ni config Obsidian (même test
  que `livesync-setup`, spec §12 « hôte sans écran ») ; sinon `cli` (avec un message
  si `mirror = true` a été ramené à `cli`) ; `~/.local/bin/livesync-setup --mode "$mode"
  --instance "$name"` + `--vault "$path"` seulement en `daemon` et si `path` non vide
  (en `cli`, `--vault` n'est jamais passé, spec §12) ; échec ⇒ message (avec le code de
  l'outil), on passe au coffre suivant, résumé final « N coffre(s) refusé(s) »
  (spec §2), `exit 0` final (ne jamais casser `chezmoi apply`) ;
- **ordre par coffre : réglages d'abord, puis `livesync-setup`** (sinon un hôte neuf
  serait installé sans amorçage ni activation, car `livesync-setup` ne fait ni
  `fetch` ni activation sans réglages et le script ne repasse qu'au prochain
  changement de contenu) ;
- si `~/.config/livesync-cli/$name/settings.json` absent **et** `op` présent et
  connecté (même test que `run_onchange_generate-secrets`) ⇒ `livesync-settings
  render --instance "$name" --from-op` (référence par défaut `LiveSync-<Nom>`,
  sprint 1) ; jamais d'invite si `CHEZMOI_AUTOUPDATE=1` ;
- si `backup = true` **et** mode effectif `daemon` **et**
  `~/.config/livesync-cli/$name/backup.env` existe ⇒ `vault-git-backup
  --install-timer --instance "$name"` ; si `backup.env` manque ⇒ rappel « lancer
  vault-git-backup init … » ;
- coffres installés mais absents de la liste (`~/.config/livesync-cli/*/instance.env`)
  et sans marqueur `opt-out.d/<n>` ⇒ message « retiré de la liste :
  `livesync-uninstall --instance <n>` » (jamais
  de désinstallation automatique, spec §7) ;
- aucune valeur secrète dans le modèle ni dans sa sortie ; **aucun nom d'hôte**.

**`.chezmoiignore.tmpl`** :
- Windows : `.local/bin/livesync`, `.local/bin/livesync-*` (dont `livesync-update`),
  `.local/bin/vault-git-backup`, `.local/share/livesync-cli` ;
- non-Linux (macOS) : `.local/bin/vault-git-backup`,
  `.local/share/livesync-cli/*.service`, `.local/share/livesync-cli/*.timer`,
  `.local/share/livesync-cli/*.path` (macOS
  garde `livesync`, `livesync-setup`, `livesync-settings`, `livesync-uninstall`,
  **`livesync-update`** (construit la charge utile des postes), `pin.env`,
  `runtime/`, `settings.base.json`) ; la ligne `.local/bin/livesync-update` de la
  liste « Linux seulement » proposée par la PR #90 n'est **pas** reprise (test).

**Amorçage des hôtes sans écran sans chezmoi** (spec U17, D13, §20 étape 3 ;
documenté dans `dot_local/bin/README.md`) : **A (recommandé)** installer chezmoi,
écrire `~/.config/chezmoi/chezmoi.toml` (`machine_profile = "debian"`,
`package_profile = "base"`, bloc `[data.livesync]` `noxys`/`jsoyer` en
`mirror = true`), `chezmoi init --apply jsoyer` ⇒ cas général (bumps, opt-out,
script `run_onchange`) ; **B (repli)** `agent-host-setup --livesync` ci-dessous,
depuis un clone à un SHA noté ; les bumps exigent une recopie.

**`agent-host-setup --livesync NAME[,NAME…]`** (amorçage B, CT sans chezmoi) : étape 9,
code de départ = hunk de la PR #90 (diff de `4bc0b148` à `e69e776a` sur
`dot_local/bin/executable_agent-host-setup`, appliqué par `git apply`), puis modifié :
**sans `--livesync`, l'étape ne fait rien** (rejet de l'installation par défaut de la
PR #90 : opt-in par hôte, CT 205 non cible, U20) ; `livesync-cli` remplacé par
`livesync-setup`/`livesync` ; optionnelle ; noms validés un par un (regex d'instance ; `varonis` refusé d'emblée, code 4, spec U14, et de toute façon refusé par `livesync-setup`) ; pour chacun
`livesync-setup --mode daemon --instance NAME` (Node : chaîne du sprint 2 ; le
`node = "lts"` de mise y suffit normalement) ; aucune option de sauvegarde (le
pousseur est `REDACTED-HOST`, géré par chezmoi) ; `--check` affiche une ligne
`livesync=<n>:<état>,…` (résumé de `livesync-setup --check`) ; réglages : comme le
CT n'a souvent pas `op`, `--livesync` installe le CLI puis affiche, par coffre, la
commande stdin **suivie** de `livesync-setup --mode daemon --instance <n>` à relancer
(idempotent : amorçage et activation se font à ce second passage) :
`op item get LiveSync-<Nom> --vault Private --fields label=uri,label=user,label=password,label=dbname,label=passphrase --reveal --format json | ssh <ct> livesync-settings render --instance <n> --from-stdin`.
Liste de copie du README (`dot_local/bin/README.md:1137-1150`) : ajouter
`livesync livesync-setup livesync-settings livesync-uninstall livesync-update
vault-git-backup` et `install -Dm644 dot_local/share/livesync-cli/* ~/.local/share/livesync-cli/`.

**Politique agents** (à documenter dans `dot_local/bin/README.md`) : hôte démon ⇒
fichiers sous le coffre (commandes base refusées sauf `--pause-daemon`, code 3) ;
poste ⇒ `livesync --instance <n> sync` avant lecture et après écriture ; `ls` → `*`
= conflit ⇒ signaler ; `put`/`rm`/`resolve` seulement sous
`LIVESYNC_WRITE_PREFIXES` (défaut `Robot Workspace/`, `21 - AI-Memory/`) ; jamais
`rm` sur une note humaine ; `rebuild`/`fetch`/`setup`/`remote-*` bloqués par
l'enveloppe ; `varonis` = coffre de travail, ne pas en copier le contenu vers les
autres coffres.

**Fixtures de test :** toute valeur factice de secret (`couchDB_PASSWORD`, `passphrase`, `couchDB_USER`) commence par `TEST-` (ex. `"passphrase": "TEST-passphrase"`) — l'invariant « Aucun secret LiveSync dans le dépôt » s'appuie dessus.

### Consumed Invariants (from INVARIANTS.md)

- Pas de démon sur un poste
- Opt-out définitif
- Aucun secret LiveSync dans le dépôt
- Aucun nom d'hôte codé ; hôte interdit
- Modes
- Tests câblés en CI

## Tasks

- [x] Test d'abord (RED) dans `scripts/test_livesync_chezmoi.py` ; les cas de rendu utilisent `chezmoi execute-template --source <racine> --override-data '<json>'` quand `chezmoi` est présent (CI l'installe), sinon `skipTest` explicite, **sauf** si `LIVESYNC_REQUIRE_CHEZMOI=1` ou `CI` est posé : chezmoi absent ⇒ échec (jamais un faux vert) ; puis implémentation.
- [x] `.chezmoi.toml.tmpl` : bloc `[data.livesync]` selon le contrat ; tests de rendu `--init` : `rpi` + `livesync_enable=true` ⇒ `noxys`, `jsoyer` en `mirror = true`, pas de `varonis` ; `mac-personal` + vrai ⇒ trois coffres en `mirror = false` ; `package_profile=base`/`mac-pro`/`CI=true` ⇒ liste vide sans invite (les autres cas rendus sous `env -u CI`) ; `package_profile=base` + `machine_profile=debian` avec un bloc `[data.livesync]` existant (amorçage A) ⇒ bloc réémis tel quel ; données existantes (coffre supplémentaire ajouté, `backup = true`, `deny = true`) ⇒ réémises à l'identique ; l'existant (`install_docker`, profils) ne change pas (diff du rendu pour un profil sans LiveSync = seulement le bloc ajouté).
- [x] Script `run_onchange_after_livesync-cli.sh.tmpl` : rendu pour chaque profil poste avec des entrées `mirror = true` ⇒ uniquement `--mode cli`, **jamais** `daemon` ni `--vault` ; `rpi` + `mirror = true` ⇒ `--mode daemon` par coffre ; `darwin` ⇒ `cli` ; liste vide ⇒ aucun appel (ni `livesync-setup` ni `livesync-update`) et `update.env` non écrit ; Windows/`mac-pro` ⇒ vide ; `package_profile=base` + `debian` + deux coffres `mirror = true` ⇒ deux `--mode daemon` (amorçage A) ; présence des hachages ; avec charge utile existante (Linux et `darwin`), `livesync-update` appelé une seule fois et avant tout `livesync-setup` (test de rendu) ; `build = false` + `push_to = ["h1"]` ⇒ `update.env` contient `LIVESYNC_BUILD=0` et `LIVESYNC_PUSH_TO="h1"` (exécution simulée), entrée `push_to` invalide ignorée ; garde opt-out avant tout appel ; `bash -n` sur le rendu ; respecte `test_chezmoi_consistency.py` (profil via `includeTemplate "machine-profile"`).
- [x] `deny = true` sur profil de paquets `base` (et `mac-pro`) ⇒ le rendu pose quand même le marqueur, aucun autre appel.
- [x] Profil `rpi` + `mirror = true` mais `DISPLAY` défini (ou `~/.config/obsidian` présent) à l'exécution ⇒ `--mode cli` et message, jamais `daemon`.
- [x] Ordre : dans le rendu, l'appel `livesync-settings render` d'un coffre précède son `livesync-setup` (test sur le journal d'argv) ; `agent-host-setup --livesync` affiche la commande de relance après la commande stdin.
- [x] Simulation d'exécution du rendu (bac à sable : faux `livesync-setup`, `livesync-settings`, `op`, `vault-git-backup` qui journalisent argv) : opt-out d'hôte ⇒ aucun appel ; `opt-out.d/noxys` seul ⇒ `jsoyer` traité, `noxys` sauté ; `deny = true` ⇒ marqueur créé, aucun appel ; `op` absent ⇒ pas de `render` ; `render` appelé avec `--from-op` sans valeur de secret en argv ; `backup = true` sans `backup.env` ⇒ pas d'`--install-timer` ; échec de `livesync-setup` sur `noxys` ⇒ `jsoyer` traité quand même, code 0 ; instance installée absente de la liste ⇒ message, aucun `livesync-uninstall`.
- [x] Aucun nom d'hôte : test textuel sur le modèle `run_onchange`, le bloc `[data.livesync]` de `.chezmoi.toml.tmpl` et `agent-host-setup` (`REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `openbot`, `orcadev`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST` (liste de l'invariant « Aucun nom d'hôte codé ; hôte interdit » ; `docker`, nom générique, n'est pas testé textuellement)) ; pas de `.chezmoi.hostname` dans le modèle `run_onchange`.
- [x] `.chezmoiignore.tmpl` : règles du contrat ; test de rendu pour `windows`, `darwin`, `linux`.
- [x] `.github/workflows/livesync-bump.yml` selon le contrat spec §12 (D19). Tests dans `scripts/test_livesync_chezmoi.py` : YAML lu par `yaml` s'il existe, sinon assertions textuelles ; `on.schedule` hebdomadaire et `workflow_dispatch` ; `permissions: {}` au niveau du workflow et exactement `contents: write`, `pull-requests: write`, `actions: write` au job ; aucune occurrence de `secrets.`, `gh pr merge`, `--auto`, `set -x` ; aucune expression `${{ … }}` dans un `run:` hormis `github.token` passé par `env:` ; motif de tag identique à `pin.env` (INVARIANTS) ; appel `livesync-update --refresh-lock` et `gh workflow run validate.yml --ref livesync/pin-bump` ; branche poussée = `livesync/pin-bump` seulement (le seul `--force-with-lease` vise cette branche, jamais `main`). Exécution simulée du script de l'étape principale (gardé inline dans le YAML ; le test l'extrait et le lance dans un bac à sable) avec faux `gh` (tags `1.0.53-cli`, `1.0.54-cli`, `1.0.55-beta1-cli`, `1.0.54-patch1-cli`), faux `git`, faux `npm` : choisit `1.0.54-patch1-cli`, réécrit `pin.env`, ouvre une PR si aucune, met à jour sinon (jamais deux) ; tag courant déjà le plus récent ⇒ aucun `git push` ni `gh pr`.
- [x] `agent-host-setup --livesync noxys,jsoyer` (étape 9 reprise de la PR #90) : option, aide, étape, ligne `--check` ; sans `--livesync`, ni `livesync-update` ni `livesync-setup` appelés (test, rejet du défaut PR #90) ; tests ajoutés à `scripts/test_agent_host_setup.py` (dry-run montre deux appels `livesync-setup --mode daemon --instance …` ; un nom invalide dans la liste ⇒ refus avant toute action ; sans l'option rien ne change). Tests existants verts.
- [x] Clé de poussée (U21) dans `scripts/test_livesync_chezmoi.py` : le README contient une ligne `authorized_keys` qui correspond à `command="/usr/(local/)?bin/rrsync -wo /[^"]*/\.local/share/livesync-cli/incoming",restrict,from="` ; toute ligne du README portant `from="…"` et `ssh-ed25519`/`ssh-rsa` porte aussi `command="/usr/(local/)?bin/rrsync -wo` (chemin absolu) ; `.chezmoiignore.tmpl` ignore `.local/share/livesync-cli/*.path` hors Linux.
- [x] `.github/workflows/validate.yml` : ajouter `python3 scripts/test_livesync_daemon.py`, `python3 scripts/test_vault_git_backup.py`, `python3 scripts/test_livesync_chezmoi.py` à l'étape « Host tool scripts » ; ajouter `[data.livesync]` (`vaults = []`, `deny = false`) à la config chezmoi factice (`:101-125`) pour que la boucle `execute-template` rende les nouveaux modèles.
- [x] `dot_local/bin/README.md` : section « Self-hosted LiveSync CLI » (rôle, coffres et ensembles par défaut, modes, profils, marqueur `deny`, disposition disque par coffre, commandes `livesync-setup/--check`, `livesync --instance`, `livesync-settings` via op ou stdin, `livesync-update` (texte de départ : section de la PR #90, corrigée : version épinglée et bump par commit, disposition `releases/current/previous`, crochet `agents-update`, récepteur `build = false` / constructeur `push_to`, clé du constructeur confinée sur le récepteur par la ligne `authorized_keys` `command="/usr/bin/rrsync -wo /home/<utilisateur>/.local/share/livesync-cli/incoming",restrict,from="<IP tailnet de REDACTED-HOST>" ssh-ed25519 …` avec vérification manuelle `test -x /usr/bin/rrsync` et repli `/usr/local/bin/rrsync` (spec §12, U21), activation locale par `livesync-incoming.path`, garde matérielle réduite à la construction), `livesync-uninstall` + `--force` pour réinstaller, `vault-git-backup init/run/--readonly-clone` (commit seul, politique `.obsidian` et copie des `data.json` avant le premier `pull` sur un clone Obsidian), garde `Varonis/`, refus Syncthing, linger, amorçage A/B des hôtes sans chezmoi, politique agents, coexistence avec `ob`) ; liste de copie CT mise à jour (dont `dot_local/share/livesync-cli/vault-gitignore`).
- [x] `docs/GENERATED_CONFIG.md` : section « LiveSync settings » (source = élément 1Password `LiveSync-<Nom>` + `settings.base.json`, cible `~/.config/livesync-cli/<coffre>/settings.json` 0600, `.bak`, surcharges par appareil, chemin stdin pour les hôtes sans `op`, rotation).
- [x] Recopier la grille de déploiement ci-dessous dans les Agent Notes avec les cases vides pour Jérôme.

## Deployment grid (manuel, Jérôme, après fusion)

- [ ] Sprint 0 (a) : diff `jsoyer/Varonis/` ↔ coffre `varonis` sans note manquante.
- [ ] Sprint 0 (b)–(c) : `Varonis/` supprimé du coffre `Jsoyer` dans Obsidian (propagé à la base `jsoyer`), retrait de `Varonis/`, `.stfolder`, `.stignore` commité dans `jsoyer/obsidian-vault`.
- [ ] Sprint 0 (d), facultatif : sauvegarde `git clone --mirror` puis `git filter-repo --path Varonis --invert-paths` + force-push par Jérôme, avant la règle anti force-push ; clones refaits.
- [ ] Sprint 0 : éléments `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis`, bases et utilisateurs CouchDB CLI créés.
- [ ] Récepteur `REDACTED-HOST` (PR #90 : son chien de garde redémarre sous l'E/S de `npm`), **avant** le canari ci-dessous : vérification manuelle `test -x /usr/bin/rrsync` sur `REDACTED-HOST` (sinon repli spec §12, chemin `/usr/local/bin/rrsync` dans `command=`) puis clé dédiée de `REDACTED-HOST` autorisée sur `REDACTED-HOST` par la seule ligne `rrsync -wo` (spec Q7, U21) ; `ssh REDACTED-HOST true` avec cette clé refusé (pas de shell) ; `livesync-update --check` sur `REDACTED-HOST` affiche `build=yes` (sinon arrêt, question à Jérôme) ; données de `REDACTED-HOST` : `noxys`, `jsoyer` en `mirror = false` et `push_to = ["REDACTED-HOST"]`, `chezmoi apply` (construction en `nice`/`ionice`) ; données `build = false` sur `REDACTED-HOST` ; `livesync-update --check` sur les deux ; release identique après une poussée ; aucun `npm` lancé sur `REDACTED-HOST` (`update.log`).
- [ ] Pi canari `REDACTED-HOST` : `chezmoi apply` → `livesync-setup --check --instance noxys` et `--instance jsoyer` verts ; note Mac → `~/vaults/noxys` ≤ 60 s ; fichier Pi → Obsidian ≤ 60 s.
- [ ] Canari 2b (**porte** : aucun autre hôte démon avant qu'elle passe) : arrêter le démon de `REDACTED-HOST`, modifier une note depuis le Mac, toucher (mtime postérieur d'au moins 60 s à l'édition du Mac, contenu ancien) la même note sur le Pi, redémarrer : la version du Mac l'emporte ou un conflit apparaît ; sinon désactiver le démon et rouvrir D6 (spec §20).
- [ ] CT 205 (`orcadev`, inclus par la PR #90) : **non cible** (U20) — aucune donnée, aucun `--livesync` ; vérifier qu'aucun `~/.local/lib/livesync-cli` n'y existe.
- [ ] CT 211, puis CT 210 et CT 207 (`openbot`) : amorçage A (chezmoi minimal, spec §20 étape 3) ou, en repli, B (`agent-host-setup --livesync noxys,jsoyer` depuis un clone à SHA noté : ____) ; réglages par stdin ; `livesync-setup --check` vert ; code 1 `linger` ⇒ commande affichée lancée en root ; même essai que le canari.
- [ ] VM 302 (`REDACTED-HOST`) : `chezmoi data` montre un profil sans écran (sinon `cli`) ; coffres ajoutés ; `chezmoi apply` ; `--check` vert ; puis `REDACTED-HOST` en récepteur (`build = false`, `rrsync` présent et clé de `REDACTED-HOST` autorisée par la ligne `rrsync -wo`, `push_to = ["REDACTED-HOST", "REDACTED-HOST"]` sur `REDACTED-HOST`, poussée vérifiée avant son `chezmoi apply`).
- [ ] Mac : trois coffres en CLI ; `livesync --instance varonis sync && livesync --instance varonis ls | head` ; aucune unité/LaunchAgent LiveSync.
- [ ] `livesync-uninstall --instance noxys --yes` puis `--instance jsoyer --yes` sur le canari, puis `chezmoi apply` ⇒ rien réinstallé ; `livesync-setup --force --instance noxys` (puis `--instance jsoyer`) ⇒ réinstallé.
- [ ] Garde `Varonis/` : `mkdir ~/vaults/jsoyer/Varonis` sur le canari ⇒ redémarrage du démon refusé (code 4, une alerte) ; dossier retiré ⇒ redémarrage OK.
- [ ] `REDACTED-HOST` (après la porte 2b) : `mirror = true` sur `noxys` et `jsoyer`, `chezmoi apply`, `livesync-setup --check` vert (démon actif) ; puis `backup = true` sur `noxys` et `jsoyer` dans ses données chezmoi ; par coffre, clé `~/.ssh/vault-backup-<coffre>_ed25519` (0600) ajoutée au seul dépôt du coffre, règle GitHub interdisant force-push/suppression sur `main`, `vault-git-backup init` (avertissements du canari lus ; rotation si un secret `.obsidian` est dans l'historique), `chezmoi apply` (minuterie), un `run`, commit visible sur GitHub (politique `.gitignore` incluse), `.obsidian/` intact hors fichiers de la politique ; sur les clones Obsidian, `data.json`/`workspace*.json` copiés avant le `pull` suivant puis remis.
- [ ] Autres clones : sous Linux `vault-git-backup --readonly-clone <chemin>`; sur macOS (`vault-git-backup` est Linux seulement, §8) : à la main `git -C <chemin> remote set-url --push origin DISABLED` (spec §20 étape 7).
- [ ] Repli `REDACTED-HOST` (spec §20 étape 9) : non exécuté par défaut ; seulement si `REDACTED-HOST` est hors service depuis plus de 72 h, en suivant la spec.
- [ ] Hôtes interdits : hôtes chezmoi ⇒ `deny = true` dans leurs données, `chezmoi apply` ⇒ marqueur `~/.config/livesync-cli/deny` ; hôtes exclus sans chezmoi (`REDACTED-HOST`, `REDACTED-HOST`, serveurs du spec §3) ⇒ marqueur posé à la main (commande spec §20 étape 8, documentée dans le README).
- [ ] Bump : réglage du dépôt « Allow GitHub Actions to create and approve pull requests » activé ; `gh workflow run livesync-bump.yml` ⇒ aucune PR si l'épinglage est à jour, sinon une PR `livesync/pin-bump` avec CI `validate.yml` lancée ; fusion manuelle seulement ; après fusion, canari `REDACTED-HOST` vérifié avant les autres hôtes.
- [ ] Pendant une construction sur `REDACTED-HOST`, `vault-git-backup run` journalise « construction en cours » et le passage suivant sauvegarde normalement.
- [ ] `varonis` : présent sur les postes seulement ; `chezmoi data` d'aucun hôte sans écran ne le liste.

## Acceptance Criteria

- [ ] `python3 scripts/test_livesync_chezmoi.py` passe en CI (chezmoi présent, aucun `skip`). _(local only so far: 67 OK, 0 skipped with `LIVESYNC_REQUIRE_CHEZMOI=1` on python3; CI not run yet — open until the PR's `validate.yml` is green)_
- [x] Aucun rendu pour un profil poste ne contient `--mode daemon`.
- [x] Aucun rendu par défaut pour un profil sans écran ne contient `varonis`.
- [x] Opt-out et marqueur `deny` respectés par le script `run_onchange` (tests d'exécution simulée).
- [x] Rendu pour le profil `mac-pro` ou avec `deny = true` : aucun appel à `livesync-setup`.
- [x] Aucun nom d'hôte du parc dans les modèles et scripts de ce sprint (test textuel).
- [x] `python3 scripts/test_agent_host_setup.py` et `python3 scripts/test_chezmoi_consistency.py` verts.
- [x] Les 6 fichiers de tests LiveSync sont lancés par `.github/workflows/validate.yml`.
- [x] La boucle `execute-template` de la CI rend tous les modèles sans erreur. _(local replica of the CI loop with the CI mock config: 106 templates, 0 errors)_
- [x] `livesync-bump.yml` : une seule PR ouverte ou mise à jour, jamais fusionnée par le robot, aucun secret ajouté ; CI de la branche lancée par `workflow_dispatch` (tests du sprint).

## Verification

- [x] `python3 scripts/test_livesync_chezmoi.py`
- [x] `python3 scripts/test_agent_host_setup.py && python3 scripts/test_chezmoi_consistency.py && python3 scripts/test_livesync_update.py && python3 scripts/test_livesync_settings.py && python3 scripts/test_livesync_cli.py && python3 scripts/test_livesync_daemon.py && python3 scripts/test_vault_git_backup.py`
- [x] `for t in test_livesync_update test_livesync_settings test_livesync_cli test_livesync_daemon test_vault_git_backup test_livesync_chezmoi; do grep -q "scripts/$t.py" .github/workflows/validate.yml || exit 1; done`
- [x] `chezmoi execute-template --source . < .chezmoiignore.tmpl >/dev/null` (avec la config factice de la CI)
- [x] `! grep -nE 'REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|openbot|orcadev|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|\.chezmoi\.hostname' .chezmoiscripts/03-configure/run_onchange_after_livesync-cli.sh.tmpl`

## Agent Notes

**Decisions**
- chezmoi DOES re-expose an existing `[data.livesync]` table to `.chezmoi.toml.tmpl` under `--init` (`chezmoi execute-template --init --config <tmp>` returns the nested `vaults`/`deny` via `dig`); tests re-emit deny/build/push_to/vaults verbatim. Not BLOCKED. Re-emission keys on `hasKey (dig "livesync" dict .) "vaults"` rather than "non-empty", so an existing `vaults = []` (answered no / CI) is kept and never re-prompted; `deny`, `build`, `push_to` are always carried over.
- `--promptBool` is matched by prompt TEXT, not by key: tests use `Install the LiveSync CLI?=true` (the spec's `livesync_enable=true` form does not match).
- Script template emits `process_vault 'name' 'path' <cli|daemon> <mirror> <backup>` literals after render-time validation (name regex, path `^/[A-Za-z0-9._/@+-]+$` or empty, no duplicates, push_to regex); invalid entries only produce a count message, no data reaches the shell. On workstation profiles and darwin the daemon code path (headless test, `--vault`, backup timer) is not rendered at all, so no `daemon` token appears in those renders.
- `update.env` is written whenever the list has a valid entry (even if all are opted out); never with an empty list. `livesync-update` is called once without `--install` only if `current` exists and at least one entry is not opted out.
- `op` readiness = `command -v op` + `op whoami </dev/null` (no prompt, same under CHEZMOI_AUTOUPDATE). When not ready, the script prints a reminder instead of rendering; it does not re-run until content changes.
- agent-host-setup: step 9 is opt-in only; the PR #90 default install of livesync-update was rejected (not applied). Bad name exit 2, `varonis` exit 4, both before any action. `--check` prints `livesync=<n>:<unit>[+settings-<state>],...` / `none` / `absent`.
- Bump workflow selects the newest tag with awk (X.Y.Z then patchN, pre-releases never match), includes the current pin in the candidate set (so "already newest" is a no-op), uses `git fetch` of the bump branch before `--force-with-lease=<branch>`. Needs actions/checkout + actions/setup-node (22) for `--refresh-lock`.
- README copy list: spec's `install -Dm644 dot_local/share/livesync-cli/*` fails on the `runtime/` directory, so the README uses `cp -R dot_local/share/livesync-cli/. ...` instead. The README had no PR #90 section nor the `:1137-1150` list (PR #90 is not merged): the LiveSync section was written fresh and the existing agent-host copy list extended.
- PyYAML test is a no-op when yaml is absent (textual assertions cover it) so CI never skips.

**Assumptions**
- (high) Messages are in English like the other scripts. (medium) `deny` marker command documented in the README is `mkdir -p ... && : > .../deny && chmod 600` (spec section 20 step 8 not readable by this sprint). (medium) "per-device overrides" in GENERATED_CONFIG.md = edit after render, reapply from `.bak` (livesync-settings has no override mechanism). [Decided 2026-12-05, D22: wording replaced by "fields forced per device ... no user override mechanism"; D21: `deny = true` in chezmoi data is the documented way, the manual marker is a fallback only.]

**Issues / out of boundary**
- `shellcheck` on agent-host-setup reports one pre-existing SC2015 info (step 8, `&& ok || warn`); not touched. Nothing outside the declared boundaries was modified. `livesync-settings --from-op` still reads `--vault Private` (read-only, sprint 1-4).
- The `CI` job runs `chezmoi init --no-tty` with CI set: LiveSync never prompts there (empty list).

**Verification (local)**: see the orchestrator summary; all 8 suites green under python3 and python 3.9; `LIVESYNC_REQUIRE_CHEZMOI=1` run: 51 tests, 0 skipped.

### Deployment grid (copied, for Jerome after merge)

- [ ] Sprint 0 (a) : diff `jsoyer/Varonis/` ↔ coffre `varonis` sans note manquante.
- [ ] Sprint 0 (b)–(c) : `Varonis/` supprimé du coffre `Jsoyer` dans Obsidian (propagé à la base `jsoyer`), retrait de `Varonis/`, `.stfolder`, `.stignore` commité dans `jsoyer/obsidian-vault`.
- [ ] Sprint 0 (d), facultatif : sauvegarde `git clone --mirror` puis `git filter-repo --path Varonis --invert-paths` + force-push par Jérôme, avant la règle anti force-push ; clones refaits.
- [ ] Sprint 0 : éléments `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis`, bases et utilisateurs CouchDB CLI créés.
- [ ] Récepteur `REDACTED-HOST` (PR #90 : son chien de garde redémarre sous l'E/S de `npm`), **avant** le canari ci-dessous : vérification manuelle `test -x /usr/bin/rrsync` sur `REDACTED-HOST` (sinon repli spec §12, chemin `/usr/local/bin/rrsync` dans `command=`) puis clé dédiée de `REDACTED-HOST` autorisée sur `REDACTED-HOST` par la seule ligne `rrsync -wo` (spec Q7, U21) ; `ssh REDACTED-HOST true` avec cette clé refusé (pas de shell) ; `livesync-update --check` sur `REDACTED-HOST` affiche `build=yes` (sinon arrêt, question à Jérôme) ; données de `REDACTED-HOST` : `noxys`, `jsoyer` en `mirror = false` et `push_to = ["REDACTED-HOST"]`, `chezmoi apply` (construction en `nice`/`ionice`) ; données `build = false` sur `REDACTED-HOST` ; `livesync-update --check` sur les deux ; release identique après une poussée ; aucun `npm` lancé sur `REDACTED-HOST` (`update.log`).
- [ ] Pi canari `REDACTED-HOST` : `chezmoi apply` → `livesync-setup --check --instance noxys` et `--instance jsoyer` verts ; note Mac → `~/vaults/noxys` ≤ 60 s ; fichier Pi → Obsidian ≤ 60 s.
- [ ] Canari 2b (**porte** : aucun autre hôte démon avant qu'elle passe) : arrêter le démon de `REDACTED-HOST`, modifier une note depuis le Mac, toucher (mtime postérieur d'au moins 60 s à l'édition du Mac, contenu ancien) la même note sur le Pi, redémarrer : la version du Mac l'emporte ou un conflit apparaît ; sinon désactiver le démon et rouvrir D6 (spec §20).
- [ ] CT 205 (`orcadev`, inclus par la PR #90) : **non cible** (U20) — aucune donnée, aucun `--livesync` ; vérifier qu'aucun `~/.local/lib/livesync-cli` n'y existe.
- [ ] CT 211, puis CT 210 et CT 207 (`openbot`) : amorçage A (chezmoi minimal, spec §20 étape 3) ou, en repli, B (`agent-host-setup --livesync noxys,jsoyer` depuis un clone à SHA noté : ____) ; réglages par stdin ; `livesync-setup --check` vert ; code 1 `linger` ⇒ commande affichée lancée en root ; même essai que le canari.
- [ ] VM 302 (`REDACTED-HOST`) : `chezmoi data` montre un profil sans écran (sinon `cli`) ; coffres ajoutés ; `chezmoi apply` ; `--check` vert ; puis `REDACTED-HOST` en récepteur (`build = false`, `rrsync` présent et clé de `REDACTED-HOST` autorisée par la ligne `rrsync -wo`, `push_to = ["REDACTED-HOST", "REDACTED-HOST"]` sur `REDACTED-HOST`, poussée vérifiée avant son `chezmoi apply`).
- [ ] Mac : trois coffres en CLI ; `livesync --instance varonis sync && livesync --instance varonis ls | head` ; aucune unité/LaunchAgent LiveSync.
- [ ] `livesync-uninstall --instance noxys --yes` puis `--instance jsoyer --yes` sur le canari, puis `chezmoi apply` ⇒ rien réinstallé ; `livesync-setup --force --instance noxys` (puis `--instance jsoyer`) ⇒ réinstallé.
- [ ] Garde `Varonis/` : `mkdir ~/vaults/jsoyer/Varonis` sur le canari ⇒ redémarrage du démon refusé (code 4, une alerte) ; dossier retiré ⇒ redémarrage OK.
- [ ] `REDACTED-HOST` (après la porte 2b) : `mirror = true` sur `noxys` et `jsoyer`, `chezmoi apply`, `livesync-setup --check` vert (démon actif) ; puis `backup = true` sur `noxys` et `jsoyer` dans ses données chezmoi ; par coffre, clé `~/.ssh/vault-backup-<coffre>_ed25519` (0600) ajoutée au seul dépôt du coffre, règle GitHub interdisant force-push/suppression sur `main`, `vault-git-backup init` (avertissements du canari lus ; rotation si un secret `.obsidian` est dans l'historique), `chezmoi apply` (minuterie), un `run`, commit visible sur GitHub (politique `.gitignore` incluse), `.obsidian/` intact hors fichiers de la politique ; sur les clones Obsidian, `data.json`/`workspace*.json` copiés avant le `pull` suivant puis remis.
- [ ] Autres clones : sous Linux `vault-git-backup --readonly-clone <chemin>`; sur macOS (`vault-git-backup` est Linux seulement, §8) : à la main `git -C <chemin> remote set-url --push origin DISABLED` (spec §20 étape 7).
- [ ] Repli `REDACTED-HOST` (spec §20 étape 9) : non exécuté par défaut ; seulement si `REDACTED-HOST` est hors service depuis plus de 72 h, en suivant la spec.
- [ ] Hôtes interdits : hôtes chezmoi ⇒ `deny = true` dans leurs données, `chezmoi apply` ⇒ marqueur `~/.config/livesync-cli/deny` ; hôtes exclus sans chezmoi (`REDACTED-HOST`, `REDACTED-HOST`, serveurs du spec §3) ⇒ marqueur posé à la main (commande spec §20 étape 8, documentée dans le README).
- [ ] Bump : réglage du dépôt « Allow GitHub Actions to create and approve pull requests » activé ; `gh workflow run livesync-bump.yml` ⇒ aucune PR si l'épinglage est à jour, sinon une PR `livesync/pin-bump` avec CI `validate.yml` lancée ; fusion manuelle seulement ; après fusion, canari `REDACTED-HOST` vérifié avant les autres hôtes.
- [ ] Pendant une construction sur `REDACTED-HOST`, `vault-git-backup run` journalise « construction en cours » et le passage suivant sauvegarde normalement.
- [ ] `varonis` : présent sur les postes seulement ; `chezmoi data` d'aucun hôte sans écran ne le liste.

### Review fix round 1 (orchestrator review, batch 4)
Code review (sonnet, diff-only): NEEDS CHANGES, no BLOCKING. The orchestrator also found that the run_onchange template lacked the literal `livesync-cli/deny` that the PRD invariant « Aucun nom d'hôte codé ; hôte interdit » greps for (it used `$CONF/deny`, so that invariant failed), and that the marker content was English: fixed (`DENY="$HOME/.config/livesync-cli/deny"`, content « posé par chezmoi »). One executor wrote the tests (red), a second one the fixes; both stopped on guard refusals (a soft block on a reset of the executor worktree, a force-push soft block triggered by test-fixture text in a Bash heredoc, a worktree-scope refusal on a test loop), so the orchestrator ran the checks, made the `--check` change in item 11 and committed.
1. Deny marker: literal path and content tests; mode 0600 in the sandbox run.
2. `livesync-bump.yml`: `actions/checkout` with `persist-credentials: false`; the token reaches git only on `fetch` and `push` through `GIT_CONFIG_COUNT/KEY_0/VALUE_0` (`http.https://github.com/.extraheader`), never argv, never echoed; the header says the bot owns `livesync/pin-bump` and `--force-with-lease` overwrites human commits there. Tests: token only on fetch/push; "nothing to commit" ⇒ no push, no `gh pr`.
3. `push_to` entries: `^[A-Za-z0-9._@][A-Za-z0-9._@-]*$` (no leading `-`, so no ssh/rsync option injection). Stricter than the spec contract regex `^[A-Za-z0-9._@-]+$` (most restrictive option, spec §15). Test with `-oProxyCommand=x`.
4. `CHEZMOI_AUTOUPDATE` non-empty: neither `op whoami` nor `livesync-settings render --from-op`; a note asks to render by hand (supersedes the decision above "same under CHEZMOI_AUTOUPDATE").
5. Vault paths with `..` segments or `//` rejected at render time.
6. `.chezmoi.toml.tmpl`: non-table `vaults` entries dropped with a `# ignored non-table entry` comment instead of aborting `chezmoi init`; extra keys quoted; existing `deny = true` without `vaults` ⇒ no prompt.
7. Rendered config parsed with `tomllib` (Python ≥ 3.11; these 3 tests skip on 3.9 only; CI's python3 runs them), including a path with a quote/backslash.
8. Vacuous tests fixed: no-prompt cases now answer yes and still get `[]`; darwin asserts the exact `cli` argument; the fake `op` prints a `TEST-` secret that must never appear; the invariant-regex test fails instead of skipping under CI/`LIVESYNC_REQUIRE_CHEZMOI`.
9. Coverage: invalid-only list (no `update.env`, no `livesync-update`); all vaults opted out (no `livesync-update`); `render` failure (setup still called, others processed, exit 0).
10. Hash comments also cover `livesync-incoming.path` and `livesync-incoming.service`.
11. `agent-host-setup --check`: `livesync=error` when `livesync-setup --check` fails without listing instances; when it fails but still lists instances (e.g. linger missing), the summary is kept with ` (check=<rc>)` (orchestrator change, test added). Hyphenated names print the same item as `livesync-settings` (`LiveSync-My-vault`).
Left open (LOW): the poste profile list is duplicated in `.chezmoi.toml.tmpl`, the run_onchange template and `livesync-setup` (a shared `.chezmoitemplates` entry would remove drift); pre-existing SC2015 (agent-host-setup step 8) and E741 (`scripts/test_agent_host_setup.py:66`) untouched; a PostToolUse formatter reformatted `scripts/test_livesync_chezmoi.py` (large diff, no behaviour change).
Verification (2026-12-04, feature tip): livesync_chezmoi 67 (py3.9: 3 tomllib skips), agent_host_setup 19, chezmoi_consistency 9, update 100, settings 33, cli 77, daemon 96, vault_git_backup 40, all OK on py3 and py3.9; local replica of the CI `execute-template` loop: 106 templates, 0 errors; CI-style `--init` render gives `vaults = []`; shellcheck clean on renders (rpi, mac-personal, fedora-desktop, deny); `bash -n`, `git diff --check`, host-name grep clean; PRD invariants: see the batch 4 entry in progress.json.
