# CLI Self-hosted LiveSync sur le parc (agents ↔ coffre Obsidian) : PRD

> **Statut : PROPOSÉ** — Build Candidate `build-candidate/livesync-cli` à poser sur
> `main` après fusion de la PR de planification (pas de tag dans la PR). Toute
> modification de périmètre passe ensuite par une décision datée en §14.

## 1. What & Why

**Problème :** les **trois** coffres Obsidian de Jérôme sont synchronisés entre ses postes par le
plugin Self-hosted LiveSync (CouchDB auto-hébergé) et sauvegardé sur GitHub. Les
agents IA et les scripts tournent surtout sur des hôtes **sans Obsidian** (Raspberry
Pi, CT 207/210/211, VM 302) : ils n'ont aujourd'hui aucun accès à jour aux
coffres, sauf un clone git qui peut être en retard et que **chaque** machine peut
pousser (plusieurs écrivains git, sans coordination avec LiveSync). `ob`
(obsidian-headless, PR #86) ne sert à rien sans abonnement Obsidian Sync.

**Résultat attendu :**
- le CLI officiel `livesync-cli` (vrtmrz/obsidian-livesync, `src/apps/cli`), construit
  depuis une version **épinglée**, installé par une commande idempotente
  (`livesync-setup`) sur les hôtes ciblés, avec réglages générés depuis 1Password
  (0600, jamais dans git ni argv ni journaux) ;
- **hôtes sans écran** : démon (`livesync-cli … daemon`, commande par défaut)
  qui maintient un **dossier coffre local** synchronisé dans les deux sens ; les
  agents lisent/écrivent ces fichiers ;
- **postes avec Obsidian + plugin** : CLI **sans démon** (le plugin reste le seul
  synchroniseur du coffre) ; les agents utilisent `livesync` (`sync`, `ls`, `cat`,
  `put`, `info`, `resolve`) sur la base locale propre au CLI, ou le dossier coffre ;
- **une seule** machine (`penelope`) pousse la sauvegarde GitHub de chaque coffre
  (commit/push périodique, un dépôt par coffre), les autres clones passent en
  lecture seule ;
- **multi-coffres** : une base CouchDB, un élément 1Password, un fichier de
  réglages, une base locale, un suffixe d'appareil et une unité par coffre ;
- mise à jour pilotée par l'épinglage (bump = commit dans ce dépôt), avec retour
  arrière automatique, alertes via `agent-alert` ;
- désinstallation **définitive** (marqueur d'opt-out respecté par chezmoi et par
  `livesync-setup`).

**Justification :** les agents ont besoin d'une mémoire partagée (dossier
`21 - AI-Memory`, `Robot Workspace`) lisible et modifiable depuis n'importe quel
hôte, sans attendre un commit git et sans ouvrir Obsidian. La sauvegarde git
multi-écrivains actuelle est une source de conflits silencieux.

## 2. Correctness Contract

**Audience :** (1) les agents IA et scripts des hôtes ciblés, qui décident de lire ou
d'écrire une note ; (2) Jérôme, qui décide d'installer/désinstaller sur un hôte,
de choisir l'hôte de sauvegarde et de résoudre les conflits signalés.

**Failure Definition (inutile) :**
- le démon s'arrête ou boucle en échec (unité `failed`, redémarrages répétés) sans
  alerte (la mesure fine du retard de synchro est un suivi, §20) ;
- `livesync cat` renvoie sur un poste un contenu **périmé** (antérieur à la dernière
  révision présente sur CouchDB) parce que `sync` n'a pas été lancé (contrat d'usage
  non documenté) ;
- l'installation échoue sur un Pi (Node absent ou trop ancien, compilation native)
  sans message **actionnable** (= nommant la cause et la commande ou l'option qui la
  corrige, ex. « nodejs < 22.22 et mise absent : installer mise ») ;
- `chezmoi apply` réinstalle ce que `livesync-uninstall` a retiré.

**Danger Definition (nuisible) :**
- **fuite** de la phrase de chiffrement (E2EE) ou des identifiants CouchDB : dépôt,
  argv (`ps`), journaux, sortie de `--check`, rapports `fleet`, sauvegarde GitHub
  (le dossier `.livesync/` ou le `settings.json` commité dans le coffre) ;
- **perte de données** : un `rebuild` (écrase la base distante depuis un coffre
  local) ou un `fetch --force` lancé sur un coffre non vide ; un démon démarré sur
  un dossier non vide **sans base locale** (copie, restauration, Syncthing), dont le
  scan initial pousse de vieux fichiers « plus récents par mtime » (avec une base
  existante, l'amont compare à l'état de la base : hypothèse vérifiée au canari,
  grille §20 étape 2b) ;
- **deux synchroniseurs du même dossier** sur un poste (plugin + démon CLI) :
  boucles d'écriture, doublons de conflits ;
- `vault-git-backup` qui force-pousse ou commite la suppression de `.obsidian/` ;
- un agent qui `resolve`/`rm` une note humaine par erreur.

**Risk Tolerance :** un refus est préférable à une réponse fausse. Toute situation
ambiguë (coffre non vide sans base, démon actif pendant une commande base, conflit
git) ⇒ arrêt avec code non nul et message, jamais de « réparation » automatique.
Le code non nul appartient à l'outil appelé (`livesync-setup`, `vault-git-backup`…) ;
seul le script chezmoi `run_onchange` fait exception : il ne casse jamais
`chezmoi apply` (code 0 final), mais affiche pour chaque coffre refusé le message
et le code de l'outil, puis un résumé final « N coffre(s) refusé(s) » ; le refus
reste visible et rien n'est « réparé ».

**Uncertainty Policy :** voir §15.

## 3. Context Loaded

**Décisions de Jérôme (2026-12-01, non rediscutées) :** U1 usage = agents/scripts
lisent et écrivent des notes ; U2 garder `ob` (obsidian-headless) ; U3 cibles = Pi
`penelope`, `looping`, `diabolo` (+ `satanas` à voir), CT d'agents, `fedora-pve`
(précisé par U8/U10),
postes Linux/macOS, Windows plus tard ; U4 postes avec Obsidian + plugin = CLI
**sans** démon, hôtes sans écran = CLI + démon ; U5 **une** machine pousse la
sauvegarde GitHub ; U6 construction depuis la source à une version épinglée.

**Réponses de Jérôme (2026-12-01, 2e tour, décisions) :** U7 pousseur de la
sauvegarde = **`penelope`** (toujours allumé, déjà hôte démon) ; `satanas` =
repli **manuel** seulement si `penelope` est durablement hors service (> 72 h ; ligne lente,
pas une cible) ; U8 `satanas` n'est **pas** une cible (seule dérogation : le repli §20 étape 9, possible uniquement si `satanas` est alors « sans écran » au sens §12) ; U9 **trois coffres** : une
base CouchDB par coffre, un élément 1Password par coffre
`op://Private/LiveSync-<Nom>` (champs `uri`, `user`, `password`, `dbname`,
`passphrase`), réglages 0600 + base locale + suffixe d'appareil par coffre, unité
modèle `livesync-mirror@<coffre>.service`, donnée chezmoi = **liste** de coffres
par machine (nom, chemin local, miroir oui/non) ; sauvegarde poussée par coffre
depuis `penelope` ; U10 cibles sans écran exactes : CT 207, CT 211, VM 302,
`diabolo`, `looping`, `penelope`, plus **CT 210** (ajouté le 2026-12-01, U15) ;
postes Linux/macOS avec Obsidian = CLI seul ;
`ovh-noxys` (`vps-noxys-ovh`) **retiré** (VPS de production, §7) ; U11 Node ≥ 22.22
via le **gestionnaire de paquets du système d'abord** (brew/dnf/apt — dépôt distro
ou NodeSource déjà configuré — /pacman), vérification de version, repli sur mise
(installé s'il manque), même quand mise est déjà présent.

**Réponses de Jérôme (3e tour) :** U12 coffres = **Noxys**, **Jsoyer**, **Varonis** ;
éléments 1Password `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis` ; instances
et unités en minuscules (`livesync-mirror@noxys`) ; Varonis est probablement un coffre
**de travail** (données de l'employeur) ⇒ l'ensemble de coffres de chaque hôte est
explicite. **U14 (décidé)** : `varonis` = **postes seulement**, jamais sur un hôte
sans écran ni un hôte d'agents pour l'instant (ni sur un VPS), **appliqué par
`livesync-setup`** (refus code 4 hors poste détecté, quelle que soit la source :
chezmoi, saisie manuelle ou `agent-host-setup`) ; ensemble sans
écran = `noxys` + `jsoyer` sur CT 207, CT 210, CT 211, VM 302, `diabolo`,
`looping`, `penelope` (U15 : CT 210 ajouté). Conséquence : `varonis` n'a pas de sauvegarde `vault-git-backup`
(`init` exige un hôte démon) ; sa sauvegarde reste celle d'aujourd'hui, hors PRD. U13 l'hébergement des agents pourrait passer sur un VPS Contabo
et Proxmox s'arrêter : aucune liste d'hôtes dans les scripts ni les unités, les
cibles ne sont que des données par hôte (§20 « Évolution prévue »).

**Défauts retenus (anciennes questions, réversibles sans changer le code) :**
- sauvegarde : une **clé de déploiement par dépôt**, détenue par l'utilisateur Unix
  courant de `penelope` (risque accepté, §10) ;
- CouchDB : l'URL est le champ `uri` de l'élément (joignable par le tailnet) ; un
  **utilisateur CouchDB dédié par coffre** pour les appareils CLI, créé au sprint 0 ;
- préfixes d'écriture des agents : `Robot Workspace/` et `21 - AI-Memory/`, identiques
  pour les trois coffres, surchargeables par la clé `LIVESYNC_WRITE_PREFIXES` de `instance.env` (§11 ; aucune variable d'environnement n'est lue) ;
- Syncthing : vérifié et coupé au sprint 0 s'il touche encore un des dossiers.

**Vocabulaire :** une *instance* = un *coffre* ; son nom `<coffre>` sert partout
(`--instance <coffre>`, répertoires, unité, élément 1Password).

**Amont (vérifié le 2026-12-01 via `gh api` sur `vrtmrz/obsidian-livesync`) :**
- Dernière version : release `1.0.53` (2026-11-30) ; tag dédié **`1.0.53-cli`** →
  commit `43cc575f90106cc301e2a3264356bef7b531311c` (même commit que `1.0.53`).
  Les tags `*-cli` existent pour chaque version (`1.0.52-cli` →
  `5070b67beae3…`) : **épinglage = tag `*-cli` + SHA vérifié**.
- `src/apps/cli/package.json` : `self-hosted-livesync-cli` `1.0.53-cli`,
  `engines.node >= 22.22`, `main: dist/index.cjs`, dépendances d'exécution
  `pouchdb-adapter-leveldb` (module natif LevelDB), `chokidar 6`, `werift`.
- Construction (README) : `npm install` à la racine du dépôt amont (workspaces,
  `@vrtmrz/livesync-commonlib` figé par le lockfile), `npm run build -w
  self-hosted-livesync-cli` → `src/apps/cli/dist/index.cjs` (+ morceaux hachés).
- Pas de paquet npm publié. Image Docker `ghcr.io/vrtmrz/livesync-cli:<tag>-cli`
  disponible (écartée, D3).
- Usage : `livesync-cli <database-path> [--settings f] [--vault p] [--interval N]
  [--verbose] <commande>`. Commandes : `daemon` (**défaut** : scan miroir puis
  synchro continue CouchDB ↔ dossier via flux `_changes` et chokidar), `sync`
  (un cycle), `mirror [vault]` (un scan, **ne propage pas les suppressions**),
  `ls` (`path\tsize\tmtime\trev[*]`, `*` = conflit), `cat`, `cat-rev`, `pull`,
  `pull-rev`, `push`, `put` (stdin), `info`, `rm`, `resolve <path> <rev>`,
  `setup <setupURI>`, `remote-*`, `init-settings`, `rebuild --force`,
  `fetch --force`, `p2p-*`.
- **« Use one CLI process at a time for each database directory »** (README) : la
  base LevelDB est exclusive. Conséquence : pendant que le démon tourne, aucune
  commande base (`cat`, `put`, `ls`…) sur le même répertoire base (D6).
- Exclusions par défaut : entrées cachées (`.git`, `.obsidian`, `.livesync`) et
  répertoires `*-livesync-v2*` ne sont pas synchronisés.
- `deploy/install.sh` (236 l.) : `npm install` + build dans le clone, charge utile
  préparée dans un répertoire temporaire (`npm install --omit=dev`), test
  `node dist/index.cjs --help` puis lecture d'une base temporaire (module natif chargé), échange atomique sous `~/.local/lib/livesync-cli`,
  enveloppe `~/.local/bin/livesync-cli` (`exec node …`, node **pris dans le PATH**),
  unité `livesync-cli.service` dont `ExecStart` = `livesync-cli <vault>` (base =
  coffre, mode compatibilité, réglages dans `<vault>/.livesync/settings.json`),
  `enable --now`. Pas de launchd, pas de service Windows, pas d'instance, l'ancienne
  charge utile est supprimée (pas de retour arrière).
- `deploy/livesync-cli.service` : `Type=exec`, `Restart=on-failure`,
  `RestartSec=10`, `TimeoutStartSec=300`, `LimitNOFILE=65536`,
  `WantedBy=default.target`.
- Réglages (`settings.json`, même format que le plugin, cf. `docs/settings.md`
  amont) : `couchDB_URI/USER/PASSWORD/DBNAME`, `encrypt`, `passphrase` **en
  clair**, `isConfigured`, plus des clés qui doivent être **identiques** à celles des
  autres appareils (`usePathObfuscation`, `idDerivationVersion/Key`, paramètres de
  chunks…) et une clé **propre à l'appareil** `deviceAndVaultName`. Un
  `settings.json` reconstruit à partir de 5 champs ne suffit donc pas (D4).

**Dépôt dotfiles (`origin/main` @ `4bc0b148`) :**
- Modèle des piles d'agents : `*-setup` / `*-uninstall` / `update-*` /
  `agentsvc` (`dot_local/bin/executable_agentsvc:1-40`, cibles `moshi|orca|cursor|
  herdr|t3|paseo|happy`), liste Linux-seulement dans `.chezmoiignore.tmpl:265-305`,
  tests `scripts/test_*.py` lancés par `.github/workflows/validate.yml:47-71`.
  `scripts/test_t3_paseo.py:446` et `scripts/test_happy_setup.py:85` lisent
  `agentsvc` : ne pas les casser.
- **CT d'agents (Proxmox `multibox`) : pas de chezmoi.** Les scripts sont copiés
  depuis un clone (`dot_local/bin/README.md:1137-1150`) ; CT 211 `paseo`
  (primaire, toujours allumé), 210 `t3code`, 205 `orcadev` (démarrés à la demande).
  `agent-host-setup` (309 l.) installe mise + agents ; mise y fournit `node =
  "lts"` (`dot_local/share/agent-host/mise-agents.toml`).
- `ob` : mise sur les CT, `npm install -g` dans `~/.npm-global` sur les Pi
  (`dot_local/bin/executable_obsidian-update:1-20`) — donc un Node ≥ 22 existe
  déjà sur les Pi qui ont `ob`, d'origine inconnue (Q4). Règle du dépôt (consignée dans la mémoire projet de Jérôme, restituée ici) : profils
  Debian/RPi légers, **pas** de mise ni de chaînes d'outils dans
  `Aptfile_debian`/`Aptfile_rpi`.
- Opt-in par machine : `install_docker` dans `.chezmoi.toml.tmpl:101-112`
  (`promptBoolOnce`, `false` en profil `base`, liste `$desktopProfiles` `:103`).
- Secrets générés : `dot_local/bin/executable_dotfiles-generated-config` (verrou
  `flock`, `stage`/`publish` atomiques 0600, sauvegarde `.before-chezmoi-…`, aucun
  secret dans les journaux), déclenché par
  `.chezmoiscripts/03-configure/run_onchange_generate-secrets.sh.tmpl` seulement si
  `op` est présent et connecté ; doc `docs/GENERATED_CONFIG.md`. Les documents
  1Password sont déjà utilisés (`op document get --vault Private "SSH Config"`).
- Désinstallation définitive : modèle PR #89 (**ouverte**, non fusionnée) —
  marqueur `~/.local/state/install-ai/opt-out/<cli>`, unités ignorées par
  `.chezmoiignore.tmpl` via `stat` du binaire (pas `lookPath`, PATH minimal
  d'autoupdate). Ce PRD reprend la technique sans dépendre de #89.
- `agent-alert` (Linux seulement sur `main`) ; migration Telegram en cours
  (`docs/tasks/infra/feature/2026-11-24_1757-telegram-migration/`, ajoute
  `--category`) : ce PRD appelle `agent-alert` **sans** `--category` (défaut
  `agents`), compatible avant/après.
- `linger` : modèle `executable_cursor-setup:342-345`
  (`sudo loginctl enable-linger`).
- Portabilité (mémoire projet) : scripts macOS sur bash 3.2 / Python 3.9 d'origine
  (pas de `declare -A`, `${x,,}`, `mapfile`, `&>>`, tableau vide sous `set -u` sans
  `${a[@]+…}` ; Python : `from __future__ import annotations`, pas de `X | Y` à
  l'exécution) ; tests stdlib, sans réseau.

**Coffres et sauvegarde GitHub (lecture `gh api`, aucun contact avec la session
`noxys-obsidian-vault-b0`) :**
- `noxys-eu/noxys-obsidian-vault` (privé, `.obsidian/` commité, dossiers
  `00 - Inbox` … `21 - AI-Memory`, `Robot Workspace`, scripts `tools`) ; commits de
  Jérôme et de `cursor[bot]`. Cloné ici sous
  `~/Documents/Github/noxys-eu/noxys-obsidian-vault` (référencé par
  `dot_claude/commands/sync-roadmap.md:19`).
- `jsoyer/obsidian-vault` (privé, `Jsoyer/`, `Varonis/`, `.stfolder`/`.stignore`
  ⇒ Syncthing a été utilisé). Coffres LiveSync (U12) et dépôt de sauvegarde :
  `noxys` → `noxys-eu/noxys-obsidian-vault` ; `jsoyer` → `jsoyer/obsidian-vault` ;
  `varonis` → aucun par défaut (son contenu est aujourd'hui dans un sous-dossier
  `Varonis/` de `jsoyer/obsidian-vault` ; pas de sauvegarde par ce PRD, U14 ; sort
  du dossier `Varonis/` : Q1).
- **Aucune tâche de sauvegarde git du coffre dans ce dépôt** (`grep -ri
  'obsidian|vault|git-backup'` hors docs) : la sauvegarde actuelle est manuelle ou
  hors dépôt. Ce PRD crée `vault-git-backup`.

**Cibles (U10) et correspondance `fleet.yml`** (`dot_local/share/fleet/fleet.yml`) :

| Hôte | Nom `fleet.yml` | chezmoi | Mode |
| --- | --- | --- | --- |
| `penelope` (Pi master, **hôte de sauvegarde**) | `penelope` | oui | daemon + `vault-git-backup` |
| `looping`, `diabolo` (Pi) | `looping`, `diabolo` | oui | daemon |
| CT 211 (Paseo) | hors `fleet.yml` | non (`agent-host-setup`) | daemon |
| CT 210 (`t3code`, démarré à la demande : le démon rattrape au démarrage) | hors `fleet.yml` | non (`agent-host-setup`) | daemon |
| CT 207 | **à confirmer** (absent du dépôt, Q2) | à confirmer | daemon |
| VM 302 | **à confirmer** (hypothèse `fedora-pve`, Q2) | à confirmer | daemon |
| Postes Linux/macOS avec Obsidian (`omarchy-macbookpro`, `fedora-rawhide`, `jerome-soyers-macbook-pro-14`, `-mac-mini-m6`, `-macmini-m4`, `-macmini-intel`) | idem | oui | cli (jamais de démon) |
| `satanas` | `satanas` | oui | **non cible** (U8) ; repli manuel de sauvegarde |
| `vps-noxys-ovh` (ovh-noxys) | `vps-noxys-ovh` | — | **exclu** (§7) |
| `docker`, `noxysdevbot`, `vmi3622893`, `bbh-network` | idem | — | exclus |
| `gha-runner` | `gha-runner` | — | **exclu** (code tiers, §10) |
| Mac de travail (`mac-pro`, géré employeur) | — | — | exclu |
| CT 205, `synapse` | — | — | non cibles (absents de U10/U15) |
| Windows (`desktop-*`, `tablet-*`) | — | — | plus tard (§7) |

## 4. Success Metrics

| Métrique | Actuel | Cible | Mesure |
| --- | --- | --- | --- |
| Hôtes cibles (§3) avec `livesync-setup --check` vert | 0 | 100 % des hôtes confirmés allumés | `livesync-setup --check` par hôte (grille §20) |
| Délai note modifiée sur un poste → visible dans le coffre d'un hôte démon | ∞ (git manuel) | ≤ 60 s (flux `_changes`) | essai manuel horodaté (grille §20) |
| Machines qui poussent le dépôt du coffre | toutes celles qui ont un clone | 1 | `git remote get-url --push origin` = `DISABLED` ailleurs |
| Secrets LiveSync dans le dépôt, argv, journaux | non mesuré | 0 | tests (faux `node`, faux `op`), invariants §13 |
| Réinstallation après `livesync-uninstall` | n/a | 0 | test d'opt-out + `chezmoi apply` sur un hôte |
| Démon actif sur un profil poste | n/a | 0 | test du modèle chezmoi + garde de `livesync-setup` |

## 5. User Stories

GIVEN un Pi `rpi` dont les données chezmoi listent les coffres `noxys` et `jsoyer` avec
`mirror = true`, les éléments `LiveSync-Noxys` et `LiveSync-Jsoyer` présents et `op` connecté
(sinon réglages poussés par stdin, §10)
WHEN `chezmoi apply` passe
THEN `livesync-settings render` écrit deux réglages 0600 (depuis `op`), puis
`livesync-setup` installe le CLI épinglé une fois, amorce chaque coffre vide par `fetch`, active
`livesync-mirror@noxys.service` et `livesync-mirror@jsoyer.service`, et `livesync-setup --check --instance
<coffre>` est vert pour chacun.

GIVEN un agent sur le CT 211 (démon actif)
WHEN il écrit `~/vaults/<coffre>/21 - AI-Memory/notes.md`
THEN la note apparaît dans Obsidian sur le Mac en moins d'une minute.

GIVEN un Mac `mac-personal` avec Obsidian + plugin et un coffre listé (`mirror` ignoré sur un poste)
WHEN un agent lance `livesync --instance <coffre> sync` puis `livesync --instance <coffre> cat "Robot Workspace/todo.md"`
THEN il lit la dernière version, et aucun démon LiveSync n'existe sur ce Mac.

GIVEN un hôte démon
WHEN un agent lance `livesync cat x.md` pendant que le démon tourne
THEN la commande sort en code 3 avec « démon actif : lire le fichier dans
<vault> ou relancer avec --pause-daemon ».

GIVEN `livesync-uninstall --instance noxys` (ou `--all`) lancé sur `looping`
WHEN `chezmoi apply` repasse (même après un bump de version épinglée)
THEN rien n'est réinstallé tant que `livesync-setup --force --instance <coffre>`
(ou, après `--all`, `livesync-setup --clear-host-opt-out`) n'a pas été lancé à la main.

GIVEN l'hôte de sauvegarde `penelope` (U7) et 3 notes modifiées depuis le dernier passage
WHEN `vault-git-backup@.timer` se déclenche
THEN un commit `vault: backup <host> <date>` est poussé sur `main` sans
`--force`, et `.obsidian/` n'est jamais supprimé du dépôt.

GIVEN un conflit `git pull --rebase` sur l'hôte de sauvegarde
WHEN la sauvegarde tourne
THEN le rebase est annulé, rien n'est poussé, `agent-alert` signale l'hôte et le
fichier, et le passage suivant réessaie.

## 6. Acceptance Criteria

- [ ] `dot_local/share/livesync-cli/pin.env` épingle `LIVESYNC_TAG=1.0.53-cli` et `LIVESYNC_COMMIT=43cc575f90106cc301e2a3264356bef7b531311c` ; `livesync-setup` refuse (code 4) une construction ou une archive dont le commit ≠ `LIVESYNC_COMMIT`.
- [ ] Trois coffres (ou plus) coexistent sur un hôte : un répertoire de réglages, une base, une unité `livesync-mirror@<coffre>`, un élément 1Password `LiveSync-<Nom>` et un suffixe d'appareil par coffre ; aucun ne lit les fichiers d'un autre.
- [ ] `livesync-setup --mode cli|daemon --instance NAME [--vault PATH]` est idempotent, tourne sur bash 3.2 (macOS) et bash 5, n'installe jamais de démon sur macOS ni sur un profil poste (§12).
- [ ] Node (U11) : `LIVESYNC_NODE` (surcharge) → `node` du gestionnaire de paquets du système (installé ou mis à jour via brew/dnf/apt/pacman, `sudo -n` sur Linux, si la version candidate est ≥ 22.22) → mise (`mise install node@22`, mise lui-même installé s'il manque, binaire vérifié SHA-256) ; version vérifiée à chaque étape ; le chemin absolu retenu est figé dans `releases/<release>/node-path`, lu par l'enveloppe (aucune dépendance au PATH à l'exécution).
- [ ] Charge utile versionnée `~/.local/lib/livesync-cli/releases/<release>/`, lien `current`, ancienne version conservée, test de démarrage avant bascule, retour arrière automatique si le test échoue.
- [ ] `livesync-settings render` écrit `~/.config/livesync-cli/<coffre>/settings.json` en 0600 (répertoire 0700) depuis l'élément 1Password `LiveSync-<Nom>` (5 champs) ou stdin, fusionné avec le modèle non secret `settings.base.json`, valide les champs obligatoires, impose `deviceAndVaultName=<hôte>-<coffre>-cli`, `isConfigured=true`, et ne journalise jamais une valeur.
- [ ] Aucune commande ne reçoit de secret en argument ; le setup URI n'est jamais passé en argv.
- [ ] `livesync` (enveloppe) refuse `rebuild`, `init-settings`, `setup`, `remote-*` (code 2) ; `fetch` seulement via `livesync-setup` sur coffre vide ; commandes base refusées (code 3) quand le démon de l'instance est actif, sauf `--pause-daemon`.
- [ ] Sur un poste, deux commandes base simultanées de la même instance sont sérialisées par le verrou d'instance (attente ≤ 120 s puis code 3), jamais exécutées en parallèle.
- [ ] Hôte interdit (donnée `livesync.deny = true` ⇒ marqueur `~/.config/livesync-cli/deny`) : `livesync-setup` code 4 même avec `--force`, script chezmoi n'installe rien ; aucun nom d'hôte dans les scripts ni les unités (test).
- [ ] Arrêt en échec du démon ⇒ alerte `agent-alert` (≤ 1 / 6 h / instance), sans valeur de réglage.
- [ ] Mode démon (Linux) : unité utilisateur `livesync-mirror@<instance>.service` (`UMask=0077`, `NoNewPrivileges=yes`, `Restart=on-failure`), `linger` activé, amorçage `fetch` seulement si le coffre est vide ; coffre non vide sans base ⇒ refus.
- [ ] `update-livesync-cli` (seul propriétaire **automatique** du bump sous Linux : le script chezmoi l'appelle avant `livesync-setup` quand une charge utile existe et que la liste n'est pas vide ; seule exception, l'action manuelle explicite `livesync-setup --from-bundle TAR`) reconstruit quand `pin.env` change, teste, bascule, redémarre les instances, revient en arrière et alerte en cas d'échec ; minuterie hebdomadaire `Persistent=true`.
- [ ] `livesync-uninstall` arrête/désactive les unités, retire la charge utile (portée : `--instance N` ne retire que ce qui appartient à N (unité `livesync-mirror@N`, avec `--purge` sa config et sa base) ; la charge utile partagée `~/.local/lib/livesync-cli/`, le modèle d'unité et `update-livesync-cli.timer` ne sont retirés qu'avec `--all` ou quand il ne reste aucun `~/.config/livesync-cli/<m>/instance.env` avec m ≠ N (sans `--purge`, l'`instance.env` de N est conservé mais ne compte pas) ; tests : désinstaller un coffre sur deux laisse l'autre actif ; désinstaller le dernier coffre retire la charge utile) ; l'enveloppe `livesync`, fichier géré par chezmoi/le clone, reste et sort en code 1 « non installé »), conserve coffre et base sauf `--purge`, écrit `~/.local/state/livesync-cli/opt-out.d/<instance>` (`--instance N`) ou `~/.local/state/livesync-cli/opt-out` (`--all`, §11) ; `livesync-setup` et le script chezmoi respectent ces marqueurs.
- [ ] `agentsvc status|update|restart|logs livesync` fonctionne ; les tests existants qui lisent `agentsvc` restent verts.
- [ ] chezmoi : `[data.livesync]` = liste `vaults` (`name`, `path`, `mirror`) en opt-in (liste vide par défaut, toujours vide en profil `base`, `alpine`, `freebsd`, Windows et `mac-pro`) ; sur un profil poste `mirror` est ignoré (CLI seul) ; script `run_onchange` qui, pour chaque coffre, rend les réglages par `livesync-settings` seulement si `settings.json` est absent et `op` connecté, puis appelle `livesync-setup` ; la minuterie de sauvegarde n'est rendue que pour les coffres marqués `backup = true` dans les données de l'hôte (seulement sur `penelope`) ; aucun nom d'hôte dans les scripts ni les unités.
- [ ] `agent-host-setup --livesync NAME[,NAME…]` prépare chaque coffre en mode démon sur un CT (sans chezmoi : CLI installé, commande de réglages par stdin affichée) ; amorçage et activation au second passage `livesync-setup --mode daemon --instance N` (§20 étape 3) ; la liste de copie du README inclut les nouveaux scripts.
- [ ] `vault-git-backup` : un seul hôte (`penelope`), une instance par coffre (`vault-git-backup@<coffre>.timer`, un dépôt GitHub par coffre), verrou par coffre, `git add` sans entrées cachées, entrées cachées suivies restaurées depuis `HEAD`, `pull --rebase` puis `push` sans `--force`, conflit ⇒ annulation + alerte ; `--readonly-clone PATH` pose `pushurl = DISABLED`.
- [ ] Tous les nouveaux tests sont lancés par `.github/workflows/validate.yml`.

## 7. Non-Goals

- **Windows** : pas de service Windows amont ni de script PowerShell ; suivi
  ultérieur (§20). Les scripts sont ignorés sur Windows.
- **Démon macOS (LaunchAgent)** : tous les Mac du parc sont des postes avec
  Obsidian (U4 : pas de démon sur un poste). Hors périmètre tant
  que macOS n'est jamais « sans écran » (§12) ; un Mac sans écran demanderait une
  nouvelle décision (redéfinition de §12 + LaunchAgent).
- **Suppression de `ob`** (obsidian-headless) : gardé tel quel (U2).
- **Serveur CouchDB** (installation, sauvegarde, utilisateurs) : hors dépôt ; le
  PRD documente seulement ce qu'il attend (URL = champ `uri` de l'élément, joignable depuis le tailnet).
- **Image Docker** amont : écartée (D3).
- **`ovh-noxys` (`vps-noxys-ovh`)** : VPS de **production** du produit, exposé à
  Internet, peu de développement dessus ; y déposer le contenu des coffres, les
  identifiants CouchDB et la phrase E2EE élargirait le rayon d'impact pour peu
  d'usage. À revoir seulement si des agents de développement y tournent, et alors
  en CLI seul avec un unique coffre dédié.
- **`satanas`** : pas une cible (U8) ; repli de sauvegarde par bascule manuelle
  seulement (§20).
- **Retrait automatique d'un coffre sorti de la liste chezmoi** : le script le
  signale ; `livesync-uninstall --instance <coffre>` reste manuel.
- **Résolution automatique des conflits LiveSync** : jamais faite par nos scripts ;
  politique d'usage pour les agents seulement (§12).
- **Intégration `fleet`** (verbes, rapports) : aucune ; `fleet` ne voit pas
  LiveSync. La liste blanche des verbes de `fleet-agent` est inchangée.
- **Migration du contenu** entre coffres (dont l'extraction de `Varonis/` hors de
  `jsoyer/obsidian-vault`) : hors périmètre.
- **Modification du plugin Obsidian** ou de ses réglages sur les postes.

## 8. Technical Constraints

- **Shell** : bash compatible 3.2 pour tout script déployé sur macOS
  (`livesync-setup`, `livesync`, `livesync-uninstall`) ; `vault-git-backup` et
  `update-livesync-cli` sont Linux seulement mais suivent la même règle.
- **Python** : `livesync-settings` en stdlib, Python ≥ 3.9 (Mac d'origine, Pi
  Debian 12 = 3.11) ; tests `unittest`, sans réseau ; `test_livesync_cli` et `test_livesync_daemon` :
  faux `op`/`node`/`npm`/`git`/`systemctl` dans un `PATH` de bac à sable ;
  `test_vault_git_backup` : vrai `git` sur des dépôts locaux temporaires (§16).
- **Node** ≥ 22.22 ; construction amont `npm ci` (lockfile) — pas `npm install`
  qui pourrait réécrire le lockfile. **Exception unique** : les dépendances
  d'exécution de la charge utile sont installées par `npm install --omit=dev
  --no-package-lock` à partir de `src/apps/cli/package.json` (méthode de
  `deploy/install.sh` amont : ce paquet n'a pas de lockfile propre) ; risque de
  dérive de versions mineures accepté, borné par le test `--help` avant bascule ; `--ignore-scripts` refusé seulement si le
  module natif LevelDB en a besoin (à vérifier au sprint 1, consigné dans les
  Agent Notes).
- **Ressources Pi** : la construction du monorepo peut demander > 1 Go de RAM.
  `livesync-setup --from-bundle <tar>` installe une charge utile construite
  ailleurs (même `LIVESYNC_COMMIT`, `dist/` est du JavaScript indépendant de
  l'architecture ; `node_modules` de production réinstallés localement pour le
  module natif).
- **Node (U11)** : ordre fixe — (1) `LIVESYNC_NODE` (surcharge explicite) ;
  (2) gestionnaire de paquets du système, **toujours après lecture de la version
  candidate, installé seulement si elle est ≥ `NODE_MIN`** : macOS `brew info
  --json=v2 node` puis `brew install node` (ou `brew upgrade node`) ; Fedora
  `dnf info nodejs` puis `sudo -n dnf install -y nodejs` ; Debian/Ubuntu/Pi
  `apt-cache policy nodejs` puis `sudo -n apt-get install -y nodejs` (dépôt distro
  ou NodeSource **déjà configuré** ; nos scripts n'ajoutent pas de dépôt) ; Arch
  `pacman -Si nodejs` puis `sudo -n pacman -S --needed nodejs` ;
  `sudo -n` refusé (pas de sudo sans mot de passe) ⇒ étape sautée ; (3) mise :
  `mise install node@22` puis `mise where node@22` ; si `mise` est absent,
  installation du binaire officiel dans `~/.local/bin/mise` (dernière release
  GitHub, SHA-256 vérifié contre `SHASUMS256.txt`, même méthode que
  `.chezmoiscripts/03-configure/run_onchange_after_install-mise-tools.sh.tmpl`).
  Chaque candidat n'est retenu que s'il est ≥ `NODE_MIN` ; l'étape (2) est tentée
  **même si mise est présent**. `--no-node-install` : détection seule (CI, tests).
- **Disposition sur disque** (toutes plateformes) :
  - `~/.local/lib/livesync-cli/{src/<tag>,releases/<release>,current}` ;
  - `~/.local/bin/livesync` (enveloppe gérée par le dépôt) ;
  - `~/.config/livesync-cli/<instance>/{settings.json,instance.env}` (0700/0600) ; `backup.env` (0600) sur l'hôte de sauvegarde seulement ;
  - `~/.local/share/livesync-cli/<instance>/db/` (0700) ;
  - `~/.local/state/livesync-cli/{opt-out,opt-out.d/<instance>,update.log,settings.lock,<instance>.lock,<instance>.alerted}` (+ `backup-<instance>.{lock,log}` sur l'hôte de sauvegarde) ;
  - coffre démon par défaut `~/vaults/<instance>` (surchargeable).
- **systemd** : unités utilisateur seulement (pas de `--system`, pas de sudoers) ;
  élévations, toutes en `sudo -n` (jamais d'invite, échec ⇒ avertissement ou repli) :
  `loginctl enable-linger` (comme `cursor-setup`) et l'installation du paquet
  `nodejs` par le gestionnaire de paquets du système quand un candidat ≥ `NODE_MIN`
  existe (U11, aucun dépôt ajouté).
- **CT sans chezmoi** : tout passe par les scripts copiés depuis un clone ; aucun
  chemin de code ne suppose chezmoi.
- **Pas de nouvelle dépendance** hors pile existante (Node, npm, git, op, systemd,
  mise) ; le paquet `nodejs` du système est une décision de Jérôme (U11).

## 9. Architecture Decisions

| # | Décision | Coût de retour | Alternatives | Raison |
| --- | --- | --- | --- | --- |
| D1 | Construire depuis la source au tag `*-cli` + SHA épinglés dans `pin.env` | Bas | `main` amont (instable), dernière release au fil de l'eau | Reproductible, bump = commit relu, rollback = revenir au tag précédent |
| D2 | Installateur **à nous** (`livesync-setup`) inspiré de `deploy/install.sh`, pas l'appel direct | Moyen | Appeler `install.sh` | `install.sh` : base = coffre (réglages **dans** le coffre ⇒ risque de commit du secret dans la sauvegarde git), pas d'instance, node pris dans le PATH, supprime l'ancienne version, `npm install` non figé, `enable --now` même sur un poste, Linux seulement |
| D3 | Pas de Docker | Bas | Image `ghcr.io/vrtmrz/livesync-cli` | Docker est opt-in (`install_docker`), absent des Pi légers ; volumes + UID compliquent les agents |
| D4 | Réglages = **élément 1Password par coffre** `LiveSync-<Nom>` (5 champs secrets, U9) + **modèle non secret commun** `dot_local/share/livesync-cli/settings.base.json` (clés identiques sur tous les appareils : chiffrement, `usePathObfuscation`, `idDerivation*`, découpage), recopié une fois des réglages du plugin (sprint 0, Q3) | Moyen | Document 1Password contenant tout `settings.json` ; setup URI | Décision U9 ; les 5 champs seuls ne fixent pas les clés communes ⇒ modèle versionné, relu en PR, sans secret ; le setup URI passerait en argv |
| D5 | Une instance par coffre (`--instance <coffre>`, unité `livesync-mirror@.service`, `vault-git-backup@.timer`) | Bas | Une seule instance fixe | Trois coffres (U9) |
| D6 | Hôte démon : les agents travaillent sur **les fichiers** du coffre ; commandes base refusées tant que le démon tourne | Bas | Deuxième base CLI sur le même hôte | LevelDB exclusif (« one CLI process at a time ») ; une deuxième base doublerait disque et trafic |
| D7 | Poste : CLI avec **sa propre base** (appareil distinct `<hôte>-<coffre>-cli`), jamais de démon ; garde dans le modèle chezmoi **et** dans `livesync-setup` | Bas | Démon sur un dossier séparé | U4 ; le plugin reste seul synchroniseur du coffre Obsidian |
| D8 | Node : gestionnaire de paquets du système d'abord, puis mise (installé s'il manque) ; chemin absolu figé par release | Moyen | Runtime privé épinglé (tarball nodejs.org) ; ajout automatique du dépôt NodeSource | Décision U11 ; aucun dépôt tiers ajouté par nos scripts ; version contrôlée (≥ 22.22) à chaque étape |
| D9 | Sauvegarde GitHub : **`penelope`** seul (U7), une instance `vault-git-backup@<coffre>.timer` horaire par coffre, dossier coffre = arbre git ; hôte désigné par la donnée chezmoi `backup = true` de ses coffres (aucun nom d'hôte codé) ; les autres clones `pushurl = DISABLED` | Moyen | Plugin obsidian-git sur un poste ; sauvegarde depuis CouchDB ; `satanas` | Toujours allumé, déjà démon ; indépendant de Proxmox ; bascule vers `satanas` = déplacer `backup = true` (repli manuel) |
| D10 | Désinstallation définitive par marqueur d'hôte `~/.local/state/livesync-cli/opt-out` ou par coffre `opt-out.d/<instance>` | Bas | `chezmoi forget` | Même technique que PR #89 ; survit aux bumps (`run_onchange` relancé) |
| D11 | Unités écrites par `livesync-setup`/`vault-git-backup` depuis des modèles de `~/.local/share/livesync-cli/`, **pas** gérées comme cibles chezmoi | Bas | Unités dans `dot_config/systemd/user/` | Un seul propriétaire (CT sans chezmoi) ; chezmoi ne recrée jamais une unité désinstallée |
| D12 | Alertes via `agent-alert` sans `--category` | Bas | Notification propre | Compatible avant/après migration Telegram |

## 10. Security Boundaries

- **Auth model :** CouchDB par identifiant/mot de passe (dans `settings.json`) ;
  E2EE par phrase de chiffrement. Défaut (U12, sprint 0) : un **utilisateur CouchDB
  dédié aux appareils CLI par coffre**, membre de la seule base de ce coffre, distinct de celui du
  plugin ⇒ révocable sans toucher aux postes. La phrase E2EE, elle, est commune :
  compromettre un hôte CLI = lire tout le coffre. D'où l'exclusion des serveurs
  exposés (VPS de production `vps-noxys-ovh`, `gha-runner`). Un coffre = une base
  CouchDB = un élément 1Password : la fuite des réglages d'un coffre n'expose pas
  les autres coffres.
- **Trust boundaries :**
  - Entrée non fiable : contenu des notes (venant de CouchDB ou d'agents), noms de
    fichiers (espaces, accents, `..`) ⇒ toujours passés en argument séparé, jamais
    interprétés par un shell ; `livesync` refuse un chemin contenant `..` ou absolu.
  - Élément 1Password : 5 champs validés (non vides, `uri` en `http(s)`) puis
    fusionnés avec `settings.base.json` avant publication ; échec ⇒ ancien
    fichier conservé.
  - Paquets système et binaire mise : seulement depuis les dépôts déjà configurés
    de l'hôte, ou la release GitHub officielle de mise vérifiée par SHA-256.
  - Code amont : seulement au SHA épinglé ; `npm ci` sur le lockfile amont.
  - `gha-runner` exécute du code tiers : **jamais** de réglages LiveSync dessus
    (donnée `deny = true`, grille §20).
- **Data sensitivity & dissémination :**

  | Secret | Où il vit | Protection |
  | --- | --- | --- |
  | `couchDB_PASSWORD`, `passphrase` | 1Password (élément `LiveSync-<Nom>`, champs `password`/`passphrase`) ; `~/.config/livesync-cli/<instance>/settings.json` sur chaque hôte | 0600 / répertoire 0700, publication atomique par `livesync-settings`, `umask 077` (exception : l'amorçage `fetch --write-settings` du sprint 2 réécrit le fichier par l'amont, puis `chmod 0600` vérifié) ; jamais dans le coffre (D2), jamais dans git |
  | Base locale (contenu **déchiffré**) | `~/.local/share/livesync-cli/<instance>/db/` | 0700 ; exclue des sauvegardes git |
  | Coffre en clair | `~/vaults/<instance>` | 0700 ; seul l'hôte de sauvegarde le commite |
  | Clé de push GitHub | hôte de sauvegarde seulement | **clé de déploiement** en écriture limitée au dépôt du coffre (défaut retenu) plutôt que `GITHUB_TOKEN` |

  - Le transfert vers un hôte sans `op` (Pi, CT) passe par **stdin** :
    `op item get LiveSync-<Nom> --vault Private --fields label=uri,label=user,label=password,label=dbname,label=passphrase --reveal --format json | ssh <hôte> livesync-settings render --instance <coffre> --from-stdin`
    — jamais par argument, fichier temporaire hors 0600, ni variable d'environnement
    exportée.
  - `livesync-setup --check` affiche `uri=<schéma://hôte>` (sans identifiants),
    `dbname`, `encrypt=true|false`, `passphrase=set|missing` ; jamais une valeur.
  - Journaux : `livesync-cli` n'est jamais lancé avec `--debug` par nos unités ;
    `update.log` ne contient que versions et codes retour.
  - Masquage : `livesync-settings` n'affiche jamais une valeur et n'écrit que sous
    `~/.config/livesync-cli/` (plus son verrou `~/.local/state/livesync-cli/settings.lock`,
    vide) ; jamais dans le coffre ; `vault-git-backup` refuse de
    commiter un fichier contenant la phrase ou le mot de passe (garde « canari » :
    recherche de la valeur exacte dans **tout l'index** à `init` — un résultat
    bloque `init` (code 4) jusqu'à rotation du secret et purge de l'historique — puis,
    à chaque `run`, dans les fichiers ajoutés ou modifiés par le commit ; un fichier
    inchangé depuis `HEAD` a donc déjà été contrôlé).
- **Tenant isolation :** une instance = un coffre = un fichier de réglages = une
  base ; aucune instance ne lit les réglages d'une autre. Le dossier coffre d'un
  hôte démon est accessible aux agents du même utilisateur Unix seulement.
- **Hôte de sauvegarde (`penelope`, U7) :** il détient le coffre en clair (comme tout hôte
  démon) **et** une clé de déploiement en écriture. Règle : aucun code tiers
  exécuté automatiquement (CI, runners) ; les agents de l'utilisateur Unix de
  l'hôte **peuvent lire la clé** (même utilisateur) : risque **accepté** car ils
  lisent déjà tout le coffre et la règle GitHub ci-dessous limite la clé à l'ajout
  de commits (récupérables par `git revert`) ; alternative plus stricte :
  utilisateur Unix dédié à la sauvegarde (non retenue par défaut). Clé en
  fichier 0600 hors du coffre, une par dépôt
  (`~/.ssh/vault-backup-<coffre>_ed25519`), limitée au seul dépôt de ce coffre ; `main` de ce dépôt protégé par une règle GitHub interdisant
  force-push et suppression (sprint 0) : une clé volée ne peut qu'ajouter des
  commits. `vault-git-backup init` refuse un remote contenant des identifiants
  (`https://user:…@`, code 4).
- **Rotation :** fuite suspectée ⇒ changer le mot de passe CouchDB (utilisateur
  dédié), régénérer l'élément 1Password `LiveSync-<Nom>`, relancer `livesync-settings render`
  partout ; changer la phrase E2EE impose un `rebuild` depuis **un** poste (procédure
  amont : `docs/settings.md` de vrtmrz/obsidian-livesync, section « Passphrase », et
  README CLI, section « Rebuild »), jamais depuis nos scripts.
- **Revue :** toute modification de `livesync-setup` (élévations `loginctl` et
  gestionnaire de paquets) passe
  par une PR relue (fusion sur `main` = déploiement par `chezmoi-autoupdate`).

## 11. Data Model

**Access Patterns :**
1. Agent sur hôte démon : lecture/écriture de fichiers sous `~/vaults/<instance>`
   (secondes, fréquent) ; le démon propage en < 60 s.
2. Agent sur poste : `livesync sync` puis `cat`/`ls`/`put`/`info` (base CLI), puis
   `sync` après écriture ; quelques fois par heure, parfois plusieurs agents en même
   temps ⇒ sérialisés par le verrou d'instance (LevelDB exclusif ; chaque commande
   dure quelques secondes).
3. `livesync-setup` / `update-livesync-cli` : lecture `pin.env` + `instance.env`
   (rare).
4. `vault-git-backup` : parcours git du coffre de l'hôte de sauvegarde, horaire.
5. chezmoi : lecture `[data.livesync]` à chaque apply (horaire).

**Entités :**
- **Pin** (`dot_local/share/livesync-cli/pin.env`, format `CLE=valeur`, lisible
  par `.` en bash 3.2) : `LIVESYNC_REPO=https://github.com/vrtmrz/obsidian-livesync`,
  `LIVESYNC_TAG`, `LIVESYNC_COMMIT`, `NODE_MIN=22.22.0`.
- **Modèle de réglages** (`dot_local/share/livesync-cli/settings.base.json`, non
  secret, commun aux coffres) : clés partagées entre appareils ; ne contient
  jamais `couchDB_*`, `passphrase` ni `deviceAndVaultName` (test).
- **Instance** (`~/.config/livesync-cli/<instance>/instance.env`, 0600) :
  `LIVESYNC_MODE=cli|daemon`, `LIVESYNC_VAULT=<chemin absolu>` (obligatoire en
  `daemon` ; en `cli`, vide ou informatif, jamais passé à Node),
  `LIVESYNC_DB=<chemin absolu>`, `LIVESYNC_INTERVAL=` (vide = flux `_changes`),
  `LIVESYNC_WRITE_PREFIXES=` (séparateur `:`, vide = défaut §2).
  Nom d'instance : `^[a-z0-9][a-z0-9-]{0,31}$`.
- **Réglages** (`settings.json`, format plugin) : `settings.base.json` + champs de
  l'élément `LiveSync-<Nom>` (`uri`→`couchDB_URI`, `user`→`couchDB_USER`,
  `password`→`couchDB_PASSWORD`, `dbname`→`couchDB_DBNAME`,
  `passphrase`→`passphrase`) + surcharges `deviceAndVaultName=<hostname
  court>-<coffre>-cli` (*hostname court* = sortie de `hostname -s`), `isConfigured=true`,
  `usePluginSync=false` (pas de synchro de personnalisation depuis le CLI).
- **Données chezmoi** :
  ```toml
  [data.livesync]
      # liste vide = rien d'installé ; une entrée par coffre (U12)
      vaults = [
        { name = "<coffre>", path = "", mirror = true, backup = false },
      ]
      # name  : ^[a-z0-9][a-z0-9-]{0,31}$ (= instance, élément LiveSync-<name>)
      # path  : vide = ~/vaults/<name> en daemon ; en cli, information seulement (jamais passé à --vault)
      # mirror: true = démon livesync-mirror@<name> (hôte sans écran seulement), false = CLI seul
      # backup: true = cet hôte pousse la sauvegarde GitHub de ce coffre (penelope seulement, U7, sauf repli §20 étape 9)
      deny = false  # true = hôte interdit (marqueur ~/.config/livesync-cli/deny, rien installé)
  ```
- **Ensembles de coffres par défaut (U12)** : hôte sans écran = `noxys`, `jsoyer`
  (`mirror = true`) ; poste = `noxys`, `jsoyer`, `varonis` (`mirror = false`, `path = ""`
  généré ; en `cli` le chemin n'a aucun effet, saisie manuelle facultative pour
  information) ; `varonis` jamais sur un hôte sans écran (U14) ; `backup = false` partout
  à la génération ; `backup = true` est une **saisie manuelle** dans les données de
  `penelope` pour `noxys` et `jsoyer` (§20 étape 6), jamais un défaut généré. Correspondance élément : nom
  d'instance avec initiale en majuscule (`noxys` → `LiveSync-Noxys`).
- **Marqueurs d'opt-out** (contenu : date + raison) : `~/.local/state/livesync-cli/opt-out` (hôte entier, écrit par
  `livesync-uninstall --all`) ou `~/.local/state/livesync-cli/opt-out.d/<instance>`
  (un coffre, écrit par `livesync-uninstall --instance N`) ; un coffre est
  « désinstallé volontairement » si l'un des deux existe ; les autres coffres ne
  sont pas touchés par le marqueur d'un coffre.

**Justification :** fichiers plats `KEY=value` lisibles en bash 3.2 sans `jq` ;
JSON seulement là où l'amont l'impose ; un répertoire par instance = isolation
triviale.

## 12. Shared Contracts

- **Modes** (par coffre) : exactement `off`, `cli`, `daemon`. Correspondance avec
  les données chezmoi : coffre absent de `vaults` ⇒ `off` ; `mirror = false` ⇒
  `cli` ; `mirror = true` ⇒ `daemon` sur un hôte sans écran, ramené à `cli` sur un
  poste **et** sur tout hôte qui n'est pas « sans écran » au sens ci-dessous (profil
  non poste mais écran ou config Obsidian détectés) : le script chezmoi fait le même
  test que `livesync-setup` et passe `--mode cli` avec un message.
- **Définitions** : *Clé de version* `<release>` = `<tag>-<12 premiers caractères de LIVESYNC_COMMIT>` (`LIVESYNC_RELEASE`, calculée depuis `pin.env`) : un changement de tag **ou** de commit donne un nouveau dossier `releases/<release>`, donc `previous` reste un retour arrière valide. *`--check` vert* = code de sortie 0 **et** lignes `version=` =
  tag épinglé, `node=` ≥ `NODE_MIN`, `settings=0600`, `passphrase=set`,
  `opt_out=no` ; en `daemon` en plus `unit=active`, `linger=yes`,
  `update_timer=active`. *Hôte sans écran* = profil hors liste poste **et** aucune des
  variables `XDG_CURRENT_DESKTOP`/`WAYLAND_DISPLAY`/`DISPLAY` **et** aucune config
  Obsidian (`~/.config/obsidian`, `~/Library/Application Support/obsidian`,
  `~/.var/app/md.obsidian.Obsidian`) ; macOS n'est jamais « sans écran ».
  *Coffre vide* = répertoire absent ou sans aucune entrée autre que `.git`.
  *Base vide* = répertoire `LIVESYNC_DB` absent ou ne contenant aucun fichier
  (base jamais ouverte) ; *base existante* = toute autre situation.
  *À jour* (poste) = `livesync sync` réussi juste avant la lecture.
  *Périmé* = antérieur à la dernière révision de la note présente sur CouchDB.
- **Aucun nom d'hôte codé en dur** (scripts, unités, modèles) : les cibles, les
  coffres par hôte et le pousseur de sauvegarde sont **uniquement** des données
  chezmoi par hôte (`[data.livesync]`) ou des arguments d'`agent-host-setup`.
  Un hôte sans coffre dans ses données n'installe rien (opt-in).
- **Hôtes interdits** (sur Linux et macOS seulement, les autres OS n'ayant rien d'installé ; code tiers, production exposée : `gha-runner`,
  `vps-noxys-ovh`, serveurs du §3) : donnée par hôte `livesync.deny = true` ⇒ le
  script chezmoi écrit le marqueur `~/.config/livesync-cli/deny` et n'installe
  rien ; `livesync-setup` refuse (code 4, **même avec `--force`**) tant que ce
  marqueur existe ; seul un humain le retire.
- **Profil exclu** : `mac-pro` (Mac de travail géré employeur, §3 ; nom de
  profil, pas d'hôte) ⇒ liste de coffres ignorée par le modèle chezmoi et `livesync-setup` code 4 quand `chezmoi
  data` donne ce profil.
- **Profils poste** (jamais de démon ; `mac-pro` y figure pour la garde mais est
  de toute façon exclu) : `mac-personal`, `mac-pro`,
  `fedora-desktop`, `fedora-atomic`, `toolbox`, `ubuntu-desktop`, `arch-desktop`,
  `omarchy`. Profils où `daemon` est permis : `rpi`, `debian`, `ubuntu-server`,
  `fedora-server`, `arch-server`, `arch-container` (Linux + systemd). `alpine`,
  `freebsd`, `windows` : `off` forcé. Hôte **sans chezmoi** (CT 205/210/211) :
  profil inconnu, compté hors liste poste ; les contrôles écran et config
  Obsidian s'appliquent seuls. Tous les postes sont gérés par chezmoi (§3), donc
  la garde de profil les couvre tous.
- **CLI `livesync-setup`** :
  `livesync-setup [--mode cli|daemon] [--instance N] [--vault P] [--interval S]
  [--no-node-install] [--from-bundle TAR] [--make-bundle OUT] [--force] [--dry-run]` ;
  `livesync-setup --check [--instance N]` (sans `--instance` : toutes les
  instances présentes, une section par instance) ; `--mode` omis ⇒ mode déjà
  enregistré dans `instance.env`, sinon `cli` ; codes : 0 ok, 1 échec, 2 usage,
  4 refus de sécurité (poste + daemon, coffre non vide sans base, opt-out sans
  `--force` ou marqueur d'hôte sans `--clear-host-opt-out`, marqueur `deny`, profil `mac-pro`, commit amont ≠ `LIVESYNC_COMMIT`, coffre réservé aux postes (`varonis`) hors poste, U14). Sortie `--check` : une ligne `clé=valeur` par contrôle
  (`version=`, `node=`, `mode=`, `unit=active|inactive|absent` (`absent` au sprint 1), `settings=0600`,
  `uri=` (sans identifiants), `dbname=`, `encrypt=true|false`,
  `passphrase=set|missing` (`settings=missing` si absent), `vault=`,
  `opt_out=yes|no` ; sprint 2 ajoute `linger=yes|no`, `update_timer=active|absent`).
- **`livesync-uninstall`** : `[--instance N|--all] [--purge] [--yes]` (ni `--instance` ni `--all` ⇒ code 2) ; codes 0,
  1, 2 ; ne touche jamais le dossier coffre ; écrit le marqueur `opt-out.d/<N>`
  (`--instance`) ou `opt-out` (`--all`) ; `livesync-setup --force --instance N`
  retire **seulement** `opt-out.d/<N>` ; si le marqueur d'hôte existe, il sort en
  code 4 « hôte désinstallé (--all) : lancer d'abord `livesync-setup
  --clear-host-opt-out` » ; `livesync-setup --clear-host-opt-out` (manuel, sans
  autre option) retire le seul marqueur d'hôte (réactivation explicite de l'hôte
  entier), code 0 ; aucun chemin automatique ne l'appelle.
- **Enveloppe `livesync`** :
  `livesync [--instance N] [--pause-daemon] <commande> [args…]` → `<node
  absolu> ~/.local/lib/livesync-cli/current/dist/index.cjs <db> --settings
  <settings> [--vault <vault> : commande `daemon` (unité) et `mirror`, mode `daemon` seulement] <commande> …` lancé en **processus enfant** (pas
  `exec`, pour que le `trap` libère le verrou ; code de sortie propagé) ; seul
  `--daemon-exec` utilise `exec` (sprint 2). Commande `daemon` appelée directement
  (hors `--daemon-exec`) : code 2 dans tous les modes (seule l'unité lance le
  démon). Interdites (code 2) : `rebuild`,
  `fetch`, `init-settings`, `setup`, `remote-add|rm|set|activate|export`,
  `p2p-host`. Commandes base avec démon actif ⇒ code 3. Sans démon (poste), les
  commandes base sont **sérialisées** par un verrou par instance
  (`~/.local/state/livesync-cli/<instance>.lock`, `mkdir` atomique, portable macOS ;
  attente ≤ 120 s puis code 3) car LevelDB est exclusif. Le même verrou est pris
  par `--daemon-exec` pendant toute la vie du démon et par `--pause-daemon`
  (arrêt de l'unité, prise du verrou, commande, libération, redémarrage ; à partir
  du sprint 2, sans unité `livesync-mirror@<instance>` (poste, hôte `cli`) ⇒ code 2). En mode
  `cli`, `mirror` est refusé (code 4) et `--vault` n'est jamais passé : le plugin
  reste seul à écrire dans le dossier Obsidian. `put`, `rm`, `resolve` : chemin
  obligatoirement sous un préfixe de `LIVESYNC_WRITE_PREFIXES` (`instance.env`,
  défaut : `Robot Workspace/:21 - AI-Memory/`), sinon code 2. Instance par défaut : la
  seule présente, sinon `LIVESYNC_INSTANCE`, sinon code 2.
- **`livesync-settings`** : `render --instance <coffre> (--from-op [REF] | --from-stdin)`,
  `check --instance <coffre>` ; `REF` = **nom d'élément** 1Password dans le coffre `Private` (jamais une URI `op://`, refus code 2), défaut `LiveSync-<Nom>` (`<Nom>` = instance avec initiale en majuscule : `noxys` → `Noxys` ; la forme `op://Private/LiveSync-<Nom>` n'est qu'une notation de documentation),
  lue par `op item get "LiveSync-<Nom>" --vault Private --fields
  label=uri,label=user,label=password,label=dbname,label=passphrase --reveal
  --format json` (sortie lue sur un tube, jamais en argv) ; stdin = cette même
  sortie JSON ou un objet `{"uri","user","password","dbname","passphrase"}`. Champs
  obligatoires non vides : `uri` (`http`/`https`), `user`, `password`, `dbname` ;
  `passphrase` obligatoire si `settings.base.json` a `encrypt` vrai. Codes : 0, 1
  (lecture/validation), 2 usage.
- **Unité** `livesync-mirror@.service` (modèle) :
  `EnvironmentFile=%h/.config/livesync-cli/%i/instance.env`,
  `ExecStart=%h/.local/bin/livesync --instance %i --daemon-exec` (l'enveloppe
  construit la ligne `daemon` ; `--daemon-exec` réservé à l'unité),
  `Restart=on-failure`, `RestartSec=10`, `TimeoutStartSec=300`,
  `LimitNOFILE=65536`, `UMask=0077`, `NoNewPrivileges=yes`,
  `ExecStopPost=%h/.local/bin/livesync --instance %i --alert-on-exit` (alerte via
  `agent-alert` si `$SERVICE_RESULT` ≠ `success`, au plus 1 par 6 h et par
  instance), `WantedBy=default.target`.
- **`update-livesync-cli`** : `[--check] [--dry-run]` ; codes 0 (à jour ou mis à
  jour), 1 (échec, ancienne version remise) ; minuterie `update-livesync-cli.timer`
  `OnCalendar=Sun 05:30`, `RandomizedDelaySec=30m`, `Persistent=true`.
- **Hôte de sauvegarde** : donnée chezmoi par coffre `backup = true`, posée sur
  `penelope` seulement (U7, sauf repli §20 étape 9) ; pour un tel coffre en miroir, le script chezmoi lance
  `vault-git-backup --install-timer --instance <coffre>` (si son `backup.env`
  existe). Aucun nom d'hôte dans les scripts ni les unités : les cibles et le
  pousseur sont **uniquement** des données chezmoi par hôte (ou des arguments
  d'`agent-host-setup`). Bascule vers `satanas` = retirer `backup = true` sur
  `penelope` **avant** de le poser sur `satanas`.
- **`vault-git-backup`** : `run [--instance N] [--dry-run]`, `init --instance N
  --remote URL [--branch main]`, `--readonly-clone PATH`, `--install-timer
  --instance N`, `--uninstall-timer` ; message de
  commit `vault: backup <hôte> <AAAA-MM-JJTHH:MMZ>` ; codes 0, 1 (échec/conflit,
  alerte), 2 usage, 4 refus (`run` sans `backup.env`, c.-à-d. coffre non confié à cet hôte ; canari de secret ; suppression massive = au moins une de : plus de 20 fichiers suivis non cachés supprimés, plus de 10 % d'entre eux, ou disparition d'un dossier de premier niveau présent dans `HEAD` ; `init` sur un autre `origin` ou URL à identifiants ; instance non démon) ; `run` sort en code 0 silencieux si `opt-out` ou `opt-out.d/<instance>` existe (§11).
- **agentsvc** : cible `livesync` (unités `livesync-mirror@*.service`,
  `update-livesync-cli.timer`, `vault-git-backup@.timer`, portée `--user`).
- **Politique agents** (documentée, dot_local/bin/README.md) : sur poste,
  toujours `livesync sync` avant de lire et après avoir écrit ; `ls` → `*` = conflit
  ⇒ signaler, ne pas `resolve` hors des préfixes autorisés (défaut :
  `Robot Workspace/` et `21 - AI-Memory/`) ; jamais `rm` sur une note humaine.
  Sur poste, l'enveloppe l'impose (préfixes ci-dessus). Sur un hôte démon, les
  agents écrivent des fichiers : la règle n'y est que documentée — risque résiduel
  accepté, rattrapable par l'historique de la sauvegarde git (§10).

## 13. Architecture Invariant Registry

| Concept | Owner | Format/Values | Verify |
| --- | --- | --- | --- |
| Version épinglée | `pin.env` | tag `*-cli` + SHA 40 hex | `grep -qE '^LIVESYNC_COMMIT=[0-9a-f]{40}$' dot_local/share/livesync-cli/pin.env` |
| Aucun secret LiveSync dans le dépôt | §10 | pas de `couchDB_PASSWORD` avec valeur, pas de `passphrase` non vide | `git grep` (INVARIANTS.md) |
| Pas de démon sur un poste | modèle chezmoi + `livesync-setup` | liste §12 | `python3 scripts/test_livesync_chezmoi.py` |
| Opt-out définitif | `livesync-uninstall` | marqueur | `python3 scripts/test_livesync_cli.py` |
| Aucun nom d'hôte codé ; hôte interdit | données chezmoi + marqueur `deny` | `grep` des noms du §3 dans les scripts | INVARIANTS.md |
| Commandes destructrices bloquées | `livesync` | liste §12 | test + `grep` |
| Pas de `--force` git | `vault-git-backup` | — | `grep` |
| Modes | `livesync-setup` | `off cli daemon` | `grep` |

## 14. Open Questions

Tranchées le 2026-12-01 (U7–U15 et défauts du §3) : hôte de sauvegarde
(`penelope`), `satanas` (non cible), noms des coffres et format 1Password
(`LiveSync-<Nom>`, 5 champs), hôtes sans écran, source de Node, clés de
déploiement, utilisateur CouchDB par coffre, préfixes d'écriture, Syncthing.
Restent :

- [ ] **Q1 (Jérôme)** : `jsoyer/obsidian-vault` contient aujourd'hui un dossier
  `Varonis/` (données de travail) ; le coffre LiveSync `jsoyer` le contient-il, et
  faut-il le sortir du dépôt ? **hypothèse par défaut** : le coffre LiveSync `jsoyer` ne
  le contient pas (coffre `varonis` distinct). Avant `vault-git-backup init` de
  `jsoyer`, Jérôme déplace `Varonis/` hors de ce dépôt (ou confirme qu'il est dans
  le coffre `jsoyer`, et alors ce coffre n'est plus « sans données de travail » et
  sort des hôtes sans écran par défaut). En attendant, la garde de suppression
  massive de `vault-git-backup` (refus de supprimer un dossier de premier niveau
  entier présent dans `HEAD`, quel que soit le nombre de fichiers) empêche de
  commiter sa disparition.
- [ ] **Q2 (Jérôme)** : nom `fleet.yml`/tailnet de **CT 207** et de **VM 302**
  (hypothèse : VM 302 = `fedora-pve`), et s'ils sont gérés par chezmoi (sinon
  `agent-host-setup --livesync`).
- [ ] **Q3 (Jérôme, sprint 0)** : valeurs des clés communes de `settings.base.json`
  (chiffrement, `usePathObfuscation`, `idDerivation*`, découpage), à recopier une
  fois depuis les réglages du plugin. **Défaut** : valeurs par défaut de l'amont
  au tag épinglé ; `livesync-settings check` signale `base=amont-non-confirmé`
  tant que Jérôme n'a pas recopié les valeurs.
- [ ] **Q4 (technique, sprint 1)** : version `nodejs` candidate par hôte
  (`apt-cache policy nodejs` sur les Pi et CT Debian, `dnf info nodejs` sur
  Fedora) ; là où elle est < 22.22, mise prend le relais (U11) — à consigner.
- [ ] **Q5 (technique, sprint 1)** : le module natif LevelDB a-t-il un binaire
  précompilé pour linux-arm64 avec Node 22 (sinon `build-essential`/`python3`
  requis sur les Pi) ? Mesurer RAM/temps de construction sur un Pi. **Défaut** :
  pas de binaire ⇒ `npm ci` échoue, code 1, message Q5, rien installé
  automatiquement (sprint 1) ; Jérôme ajoute la dépendance ou utilise `--from-bundle`.

## 15. Uncertainty Policy

- Incertain sur un comportement amont ⇒ vérifier dans le code au SHA épinglé
  (`gh api …?ref=<commit>`), consigner dans les Agent Notes ; si impossible ⇒ choisir
  l'option la plus restrictive (refus) et le noter.
- Conflit entre l'amont `install.sh` et ce PRD ⇒ ce PRD (D2) ; conflit entre ce PRD et
  une règle de sécurité de `CLAUDE.md` (section « Security Notes » du dépôt : secrets
  par 1Password ou variables d'environnement, jamais en dur ; `private_` ⇒ 0600) ⇒ la
  règle de sécurité.
- Question ouverte non tranchée au moment d'un sprint ⇒ implémenter le défaut
  proposé en §14, rendu configurable, et le signaler dans les Agent Notes.
- Jamais d'essai réel contre le CouchDB de production dans les tests ; les essais
  réels sont la grille manuelle §20.

## 16. Verification

- **Déterministe :**
  - `python3 scripts/test_livesync_cli.py` (setup, enveloppe, réglages, opt-out,
    portabilité bash 3.2 par recherche de bash4-ismes) ;
  - `python3 scripts/test_livesync_daemon.py` (unité, amorçage, garde démon, mise à
    jour + retour arrière, agentsvc) ;
  - `python3 scripts/test_vault_git_backup.py` (vrai `git` dans un bac à sable avec
    dépôt nu local, conflit, canari, entrées cachées) ;
  - `python3 scripts/test_livesync_chezmoi.py` (rendu du modèle de données pour
    chaque profil, script `run_onchange`, `.chezmoiignore.tmpl`, liste de copie CT) ;
  - tests existants : `test_t3_paseo.py`, `test_happy_setup.py`,
    `test_agent_host_setup.py`, `test_chezmoi_consistency.py`,
    `test_generated_config.py` ;
  - `bash -n` + `shellcheck` (si présent) sur les nouveaux scripts ;
  - commandes `Verify` de `INVARIANTS.md` ; convention : toute valeur factice de
    secret dans un test commence par `TEST-`.
- **Manuel (Jérôme)** : grille §20 sur un Pi, un CT, un Mac.

## 17. Sprint Decomposition

Sprint specs : `docs/tasks/infra/feature/2026-12-01_0950-livesync-cli/sprints/` ;
suivi : `progress.json`.

**Sprint 0 (manuel, Jérôme, hors exécution d'agent)** : répondre Q1–Q3 ;
créer les éléments `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis`, les trois
bases CouchDB et un utilisateur CouchDB CLI par coffre ; couper Syncthing s'il
touche le coffre ; une clé de déploiement + une règle GitHub anti force-push par
dépôt de coffre. Les sprints 1–4 n'en dépendent que pour les essais réels.

| Sprint | Titre | Dépend de | Batch | Modèle | Parallèle avec |
| --- | --- | --- | --- | --- | --- |
| 1 | Fondations : épinglage, installateur, enveloppe, réglages, désinstallation | — | 1 | sonnet | — |
| 2 | Mode démon Linux, mises à jour, agentsvc | 1 | 2 | sonnet | 3 |
| 3 | Sauvegarde GitHub unique (`vault-git-backup`) | 1 (lit seulement `instance.env` ; le mode démon est simulé par un `instance.env` écrit à la main dans le bac à sable, aucun code du sprint 2 appelé) | 2 | sonnet | 2 |
| 4 | Intégration chezmoi, CT, CI et documentation | 1, 2, 3 | 3 | sonnet | — |

(Le sprint 4 vient en dernier : il câble chezmoi, les CT et la CI pour les scripts
des sprints 2 et 3.)

### Sprint 1 → `sprints/01-fondations-installateur.md`
**Objectif :** installer le CLI épinglé en mode `cli` sur Linux et macOS, avec
réglages 0600 et désinstallation définitive. **Effort :** L.
Crée `pin.env`, `settings.base.json`, `livesync-setup`, `livesync`, `livesync-settings`,
`livesync-uninstall`, `scripts/test_livesync_cli.py` ; modifie
`.github/workflows/validate.yml`.

### Sprint 2 → `sprints/02-demon-linux-mises-a-jour.md`
**Objectif :** mode démon (unité modèle, amorçage sûr, garde LevelDB), mises à jour
avec retour arrière, cible agentsvc. **Effort :** M.

### Sprint 3 → `sprints/03-sauvegarde-github.md`
**Objectif :** `vault-git-backup` par coffre sur un seul hôte (`penelope`), clones
en lecture seule.
**Effort :** M.

### Sprint 4 → `sprints/04-integration-chezmoi-ct-docs.md`
**Objectif :** opt-in chezmoi, garde poste, CT via `agent-host-setup`, CI, docs.
**Effort :** M.

## 18. Execution Log

Rempli pendant l'exécution (`progress.json`).

## 19. Learnings

Rempli après les sprints (`/compound`).

## 20. Déploiement et suivis (hors dépôt)

**Grille de déploiement (manuelle, après fusion des 4 sprints)** — recopiée et
remplie dans `sprints/04-integration-chezmoi-ct-docs.md` :
1. Sprint 0 fait (Q1–Q3 ; éléments `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis`).
2. Pi canari (`looping`) : `chezmoi apply` → `livesync-setup --check --instance
   <coffre>` vert pour chaque coffre ; note créée sur le Mac visible dans
   `~/vaults/<coffre>` en ≤ 60 s ; fichier écrit sur le Pi visible dans Obsidian en
   ≤ 60 s.
   2b. Arrêter le démon du canari, modifier une note depuis le Mac, toucher (mtime
   postérieur d'au moins 60 s à l'édition du Mac, contenu ancien) la même note sur le Pi, redémarrer : la version du Mac
   doit l'emporter ou un conflit doit apparaître ; sinon désactiver le démon et
   rouvrir la décision D6.
3. CT 211 : `agent-host-setup --livesync noxys,jsoyer`, réglages par stdin, puis
   second `livesync-setup --mode daemon --instance <n>` (amorçage + activation) ;
   si `--check` affiche `linger=no` (pas de `sudo -n`), `loginctl enable-linger
   <utilisateur>` lancé à la main en root (`pct exec`/console) avant de juger le
   `--check` (vert exige `linger=yes`, aucune dérogation) ;
   même essai ; puis CT 210, CT 207
   et VM 302 (Q2), `diabolo`.
4. Mac : `noxys`, `jsoyer`, `varonis` en CLI ; `livesync --instance <coffre> sync` puis `livesync
   --instance <coffre> ls | head` ; aucune unité/LaunchAgent LiveSync.
5. `livesync-uninstall --instance noxys --yes` puis `--instance jsoyer --yes` sur le canari, puis `chezmoi apply` ⇒ rien de réinstallé ;
   `livesync-setup --force --instance noxys` (puis `--instance jsoyer`) ⇒ réinstallé.
6. `penelope` : pour `noxys` et `jsoyer` (jamais `varonis`, U14 ; pour `jsoyer`, seulement après le sort de `Varonis/`, Q1), `vault-git-backup init`, un passage `run`, commit
   visible sur le dépôt GitHub du coffre, `.obsidian/` intact.
7. Tous les autres clones : sous Linux `vault-git-backup --readonly-clone <chemin>`; sur macOS (`vault-git-backup` est Linux seulement, §8) : à la main `git -C <chemin> remote set-url --push origin DISABLED`.
8. Hôtes interdits : sur un hôte géré par chezmoi, `livesync.deny = true` dans ses
   données puis `chezmoi apply` ⇒ marqueur `deny` ; sur les hôtes exclus **sans
   chezmoi** (§3 : `gha-runner`, `vps-noxys-ovh`, `docker`, `noxysdevbot`,
   `vmi3622893`, `bbh-network`), marqueur posé **à la main** : `mkdir -p -m 0700
   ~/.config/livesync-cli && install -m 0600 /dev/null ~/.config/livesync-cli/deny`
   (même effet : `livesync-setup` code 4) ; ces hôtes ne reçoivent de toute façon
   aucun élément `LiveSync-*`.
9. Repli `satanas` (seulement si `penelope` est hors service depuis plus de 72 h ;
   `satanas` doit alors être « sans écran » au sens §12, sinon `mirror = true` est
   ramené à `cli` et `init` refuse) : retirer
   `backup = true` sur `penelope` (si joignable), le poser dans les données de
   `satanas` **avec `mirror = true`** (dérogation à U8 prévue à U8 : `satanas`
   devient un hôte démon ordinaire le temps du repli ; aucune option de
   contournement des gardes poste/écran n'existe ; si `satanas` n'est pas « sans
   écran », le repli est impossible : sauvegarde suspendue, alerte, attente du
   retour de `penelope`), `chezmoi apply`, `init` par coffre ; jamais deux pousseurs en même
   temps ; au retour de `penelope`, opération inverse et `livesync-uninstall` sur
   `satanas`.

**Évolution prévue (sans sprint) :** l'hébergement des agents (paseo, t3code,
openbot) pourrait passer sur un VPS Contabo, l'un de Contabo/`ovh-noxys` restant
dédié au produit, et Proxmox pourrait être arrêté (CT 207/210/211 et VM 302
disparaîtraient). Comme les cibles ne sont que des données par hôte, rien n'est à
modifier dans le dépôt : le futur VPS d'agents devient une cible miroir sans
écran (`agent-host-setup --livesync …` ou données chezmoi) avec un durcissement
d'hôte exposé à Internet — réglages 0600, aucun identifiant CouchDB/admin autre
que l'utilisateur CLI du coffre, ensemble de coffres restreint au besoin des
agents (`noxys`, `jsoyer` au plus ; **jamais `varonis`**). Le VPS produit garde `deny = true`. `penelope`
reste le pousseur de sauvegarde quel que soit le sort de Proxmox.

**Suivis :** Windows (service ou tâche planifiée) ; LaunchAgent macOS (exigerait de
redéfinir « sans écran » pour macOS, §12) ; retrait automatique d'un coffre sorti de la liste chezmoi ; supervision du retard de
synchro (`livesync info` d'une note sentinelle) si le besoin apparaît.
