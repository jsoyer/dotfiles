# CLI Self-hosted LiveSync sur le parc (agents ↔ coffre Obsidian) : PRD

> **Note de report (2026-12-03, plan `2026-12-03_0952-onepassword-connect`, §20.3)** —
> ce plan n'est pas réécrit, mais à son exécution : `LiveSync-Noxys` et
> `LiveSync-Jsoyer` sont créés dans le coffre **`Infra`** (pas `Private`) et lus via
> `secret-read --item op://Infra/LiveSync-<Nom>` au lieu de
> `op item get … --vault Private` ; `LiveSync-Varonis` reste dans `Private` (jamais
> `Infra`/Connect) et n'est provisionné que depuis un poste par le transfert stdin de
> §10. Le sprint qui écrit `livesync-settings` reçoit cette consigne au moment de
> l'exécution.

> **Statut : PROPOSÉ** — Build Candidate `build-candidate/livesync-cli` à poser sur
> `main` après fusion de la PR de planification (pas de tag dans la PR). Toute
> modification de périmètre passe ensuite par une décision datée en §14.
> **Révision du 2026-12-02 (fusion de la PR #90)** : le code de la PR #90
> (`livesync-update`, crochet `agents-update`) devient la base du sprint 1 ; un seul
> propriétaire de la charge utile (`livesync-update`) et un seul chemin
> d'installation (D15–D18, revue en §21). Les décisions U7–U18 restent inchangées.
> **Révision 2 (2026-12-02, décisions U20)** : Q7–Q12 tranchées ; `REDACTED-HOST` est le
> seul constructeur arm64 et pousse aux Pi récepteurs ; bump d'épinglage proposé
> chaque semaine par une PR automatique (D19), jamais fusionnée automatiquement.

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
- **une seule** machine (`REDACTED-HOST`) pousse la sauvegarde GitHub de chaque coffre
  (commit/push périodique, un dépôt par coffre), les autres clones passent en
  lecture seule ;
- **multi-coffres** : une base CouchDB, un élément 1Password, un fichier de
  réglages, une base locale, un suffixe d'appareil et une unité par coffre ;
- mise à jour pilotée par l'épinglage (bump = commit dans ce dépôt) par **un seul**
  script, `livesync-update` (repris de la PR #90), avec retour arrière automatique,
  alertes via `agent-alert`, et poussée d'une charge utile construite ailleurs vers
  les hôtes trop fragiles pour construire (`REDACTED-HOST`) ;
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
  grille §20 étape 2b, **porte** avant tout autre hôte démon) ;
- **deux synchroniseurs du même dossier** sur un poste (plugin + démon CLI) :
  boucles d'écriture, doublons de conflits ;
- `vault-git-backup` qui force-pousse ou commite la suppression de `.obsidian/` ;
- un agent qui `resolve`/`rm` une note humaine par erreur.

**Risk Tolerance :** un refus est préférable à une réponse fausse. Toute situation
ambiguë (coffre non vide sans base, démon actif pendant une commande base, dossier
`Varonis/` ou dossier Syncthing détecté, suppression massive) ⇒ arrêt avec code non nul et message, jamais de « réparation » automatique.
Le code non nul appartient à l'outil appelé (`livesync-setup`, `vault-git-backup`…) ;
seul le script chezmoi `run_onchange` fait exception : il ne casse jamais
`chezmoi apply` (code 0 final), mais affiche pour chaque coffre refusé le message
et le code de l'outil, puis un résumé final « N coffre(s) refusé(s) » ; le refus
reste visible et rien n'est « réparé ».

**Uncertainty Policy :** voir §15.

## 3. Context Loaded

**Décisions de Jérôme (2026-12-01, non rediscutées) :** U1 usage = agents/scripts
lisent et écrivent des notes ; U2 garder `ob` (obsidian-headless) ; U3 cibles = Pi
`REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST` (`REDACTED-HOST` : tranché par U8, non cible), CT d'agents, `REDACTED-HOST`
(précisé par U8/U10),
postes Linux/macOS, Windows plus tard ; U4 postes avec Obsidian + plugin = CLI
**sans** démon, hôtes sans écran = CLI + démon ; U5 **une** machine pousse la
sauvegarde GitHub ; U6 construction depuis la source à une version épinglée.

**Réponses de Jérôme (2026-12-01, 2e tour, décisions) :** U7 pousseur de la
sauvegarde = **`REDACTED-HOST`** (toujours allumé, déjà hôte démon) ; `REDACTED-HOST` =
repli **manuel** seulement si `REDACTED-HOST` est durablement hors service (> 72 h ; ligne lente,
pas une cible) ; U8 `REDACTED-HOST` n'est **pas** une cible (seule dérogation : le repli §20 étape 9, possible uniquement si `REDACTED-HOST` est alors « sans écran » au sens §12) ; U9 **trois coffres** : une
base CouchDB par coffre, un élément 1Password par coffre
`op://Private/LiveSync-<Nom>` (champs `uri`, `user`, `password`, `dbname`,
`passphrase`), réglages 0600 + base locale + suffixe d'appareil par coffre, unité
modèle `livesync-mirror@<coffre>.service`, donnée chezmoi = **liste** de coffres
par machine (nom, chemin local, miroir oui/non) ; sauvegarde poussée par coffre
depuis `REDACTED-HOST` ; U10 cibles sans écran exactes : CT 207, CT 211, VM 302,
`REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, plus **CT 210** (ajouté le 2026-12-01, U15) ;
postes Linux/macOS avec Obsidian = CLI seul ;
`ovh-noxys` (`REDACTED-HOST`) **retiré** (VPS de production, §7) ; U11 Node ≥ 22.22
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
écran = `noxys` + `jsoyer` sur CT 207, CT 210, CT 211, VM 302, `REDACTED-HOST`,
`REDACTED-HOST`, `REDACTED-HOST` (U15 : CT 210 ajouté). Conséquence : `varonis` n'a pas de sauvegarde `vault-git-backup`
(`init` exige un hôte démon) ; sa sauvegarde reste celle d'aujourd'hui, hors PRD. U13 l'hébergement des agents pourrait passer sur un VPS Contabo
et Proxmox s'arrêter : aucune liste d'hôtes dans les scripts ni les unités, les
cibles ne sont que des données par hôte (§20 « Évolution prévue »).

**Réponses de Jérôme (4e tour, 2026-12-01, décisions) :** **U16 (ex-Q1)** :
`Varonis/` est **retiré** de `jsoyer/obsidian-vault` et du coffre LiveSync `jsoyer`
(le coffre `varonis` a sa propre base CouchDB) ; prérequis manuel du sprint 0
(§17, étapes a–d), jamais exécuté par un agent ; garde automatique (étape e) :
constante `WORK_ONLY_DIRS="Varonis"`, tout miroir et `vault-git-backup` refusent
(code 4) tant qu'un chemin `Varonis/` existe dans le coffre ou le dépôt (§12).
**U17 (ex-Q2)** : CT 207 = `openbot` (sans chezmoi) ; VM 302 = `REDACTED-HOST`
(chezmoi) ; seul `REDACTED-HOST` porte chezmoi parmi les CT/VM. Hôtes sans écran
sans chezmoi (`openbot`, CT 210, CT 211) : amorçage A **recommandé** = installer
chezmoi avec une config minimale (§20 étape 3), B = `agent-host-setup --livesync`
depuis un clone épinglé (D13). **U18 (ex-Q3)** : `settings.base.json` = valeurs
par défaut de l'amont au tag épinglé, sans marque ni contrôle « non confirmé ».

**U19 (2026-12-02, fusion de la PR #90 `feat/livesync-cli`, `e69e776a`) :** la PR #90
(non fusionnée, ouverte en parallèle de ce plan) apporte un `livesync-update` (147 l.)
et un crochet `ExecStopPost` d'`agents-update`, avec des idées absentes de ce PRD :
test de démarrage avant bascule, lien `current` échangé atomiquement, poussée
`rsync` d'une charge utile construite sur un hôte vers un hôte fragile (`REDACTED-HOST`,
dont le chien de garde redémarre sous l'E/S de `npm`), garde matérielle
(architecture, mémoire), mise à jour accrochée au passage d'`agents-update`. Ce
code est **repris comme base du sprint 1** puis ramené aux décisions ci-dessus
(épinglage, lockfile, Node, multi-coffres, opt-in) ; revue détaillée en §21,
décisions D15–D18. La PR #90 visait aussi CT 205 (`orcadev`) : **non cible** (Q8,
tranchée par U20).

**U20 (2026-12-02, décisions de Jérôme sur Q7–Q12 et le bump) :** Q7, Q8, Q10, Q11,
Q12 : défauts acceptés (clé SSH dédiée restreinte ; CT 205 `orcadev` **non cible** ;
pas de minuterie de mise à jour ; garde réduite à la construction ; écart de la copie
`/usr/local/bin` accepté). **Q9 modifiée** : le constructeur arm64 est **`REDACTED-HOST`**
(le moins chargé ; sa mémoire doit dépasser le seuil D18 de 1 900 000 kio, contrôlé
au §20 étape 2 par `livesync-update --check` → `build=yes`, sinon la grille s'arrête et
la question revient à Jérôme) ; il construit la charge utile arm64 une fois et la pousse (D17)
aux autres Pi, `REDACTED-HOST` et `REDACTED-HOST`, tous deux **récepteurs** (`build = false`) ;
les hôtes x86_64 (CT, VM 302) et les postes continuent de construire localement
(D20). `REDACTED-HOST` étant aussi l'hôte de sauvegarde, la construction tourne en basse
priorité (`nice`/`ionice`) et `vault-git-backup` saute un passage pendant une
construction (verrou `update.lock`). Le canari reste `REDACTED-HOST` (récepteur).
**Bump automatisé (D19)** : l'épinglage reste fixe, mais un workflow GitHub Actions
hebdomadaire (`.github/workflows/livesync-bump.yml`, sprint 5) détecte un nouveau tag
stable `*-cli`, régénère `pin.env` et `runtime/package-lock.json`, et ouvre ou met à
jour **une seule** PR ; Jérôme fusionne à la main ; déploiement par
`chezmoi-autoupdate`, canari `REDACTED-HOST` d'abord.

**U21 (2026-12-02, Jérôme) :** la clé de poussée de `REDACTED-HOST` est **confinée par
`rrsync`** sur chaque récepteur : `authorized_keys` = `command="/usr/bin/rrsync -wo /home/<utilisateur>/.local/share/livesync-cli/incoming",restrict,from="<IP tailnet de REDACTED-HOST>" ssh-ed25519 …`
(écriture seule, dans `incoming/` seulement : ni shell, ni lecture, ni commande
distante). L'appel distant `--activate-pushed` par SSH est **abandonné** : le
récepteur active lui-même la charge reçue (`livesync-update --activate-incoming`,
déclenché par l'unité utilisateur `livesync-incoming.path`, ou par toute exécution
de `livesync-update`) après contrôle de la release, du commit, de l'OS, de
l'architecture et du Node majeur, puis test de démarrage et bascule atomique. Le
risque « clé qui ouvre un shell » (Q7, U20) disparaît.

**Défauts retenus (anciennes questions, réversibles sans changer le code) :**
- sauvegarde : une **clé de déploiement par dépôt**, détenue par l'utilisateur Unix
  courant de `REDACTED-HOST` (risque accepté, §10) ;
- CouchDB : l'URL est le champ `uri` de l'élément (joignable par le tailnet) ; un
  **utilisateur CouchDB dédié par coffre** pour les appareils CLI, créé au sprint 0 ;
- préfixes d'écriture des agents : `Robot Workspace/` et `21 - AI-Memory/`, identiques
  pour les trois coffres, surchargeables par la clé `LIVESYNC_WRITE_PREFIXES` de `instance.env` (§11 ; aucune variable d'environnement n'est lue) ;
- Syncthing : retiré au sprint 0 (`.stfolder`/`.stignore` supprimés du dépôt
  `jsoyer`) ; `livesync-setup --mode daemon` refuse (code 4) un coffre situé dans un
  dossier Syncthing (`.stfolder` dans le coffre ou un parent jusqu'à `$HOME`, §12).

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
  autres appareils (les huit clés de `settings.base.json`, sprint 2 : `encrypt`,
  `usePathObfuscation`, `useDynamicIterationCount`, `E2EEAlgorithm`,
  `customChunkSize`, `hashAlg`, `idDerivationVersion`, `idDerivationKey`) et une clé **propre à l'appareil** `deviceAndVaultName`. Un
  `settings.json` reconstruit à partir de 5 champs ne suffit donc pas (D4).

**Dépôt dotfiles (`origin/main` @ `4bc0b148`) :**
- Modèle des piles d'agents : `*-setup` / `*-uninstall` / `update-*` /
  `agentsvc` (`dot_local/bin/executable_agentsvc:1-40`, cibles `moshi|orca|cursor|
  herdr|t3|paseo|happy`), liste Linux-seulement dans `.chezmoiignore.tmpl:265-305`,
  tests `scripts/test_*.py` lancés par `.github/workflows/validate.yml:47-71`.
  `scripts/test_t3_paseo.py:446` et `scripts/test_happy_setup.py:85` lisent
  `agentsvc` : ne pas les casser.
- **CT d'agents (Proxmox `REDACTED-HOST`) : pas de chezmoi aujourd'hui.** Les scripts sont copiés
  depuis un clone (`dot_local/bin/README.md:1137-1150`) ; CT 211 `paseo`
  (primaire, toujours allumé), 210 `t3code`, 205 `orcadev` (démarrés à la demande),
  207 `openbot` (U17).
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
- Désinstallation définitive : modèle PR #89 (fusionnée, `bc327313`) —
  marqueur `~/.local/state/install-ai/opt-out/<cli>`, unités ignorées par
  `.chezmoiignore.tmpl` via `stat` du binaire (pas `lookPath`, PATH minimal
  d'autoupdate). Ce PRD reprend la technique (sans code partagé).
- `agent-alert` (Linux seulement sur `main`) ; migration Telegram en cours
  (`docs/tasks/infra/feature/2026-11-24_1757-telegram-migration/`, ajoute
  `--category`) : ce PRD appelle `agent-alert` **sans** `--category` (défaut
  `agents`), compatible avant/après.
- `linger` : modèle `executable_cursor-setup:342-345`
  (`sudo loginctl enable-linger`) ; ce PRD tente d'abord sans sudo (§8).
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
  ⇒ Syncthing a été utilisé ; `Varonis/`, `.stfolder` et `.stignore` retirés au
  sprint 0, U16). Coffres LiveSync (U12) et dépôt de sauvegarde :
  `noxys` → `noxys-eu/noxys-obsidian-vault` ; `jsoyer` → `jsoyer/obsidian-vault` ;
  `varonis` → aucun par défaut (son contenu est aujourd'hui dans un sous-dossier
  `Varonis/` de `jsoyer/obsidian-vault`, retiré au sprint 0, U16 ; pas de
  sauvegarde par ce PRD, U14).
- **Aucune tâche de sauvegarde git du coffre dans ce dépôt** (`grep -ri
  'obsidian|vault|git-backup'` hors docs) : la sauvegarde actuelle est manuelle ou
  hors dépôt. Ce PRD crée `vault-git-backup`.

**Cibles (U10) et correspondance `fleet.yml`** (`dot_local/share/fleet/fleet.yml`) :

| Hôte | Nom `fleet.yml` | chezmoi | Mode |
| --- | --- | --- | --- |
| `REDACTED-HOST` (Pi master, **hôte de sauvegarde**, **constructeur arm64**, U20) | `REDACTED-HOST` | oui | daemon + `vault-git-backup` ; `push_to = ["REDACTED-HOST", "REDACTED-HOST"]` |
| `REDACTED-HOST` (Pi) | `REDACTED-HOST` | oui | daemon, **récepteur** (`build = false`, poussé par `REDACTED-HOST`, U20) |
| `REDACTED-HOST` (Pi, chien de garde sensible à l'E/S, canari) | `REDACTED-HOST` | oui | daemon, **récepteur** (`build = false`, poussé par `REDACTED-HOST`, D17) |
| CT 211 (Paseo) | hors `fleet.yml` | non ⇒ amorçage A recommandé (U17) | daemon |
| CT 210 (`t3code`, démarré à la demande : le démon rattrape au démarrage) | hors `fleet.yml` | non ⇒ amorçage A recommandé (U17) | daemon |
| CT 207 (`openbot`) | hors `fleet.yml` | non ⇒ amorçage A recommandé (U17) | daemon |
| VM 302 (`REDACTED-HOST`) | `REDACTED-HOST` | oui (profil sans écran requis, sinon `cli`) | daemon |
| Postes Linux/macOS avec Obsidian (`REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST`, `-mac-mini-m6`, `-REDACTED-HOST`, `-REDACTED-HOST`) | idem | oui | cli (jamais de démon) |
| `REDACTED-HOST` | `REDACTED-HOST` | oui | **non cible** (U8) ; repli manuel de sauvegarde |
| `REDACTED-HOST` (ovh-noxys) | `REDACTED-HOST` | — | **exclu** (§7) |
| `docker`, `REDACTED-HOST`, `REDACTED-HOST`, `REDACTED-HOST` | idem | — | exclus |
| `REDACTED-HOST` | `REDACTED-HOST` | — | **exclu** (code tiers, §10) |
| Mac de travail (`mac-pro`, géré employeur) | — | — | exclu |
| CT 205 (`orcadev`) | hors `fleet.yml` | non | **non cible** (Q8 tranchée, U20 ; visé par la PR #90) |
| `synapse` | — | — | non cible (absent de U10/U15) |
| Windows (`desktop-*`, `tablet-*`) | — | — | plus tard (§7) |

## 4. Success Metrics

| Métrique | Actuel | Cible | Mesure |
| --- | --- | --- | --- |
| Hôtes cibles (§3) avec `livesync-setup --check` vert | 0 | 100 % des hôtes cibles de la table §3 (hors exclus et non cibles) allumés le jour de la grille §20 | `livesync-setup --check` par hôte (grille §20) |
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
`livesync-setup` installe le CLI épinglé une fois (construit localement, ou reçu de
`REDACTED-HOST` sur un récepteur `build = false`, D17/D20), amorce chaque coffre vide par `fetch`, active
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

GIVEN `livesync-uninstall --instance noxys` (ou `--all`) lancé sur `REDACTED-HOST`
WHEN `chezmoi apply` repasse (même après un bump de version épinglée)
THEN rien n'est réinstallé tant que `livesync-setup --force --instance <coffre>`
(ou, après `--all`, `livesync-setup --clear-host-opt-out`) n'a pas été lancé à la main.

GIVEN l'hôte de sauvegarde `REDACTED-HOST` (U7) et 3 notes modifiées depuis le dernier passage
WHEN `vault-git-backup@.timer` se déclenche
THEN un commit `vault: backup <host> <date>` est poussé sur `main` sans
`--force`, et `.obsidian/` n'est jamais supprimé du dépôt hors des fichiers de la
politique `.obsidian` (§10, retirés de l'index seulement).

GIVEN un commit d'un autre auteur (ex. `cursor[bot]`) poussé sur le dépôt du coffre
WHEN la sauvegarde tourne
THEN `agent-alert` liste ce commit (SHA + auteur), l'index est recalé sur
`origin` sans toucher au coffre, le contenu du coffre (LiveSync, source de vérité)
est commité par-dessus et poussé sans `--force` ; la modification étrangère reste
dans l'historique.

## 6. Acceptance Criteria

- [ ] `dot_local/share/livesync-cli/pin.env` épingle `LIVESYNC_TAG=1.0.53-cli` et `LIVESYNC_COMMIT=43cc575f90106cc301e2a3264356bef7b531311c` ; `livesync-update` refuse (code 4) une construction ou une release poussée dont le commit ≠ `LIVESYNC_COMMIT`.
- [ ] Trois coffres (ou plus) coexistent sur un hôte : un répertoire de réglages, une base, une unité `livesync-mirror@<coffre>`, un élément 1Password `LiveSync-<Nom>` et un suffixe d'appareil par coffre ; aucun ne lit les fichiers d'un autre.
- [ ] `livesync-setup --mode cli|daemon --instance NAME [--vault PATH]` est idempotent, tourne sur bash 3.2 (macOS) et bash 5, n'installe jamais de démon sur macOS ni sur un profil poste (§12).
- [ ] Node (U11) : `LIVESYNC_NODE` (surcharge) → `node` du gestionnaire de paquets du système (installé ou mis à jour via brew/dnf/apt/pacman, `sudo -n` sur Linux, si la version candidate est ≥ 22.22) → mise (`mise install node@22`, mise lui-même installé s'il manque, binaire vérifié SHA-256) ; version vérifiée à chaque étape ; le chemin absolu retenu est figé dans `releases/<release>/node-path`, lu par l'enveloppe (aucune dépendance au PATH à l'exécution).
- [ ] Charge utile versionnée `~/.local/lib/livesync-cli/releases/<release>/`, liens `current` et `previous` (échange atomique portable macOS), dépendances d'exécution par `npm ci --omit=dev` sur **notre** lockfile, test de démarrage qui charge le module natif LevelDB avant bascule, retour arrière automatique si le test échoue ; **seul** `livesync-update` écrit sous `~/.local/lib/livesync-cli/` (D15 ; `livesync-setup` l'appelle avec `--install`, ne construit jamais).
- [ ] `livesync-update` sans `--install` et sans charge utile ne fait rien (code 0, aucun réseau) ; verrou `update.lock` (attente ≤ 120 s puis code 3) ; migration des dispositions de la PR #90 (`~/.local/lib/livesync-cli-<tag>`, `~/.local/bin/livesync-cli`) et de `install.sh` vers la disposition unique, sans reconstruire si la release migrée a le bon commit.
- [ ] Garde matérielle (D18) : architecture hors `x86_64`/`aarch64`/`arm64` ⇒ rien ; mémoire < 1 900 000 kio (Linux et macOS) ⇒ pas de construction locale, message « poser LIVESYNC_BUILD=0 » ; un récepteur (`LIVESYNC_BUILD=0`) ne lance jamais `npm`.
- [ ] Poussée (D17, U21) : un constructeur avec `LIVESYNC_PUSH_TO` dépose la release épinglée dans `incoming/` du récepteur (`rsync --bwlimit` en `nice`/`ionice`, SSH non interactif, clé confinée par `rrsync -wo`, aucune commande distante hors le `rsync --server` imposé par `rrsync`) puis un fichier `<release>.ready` ; le récepteur l'active **lui-même** (`livesync-update --activate-incoming`, unité `livesync-incoming.path` ou toute exécution de `livesync-update`) : il refuse (code 4) une release ≠ sa release épinglée, un commit ≠ `LIVESYNC_COMMIT`, un OS, une architecture ou un Node majeur différents, réécrit `node-path` avec son propre Node, teste puis bascule ; `<release>.ready` et `<release>.push/` retirés après toute issue sauf le code 3 (verrou occupé : rien retiré, nouveau déclenchement).
- [ ] Crochet `agents-update` (PR #90) : `ExecStopPost=-/usr/local/bin/livesync-update` ; `TimeoutStopSec=30min` ; `obsidian.conf` retiré seulement si le remplaçant est écrit ; un échec du crochet produit une alerte (le `-` de systemd ignore le code).
- [ ] `livesync-settings render` écrit `~/.config/livesync-cli/<coffre>/settings.json` en 0600 (répertoire 0700) depuis l'élément 1Password `LiveSync-<Nom>` (5 champs) ou stdin, fusionné avec le modèle non secret `settings.base.json`, valide les champs obligatoires, impose `deviceAndVaultName=<hôte>-<coffre>-cli`, `isConfigured=true`, et ne journalise jamais une valeur.
- [ ] Aucune commande ne reçoit de secret en argument ; le setup URI n'est jamais passé en argv.
- [ ] `livesync` (enveloppe) refuse `rebuild`, `fetch`, `init-settings`, `setup`, `remote-*`, `p2p-host` (code 2, §12) ; `fetch` seulement via `livesync-setup` sur coffre vide ; commandes base refusées (code 3) quand le démon de l'instance est actif, sauf `--pause-daemon`.
- [ ] Sur un poste, deux commandes base simultanées de la même instance sont sérialisées par le verrou d'instance (attente ≤ 120 s puis code 3), jamais exécutées en parallèle.
- [ ] Hôte interdit (donnée `livesync.deny = true` ⇒ marqueur `~/.config/livesync-cli/deny`) : `livesync-setup` code 4 même avec `--force`, script chezmoi n'installe rien ; aucun nom d'hôte dans les scripts ni les unités (test).
- [ ] Arrêt en échec du démon ⇒ alerte `agent-alert` (≤ 1 / 6 h / instance), sans valeur de réglage.
- [ ] Mode démon (Linux) : unité utilisateur `livesync-mirror@<instance>.service` (`UMask=0077`, `NoNewPrivileges=yes`, `Restart=on-failure`, `RestartPreventExitStatus=4`), `linger` activé (sans sudo d'abord, puis `sudo -n` ; échec ⇒ code 1 avec la commande exacte et alerte), amorçage `fetch` seulement si le coffre est vide ; coffre non vide sans base, dossier `Varonis/` ou dossier Syncthing ⇒ refus (code 4).
- [ ] `livesync-update` (seul propriétaire du bump, Linux et macOS : le script chezmoi l'appelle avant `livesync-setup` quand une charge utile existe et que la liste n'est pas vide ; aussi déclenché par le crochet `agents-update` et à la main ; **aucune minuterie propre**, D16) reconstruit (ou attend la poussée) quand `pin.env` change, teste, bascule, redémarre les instances `livesync-mirror@*` actives, revient en arrière et alerte en cas d'échec.
- [ ] `livesync-uninstall` arrête/désactive les unités, retire la charge utile (portée : `--instance N` ne retire que ce qui appartient à N (unité `livesync-mirror@N`, avec `--purge` sa config et sa base) ; la charge utile partagée `~/.local/lib/livesync-cli/` et le modèle d'unité ne sont retirés qu'avec `--all` ou quand il ne reste aucun `~/.config/livesync-cli/<m>/instance.env` avec m ≠ N (sans `--purge`, l'`instance.env` de N est conservé mais ne compte pas) ; tests : désinstaller un coffre sur deux laisse l'autre actif ; désinstaller le dernier coffre retire la charge utile) ; l'enveloppe `livesync`, fichier géré par chezmoi/le clone, reste et sort en code 1 « non installé »), conserve coffre et base sauf `--purge`, écrit `~/.local/state/livesync-cli/opt-out.d/<instance>` (`--instance N`) ou `~/.local/state/livesync-cli/opt-out` (`--all`, §11) ; `livesync-setup` et le script chezmoi respectent ces marqueurs.
- [ ] `agentsvc status|update|restart|logs livesync` fonctionne ; les tests existants qui lisent `agentsvc` restent verts.
- [ ] chezmoi : `[data.livesync]` = liste `vaults` (`name`, `path`, `mirror`, `backup`) et booléen `deny` (§11) en opt-in (liste vide par défaut, vide à la génération en profil de paquets `base` mais respectée si saisie à la main (amorçage A, U17), toujours vide en `alpine`, `freebsd`, Windows et `mac-pro`) ; sur un profil poste `mirror` est ignoré (CLI seul) ; script `run_onchange` qui, pour chaque coffre, rend les réglages par `livesync-settings` seulement si `settings.json` est absent et `op` connecté, puis appelle `livesync-setup` ; la minuterie de sauvegarde n'est rendue que pour les coffres marqués `backup = true` dans les données de l'hôte (`REDACTED-HOST` seulement, U7, sauf repli §20 étape 9) ; aucun nom d'hôte dans les scripts ni les unités.
- [ ] `agent-host-setup --livesync NAME[,NAME…]` prépare chaque coffre en mode démon sur un CT (sans chezmoi : CLI installé, commande de réglages par stdin affichée) ; amorçage et activation au second passage `livesync-setup --mode daemon --instance N` (§20 étape 3) ; la liste de copie du README inclut les nouveaux scripts.
- [ ] `vault-git-backup` : un seul hôte (`REDACTED-HOST`), une instance par coffre (`vault-git-backup@<coffre>.timer`, un dépôt GitHub par coffre), verrou par coffre ; **commit seul, jamais d'écriture dans le coffre** : `fetch` puis `reset --mixed origin/<branche>`, `git add` sans entrées cachées (les entrées cachées suivies restent celles d'`origin`), politique `.gitignore` des fichiers `.obsidian` porteurs de secrets appliquée dans l'index, commits étrangers signalés, `push` sans `--force` (refus ⇒ alerte, refait au passage suivant) ; `--readonly-clone PATH` pose `pushurl = DISABLED`.
- [ ] Construction en basse priorité : `git clone`, `npm ci`, `npm run build` et `rsync` sous `nice -n 19` et, si présent (Linux), `ionice -c 3` ; `vault-git-backup run` sort en code 0 « construction en cours » tant que `update.lock` est tenu par un PID vivant (passage suivant).
- [ ] Bump automatisé (D19) : `.github/workflows/livesync-bump.yml` (hebdomadaire + `workflow_dispatch`) détecte un tag amont stable plus récent que `pin.env`, régénère `pin.env` (tag, commit, `LIVESYNC_RUNTIME_PKG_SHA256`) et `runtime/` par `livesync-update --refresh-lock`, pousse la branche `livesync/pin-bump` et ouvre ou met à jour **une seule** PR (lien vers les notes de version amont) ; aucune fusion automatique ; la CI `validate.yml` tourne sur cette branche (`workflow_dispatch`, §12) ; aucun secret ajouté, `GITHUB_TOKEN` jamais affiché.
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
- **`ovh-noxys` (`REDACTED-HOST`)** : VPS de **production** du produit, exposé à
  Internet, peu de développement dessus ; y déposer le contenu des coffres, les
  identifiants CouchDB et la phrase E2EE élargirait le rayon d'impact pour peu
  d'usage. À revoir seulement si des agents de développement y tournent, et alors
  en CLI seul avec un unique coffre dédié.
- **`REDACTED-HOST`** : pas une cible (U8) ; repli de sauvegarde par bascule manuelle
  seulement (§20).
- **Retrait automatique d'un coffre sorti de la liste chezmoi** : le script le
  signale ; `livesync-uninstall --instance <coffre>` reste manuel.
- **Résolution automatique des conflits LiveSync** : jamais faite par nos scripts ;
  politique d'usage pour les agents seulement (§12).
- **Intégration `fleet`** (verbes, rapports) : aucune ; `fleet` ne voit pas
  LiveSync. La liste blanche des verbes de `fleet-agent` est inchangée.
- **Migration du contenu** entre coffres : hors périmètre des agents ; le retrait
  de `Varonis/` de `jsoyer` est un prérequis manuel du sprint 0 (U16), seule sa
  garde (étape e) est codée.
- **Modification du plugin Obsidian** ou de ses réglages sur les postes.

## 8. Technical Constraints

- **Shell** : bash compatible 3.2 pour tout script déployé sur macOS
  (`livesync-update`, `livesync-setup`, `livesync`, `livesync-uninstall`) : ni
  `mv -T`, ni `sort -V`, ni `/proc` sans repli, ni `readlink -f` (échange de lien
  par `python3 os.replace`) ; `vault-git-backup` est Linux seulement mais suit la
  même règle.
- **Python** : `livesync-settings` en stdlib, Python ≥ 3.9 (Mac d'origine, Pi
  Debian 12 = 3.11) ; tests `unittest`, sans réseau ; `test_livesync_cli` et `test_livesync_daemon` :
  faux `op`/`node`/`npm`/`git`/`systemctl` dans un `PATH` de bac à sable ;
  `test_vault_git_backup` : vrai `git` sur des dépôts locaux temporaires (§16).
- **Node** ≥ 22.22 ; construction amont `npm ci` (lockfile) — pas `npm install`
  qui pourrait réécrire le lockfile. Les dépendances d'exécution de la charge
  utile (ce paquet n'a pas de lockfile amont) sont figées par le fichier de verrouillage **à nous** `dot_local/share/livesync-cli/runtime/package-lock.json` (avec `runtime/package.json` copié du `src/apps/cli/package.json` amont au SHA épinglé), installé par `npm ci --omit=dev` (décidé par Jérôme le 2026-12-02) ;
  toutes les machines installent donc exactement les mêmes versions. Le lockfile
  est régénéré une seule fois par bump d'épinglage (`livesync-update
  --refresh-lock`, lancé par le workflow de bump D19 ou à la main sur un hôte de
  maintenance, résultat relu et committé dans la même PR que le nouveau `pin.env`) ; `LIVESYNC_RUNTIME_PKG_SHA256` dans `pin.env`
  = SHA-256 du `package.json` amont : écart ⇒ refus (code 4) ; `--ignore-scripts` **non utilisé** (décidé) : le
  module natif LevelDB a besoin de son script d'installation (prebuild ou
  compilation) ; risque des scripts d'installation accepté, borné par le SHA épinglé
  et le test de démarrage.
- **Ressources Pi** : la construction du monorepo peut demander > 1 Go de RAM et
  son E/S fait redémarrer le chien de garde de `REDACTED-HOST` (PR #90). Modèle de
  **poussée** (D17, repris de la PR #90) : un constructeur de même architecture
  construit la release épinglée et la dépose par `rsync` (`--bwlimit`, `nice`/`ionice`
  côté constructeur, sans `--copy-dest` : `rrsync -wo` n'expose que `incoming/`) dans
  `~/.local/share/livesync-cli/incoming/` du récepteur (`LIVESYNC_BUILD=0`), qui
  l'active lui-même (U21) après contrôle du commit, de l'OS et de l'architecture ;
  l'unité `livesync-incoming.service` tourne en `Nice=19` + `IOSchedulingClass=idle` ; `node_modules` (module
  natif) est donc construit sur la même architecture et la même ABI Node majeure
  (refus sinon). Rôles = données chezmoi `build`/`push_to` (§11) écrites dans
  `~/.config/livesync-cli/update.env` ; aucun nom d'hôte dans le code. Grille
  (U20, D20) : `REDACTED-HOST` seul constructeur arm64, pousse à `REDACTED-HOST` et `REDACTED-HOST` ;
  x86_64 et postes construisent localement. Construction et poussée sous `nice -n
  19` + `ionice -c 3` (si présent) ; `vault-git-backup` saute un passage tant que
  `update.lock` est tenu (pas d'attente croisée : la sauvegarde est horaire et
  courte, la construction rare).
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
  - `~/.local/lib/livesync-cli/{src/<tag>,releases/<release>,current,previous}` (seul écrivain : `livesync-update`, D15) ;
  - `~/.local/bin/livesync` (enveloppe gérée par le dépôt) ;
  - `~/.config/livesync-cli/<instance>/{settings.json,instance.env}` (0700/0600) ; `~/.config/livesync-cli/update.env` (0600, facultatif : `LIVESYNC_BUILD`, `LIVESYNC_PUSH_TO`) ; `backup.env` (0600) sur l'hôte de sauvegarde seulement ;
  - `~/.local/share/livesync-cli/<instance>/db/` (0700) ; `~/.local/share/livesync-cli/incoming/` (0700, récepteur, U21) ;
  - `~/.local/state/livesync-cli/{opt-out,opt-out.d/<instance>,update.lock,update.log,update.alerted,pushed/<hôte>,settings.lock,<instance>.lock,<instance>.alerted}` (+ `backup-<instance>.{lock,log}` sur l'hôte de sauvegarde) ;
  - coffre démon par défaut `~/vaults/<instance>` (surchargeable).
- **systemd** : unités utilisateur seulement (pas de `--system`, pas de sudoers),
  y compris sur un CT où l'utilisateur est `root` (gestionnaire utilisateur de
  root + linger de root). **Linger** : `loginctl enable-linger "$USER"` tenté
  d'abord **sans sudo** (polkit l'autorise souvent pour soi-même ; en root il
  réussit), puis `sudo -n loginctl enable-linger "$USER"` ; échec des deux ⇒
  l'unité est quand même activée, mais `livesync-setup` sort en **code 1** avec la
  commande exacte sur une ligne (`sudo loginctl enable-linger <utilisateur>`) et
  appelle `agent-alert` ; `--check` affiche `linger=yes|no`. Autre élévation, en
  `sudo -n` (jamais d'invite, échec ⇒ repli) : l'installation du paquet `nodejs`
  par le gestionnaire de paquets du système quand un candidat ≥ `NODE_MIN` existe
  (U11, aucun dépôt ajouté).
- **Hôtes sans chezmoi** : aucun chemin de code ne suppose chezmoi (amorçage B,
  scripts copiés depuis un clone) ; l'amorçage A (U17) installe chezmoi et
  revient au cas général.
- **Pas de nouvelle dépendance** hors pile existante (Node, npm, git, op, systemd,
  mise) ; le paquet `nodejs` du système est une décision de Jérôme (U11).

## 9. Architecture Decisions

| # | Décision | Coût de retour | Alternatives | Raison |
| --- | --- | --- | --- | --- |
| D1 | Construire depuis la source au tag `*-cli` + SHA épinglés dans `pin.env` | Bas | `main` amont (instable), dernière release au fil de l'eau | Reproductible, bump = commit relu, rollback = revenir au tag précédent |
| D2 | Installateur **à nous** (`livesync-setup`) inspiré de `deploy/install.sh`, pas l'appel direct | Moyen | Appeler `install.sh` | `install.sh` : base = coffre (réglages **dans** le coffre ⇒ risque de commit du secret dans la sauvegarde git), pas d'instance, node pris dans le PATH, supprime l'ancienne version, `npm install` dans le clone (peut réécrire le lockfile de construction), `enable --now` même sur un poste, Linux seulement |
| D3 | Pas de Docker | Bas | Image `ghcr.io/vrtmrz/livesync-cli` | Docker est opt-in (`install_docker`), absent des Pi légers ; volumes + UID compliquent les agents |
| D4 | Réglages = **élément 1Password par coffre** `LiveSync-<Nom>` (5 champs secrets, U9) + **modèle non secret commun** `dot_local/share/livesync-cli/settings.base.json` (clés identiques sur tous les appareils : chiffrement, `usePathObfuscation`, `idDerivation*`, découpage), valeurs par défaut de l'amont au tag épinglé (U18) | Moyen | Document 1Password contenant tout `settings.json` ; setup URI | Décision U9 ; les 5 champs seuls ne fixent pas les clés communes ⇒ modèle versionné, relu en PR, sans secret ; le setup URI passerait en argv |
| D5 | Une instance par coffre (`--instance <coffre>`, unité `livesync-mirror@.service`, `vault-git-backup@.timer`) | Bas | Une seule instance fixe | Trois coffres (U9) |
| D6 | Hôte démon : les agents travaillent sur **les fichiers** du coffre ; commandes base refusées tant que le démon tourne | Bas | Deuxième base CLI sur le même hôte | LevelDB exclusif (« one CLI process at a time ») ; une deuxième base doublerait disque et trafic |
| D7 | Poste : CLI avec **sa propre base** (appareil distinct `<hôte>-<coffre>-cli`), jamais de démon ; garde dans le modèle chezmoi **et** dans `livesync-setup` | Bas | Démon sur un dossier séparé | U4 ; le plugin reste seul synchroniseur du coffre Obsidian |
| D8 | Node : gestionnaire de paquets du système d'abord, puis mise (installé s'il manque) ; chemin absolu figé par release | Moyen | Runtime privé épinglé (tarball nodejs.org) ; ajout automatique du dépôt NodeSource | Décision U11 ; aucun dépôt tiers ajouté par nos scripts ; version contrôlée (≥ 22.22) à chaque étape |
| D9 | Sauvegarde GitHub : **`REDACTED-HOST`** seul (U7), une instance `vault-git-backup@<coffre>.timer` horaire par coffre, dossier coffre = arbre git ; hôte désigné par la donnée chezmoi `backup = true` de ses coffres (aucun nom d'hôte codé) ; les autres clones `pushurl = DISABLED` | Moyen | Plugin obsidian-git sur un poste ; sauvegarde depuis CouchDB ; `REDACTED-HOST` | Toujours allumé, déjà démon ; indépendant de Proxmox ; bascule vers `REDACTED-HOST` = déplacer `backup = true` (repli manuel) |
| D10 | Désinstallation définitive par marqueur d'hôte `~/.local/state/livesync-cli/opt-out` ou par coffre `opt-out.d/<instance>` | Bas | `chezmoi forget` | Même technique que PR #89 (fusionnée, `bc327313`) ; survit aux bumps (`run_onchange` relancé) |
| D11 | Unités écrites par `livesync-setup`/`vault-git-backup` (et, sur un récepteur, `livesync-incoming.path`/`.service` par `livesync-update`, U21) depuis des modèles de `~/.local/share/livesync-cli/`, **pas** gérées comme cibles chezmoi ; aucune unité de mise à jour (D16) | Bas | Unités dans `dot_config/systemd/user/` | Un seul propriétaire (CT sans chezmoi) ; chezmoi ne recrée jamais une unité désinstallée |
| D12 | Alertes via `agent-alert` sans `--category` | Bas | Notification propre | Compatible avant/après migration Telegram |
| D13 | Hôtes sans écran sans chezmoi : **A (recommandé)** installer chezmoi avec une config minimale (profil sans écran, paquets `base`, `[data.livesync]` saisi) ; B `agent-host-setup --livesync` depuis un clone épinglé | Bas | B seul | A garde les bumps (`chezmoi-autoupdate` + `livesync-update`) et le script `run_onchange` ; B ne reçoit un bump que par recopie manuelle (l'opt-out reste respecté, il vit dans `livesync-setup`). Contrepartie de A : `chezmoi apply` déploie tout le dépôt (dotfiles + paquets du profil `base`) ⇒ essayé d'abord sur CT 211 (premier CT de la grille §20 étape 3), B en repli si un CT en souffre |
| D14 | Sauvegarde = **commit seul** : `reset --mixed origin/<branche>` puis commit de l'état du coffre ; jamais de `pull`/`checkout`/écriture dans le coffre | Bas | `pull --rebase` + résolution de conflit | Le coffre (LiveSync) fait foi ; aucun fichier du bot ne revient dans LiveSync ; plus de conflit git ; les modifications étrangères restent dans l'historique et sont signalées |

| D15 | **Un seul propriétaire de la charge utile** : `livesync-update` (repris de la PR #90) construit, teste, bascule, revient en arrière ; `livesync-setup` gère les instances et l'appelle (`--install`), ne construit jamais ; disposition unique `~/.local/lib/livesync-cli/{src/<tag>,releases/<release>,current,previous}` ; migration des dispositions PR #90 et `install.sh` | Moyen | Garder `update-livesync-cli` + construction dans `livesync-setup` (plan du 2026-12-01) ; garder la disposition de la PR #90 (`livesync-cli-<tag>`) | Deux chemins de construction divergeraient (lockfile, Node, commit) ; le code de la PR #90 existe et est testé ; `previous` garde un retour arrière que la PR #90 supprimait |
| D16 | Déclencheurs du bump : script chezmoi `run_onchange` (hash de `pin.env`), crochet `ExecStopPost` d'`agents-update` (PR #90), action manuelle ; **pas** de `update-livesync-cli.timer` ; `update_hook` informatif dans `--check`, hors définition de « vert » | Bas | Minuterie hebdomadaire propre | Le bump n'a lieu qu'au changement de `pin.env`, apporté par chezmoi ou la recopie (amorçage B) ; une minuterie ne ferait que relire le même fichier ; `agents-update` tourne déjà sur les hôtes d'agents (Q10) |
| D17 | Hôte fragile = **récepteur** : `LIVESYNC_BUILD=0`, la charge utile est poussée par un constructeur (`LIVESYNC_PUSH_TO`) dans `incoming/` (clé confinée par `rrsync -wo`, U21) puis activée **par le récepteur lui-même** (`livesync-update --activate-incoming` : commit, release, OS, architecture et Node majeur vérifiés, `node-path` réécrit) ; rôles = données chezmoi `build`/`push_to` → `update.env` | Moyen | Archive `--from-bundle`/`--make-bundle` copiée à la main (plan du 2026-12-01) ; construire quand même sur `REDACTED-HOST` | Repris de la PR #90 (déjà essayé sur `REDACTED-HOST`) ; automatique au bump ; la vérification côté récepteur garde l'épinglage ; une clé SSH par constructeur, confinée par `rrsync` (Q7, U21) |
| D19 | **Bump d'épinglage proposé automatiquement** : workflow hebdomadaire `livesync-bump.yml` → une seule PR `livesync/pin-bump` (tag stable, commit, SHA, lockfile régénéré), fusion **manuelle** ; CI déclenchée par `workflow_dispatch` de `validate.yml` avec le `GITHUB_TOKEN` (aucun PAT) | Bas | Bump manuel seul ; PAT/App GitHub pour que la PR déclenche `pull_request` (modèle `RELEASE_PAT` d'`aictx-auto-release.yml`) ; fusion automatique | Les PR créées par `GITHUB_TOKEN` ne déclenchent pas `pull_request`, mais `workflow_dispatch` est l'exception documentée ; aucun secret longue durée à gérer ; le bump reste relu (U19, D1) |
| D20 | **Un seul constructeur arm64** (`REDACTED-HOST`), poussée aux Pi ; x86_64 et postes construisent chacun localement | Bas | Constructeur x86_64 unique poussant aux CT/VM ; chaque Pi construit | Les Pi fragiles (`REDACTED-HOST`) ne construisent plus ; un constructeur x86 unique ajouterait clés SSH et dépendance à un hôte allumé pour 4 hôtes au plus, sans gain mesuré (KISS) ; la poussée exige même OS + architecture |
| D18 | Garde matérielle **réduite à la construction** : architecture hors liste ⇒ rien ; mémoire < 1 900 000 kio ⇒ pas de construction locale, récepteur possible ; mémoire lue sous Linux et macOS | Bas | Garde de la PR #90 (saute tout, y compris l'activation ; `/proc/meminfo` seulement) | Un Pi de 2 Gio peut faire tourner le démon sans pouvoir construire ; la PR #90 sautait toujours sur macOS (Q11) |
| D21 | 2026-12-05 : `deny = true` dans les données chezmoi est **la** voie documentée pour interdire LiveSync à un hôte ; le marqueur manuel `: > ~/.config/livesync-cli/deny` reste un repli | Bas | Marqueur manuel présenté comme équivalent | Une seule voie documentée, reproductible par chezmoi ; le marqueur reste lu par les scripts |
| D22 | 2026-12-05 : la documentation parle de « champs forcés par appareil » (`deviceAndVaultName=<hôte>-<coffre>-cli`, `isConfigured`, `usePluginSync=false`) ; **aucun mécanisme de surcharge utilisateur** | Bas | « Surcharges par appareil » | Reflète le code : le fichier est regénéré à chaque `render` |
| D23 | 2026-12-05 : `livesync-settings render --from-op` lit `uri,user,password,dbname,passphrase` via `secret-read` sur `op://Infra/LiveSync-<Nom>/<champ>` (plus de `op item get --vault Private`) ; élément par défaut `LiveSync-Noxys` pour `--instance noxys` ; secrets jamais en argv/journaux | Moyen | Rester sur `--vault Private` | Les secrets de machine vivent dans `op://Infra` (Connect + cloud) |
| D24 | 2026-12-05 : garde de suppression massive de `vault-git-backup` à **pause puis acceptation automatique** : 1re détection ⇒ marqueur en attente (horodatage + empreinte de l'ensemble trié des chemins supprimés) et **une seule** alerte ; même ensemble après ≥ 24 h ⇒ accepté, commit/push, alerte « accepted » ; fichiers restaurés ⇒ marqueur effacé ; ensemble différent ⇒ minuterie remise à zéro + nouvelle alerte ; fichier `allow-deletions` ⇒ acceptation immédiate, alerte, fichier supprimé | Moyen | Code 4 permanent + alerte horaire | Supprime les faux positifs permanents sans perdre la protection ; horloge injectable pour les tests |
| D25 | 2026-12-05 : `livesync-mirror@.service` porte `StartLimitIntervalSec=300` et `StartLimitBurst=5` dans `[Unit]` | Bas | Relance toutes les 10 s sans fin | Une charge utile absente ne boucle plus indéfiniment |
| D26 | 2026-12-05 : `livesync-setup --mode cli` sur une instance dont `livesync-mirror@<instance>.service` est activée ou active exécute `systemctl --user disable --now` (Linux avec `systemctl --user` seulement), message affiché, aucune donnée de coffre ni base touchée | Bas | Laisser l'unité tourner | Le passage démon vers cli ne désactivait pas l'unité |
| D27 | 2026-12-05 : `livesync-settings render` (`--from-op` et `--from-stdin`) adopte les valeurs `PREFERRED` des réglages de réglage (`tweak_values`) du document `_local/obsydian_livesync_milestone` de CouchDB (liste blanche de clés) ; un changement d'une clé structurante sur un `settings.json` existant ⇒ code 4 sans écriture ; `--no-remote-tweaks` saute la lecture ; **le serveur n'est pas fiable pour la sécurité** : `encrypt`, `usePathObfuscation`, `encryptInternalMetadata`, `E2EEAlgorithm` jamais copiés, valeur plus faible ou différente ⇒ code 4, clés adoptées validées (type, plage) | Moyen | Modèle statique seul | Aligne l'appareil sur les valeurs choisies par le coffre ; échec réseau/authentification ⇒ réglages existants intacts |
| D28 | 2026-12-05 : `livesync-settings` ne parle qu'en https ; http n'est accepté que pour la boucle locale, les noms `*.ts.net` et les adresses `100.64.0.0/10` (tailnet chiffré par WireGuard), sinon code 2 ; la lecture des réglages n'utilise jamais les proxys de l'environnement (`ProxyHandler({})`) ni les redirections ; `render` ne dépend plus de `op` (hôtes Connect) ; la garde de réinitialisation s'applique aussi avec `--no-remote-tweaks` | Moyen | http partout, proxys d'environnement | Les identifiants Basic ne transitent jamais en clair ni par un proxy tiers |

## 10. Security Boundaries

- **Auth model :** CouchDB par identifiant/mot de passe (dans `settings.json`) ;
  E2EE par phrase de chiffrement. Défaut (U12, sprint 0) : un **utilisateur CouchDB
  dédié aux appareils CLI par coffre**, membre de la seule base de ce coffre, distinct de celui du
  plugin ⇒ révocable sans toucher aux postes. La phrase E2EE, elle, est commune :
  compromettre un hôte CLI = lire tout le coffre. D'où l'exclusion des serveurs
  exposés (VPS de production `REDACTED-HOST`, `REDACTED-HOST`). Un coffre = une base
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
  - Code amont : seulement au SHA épinglé ; `npm ci` sur le lockfile amont pour la
    construction. Dépendances d'exécution de la charge utile : `npm ci --omit=dev` sur
    notre lockfile committé (§8) — aucune dérive de version entre hôtes ; le test
    de démarrage avant bascule et le retour arrière restent en place.
  - `REDACTED-HOST` exécute du code tiers : **jamais** de réglages LiveSync dessus
    (pas de chezmoi : marqueur `~/.config/livesync-cli/deny` posé à la main,
    grille §20 étape 8).
- **Data sensitivity & dissémination :**

  | Secret | Où il vit | Protection |
  | --- | --- | --- |
  | `couchDB_PASSWORD`, `passphrase` | 1Password (élément `LiveSync-<Nom>`, champs `password`/`passphrase`) ; `~/.config/livesync-cli/<instance>/settings.json` sur chaque hôte | 0600 / répertoire 0700, publication atomique par `livesync-settings`, `umask 077` (exception : l'amorçage `fetch --write-settings` du sprint 3 réécrit le fichier par l'amont, puis `chmod 0600` vérifié) ; jamais dans le coffre (D2), jamais dans git |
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
    vide) ; jamais dans le coffre.
  - **Politique `.obsidian`** (fichier versionné
    `dot_local/share/livesync-cli/vault-gitignore`, relu en PR) : motifs des fichiers
    porteurs de secrets ou d'état propre à l'appareil — `.obsidian/plugins/*/data.json`
    (dont les identifiants du plugin LiveSync et d'obsidian-git),
    `.obsidian/workspace*.json`, `.livesync/`, `*-livesync-v2*/`. `vault-git-backup`
    l'applique **dans l'index seulement** : copie dans `.git/info/exclude`, `git rm
    --cached` des fichiers suivis qui correspondent, `.gitignore` du dépôt complété
    par `git update-index` (objet écrit par `git hash-object -w`, aucun fichier écrit
    dans le coffre). Le `.gitignore` commité protège aussi les autres clones.
    Contrepartie documentée : les réglages de greffons ne sont plus sauvegardés ; sur
    un autre clone servant de dossier Obsidian, copier ces fichiers **avant** le
    premier `pull` qui suit le commit de politique (git les retire de l'arbre), puis
    les remettre (désormais ignorés).
  - **Canari** : `vault-git-backup` cherche la valeur exacte de la phrase et du mot
    de passe dans **tout l'arbre d'`origin`** à `init`, puis à chaque `run` dans les
    fichiers ajoutés ou modifiés par le commit. Un résultat **hors** des chemins de
    la politique ⇒ code 4, rien commité, alerte et sortie qui listent les **chemins**
    (jamais la valeur) avec la remédiation : ajouter le motif à la politique (PR),
    changer le secret (§10 Rotation), purger l'historique s'il a été commité (à la
    main, par Jérôme). Un résultat **dans** un chemin de la politique ne bloque pas
    (le fichier est retiré de l'index) mais produit le même avertissement de
    rotation et de purge, puisque le secret est dans l'historique. Aucun script ne
    réécrit jamais l'historique.
- **Tenant isolation :** une instance = un coffre = un fichier de réglages = une
  base ; aucune instance ne lit les réglages d'une autre. Le dossier coffre d'un
  hôte démon est accessible aux agents du même utilisateur Unix seulement.
- **Hôte de sauvegarde (`REDACTED-HOST`, U7) :** il détient le coffre en clair (comme tout hôte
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

**Risques résiduels et atténuations :**

| Risque | Atténuation (dans ce PRD) | Reste |
| --- | --- | --- |
| `Varonis/` (données de travail) sur un hôte sans écran ou dans `jsoyer` | Retrait manuel au sprint 0 (U16 a–d) ; garde `WORK_ONLY_DIRS` : miroir (avant activation, après l'amorçage, à chaque démarrage du démon) et `vault-git-backup` (`init`/`run`) refusent en code 4 | Si la base `jsoyer` contient encore `Varonis/`, l'amorçage l'écrit avant que la garde ne refuse l'activation : suivre le message (supprimer coffre et base locale, finir le sprint 0) |
| Linger refusé (pas de polkit ni de `sudo -n`) | Tentative sans sudo puis `sudo -n` ; échec ⇒ code 1 + commande exacte + alerte ; `--check` rouge (`linger=no`) | Une commande root manuelle par hôte concerné |
| Identifiants dans `.obsidian` commités | Politique `vault-gitignore` appliquée par `vault-git-backup` ; canari bloquant hors politique, avertissement dans la politique | Purge d'historique et rotation manuelles |
| Commits du bot qui reviennent dans LiveSync | Sauvegarde = commit seul (D14), jamais d'écriture dans le coffre | — |
| Suppressions propagées par le démon (coffre vidé ou perdu, base conservée) | *Base existante* + *coffre vide* ⇒ code 4 dans `livesync-setup` et au démarrage de `--daemon-exec` ; porte 2b du canari avant tout autre hôte démon (§20) | Suppressions partielles d'un coffre non vide : propagées comme des éditions humaines (historique CouchDB et sauvegarde git) |
| Deux synchroniseurs (Syncthing + démon) | `.stfolder` dans le coffre ou un parent ⇒ code 4 ; Syncthing retiré au sprint 0 | Syncthing configuré sans `.stfolder` (non détecté) |
| Phrase E2EE sur chaque hôte | `settings.json` 0600 par coffre (répertoire 0700), un utilisateur CouchDB CLI par coffre, `varonis` exclu des hôtes sans écran (U14) | Compromettre un hôte = lire ses coffres (accepté, §10) |
| LevelDB natif sur arm64 | Vérifié au sprint 2 (Q5) ; échec ⇒ code 1, message nommant la dépendance | Dépendance de compilation ajoutée à la main si aucun binaire précompilé |
| Poussée SSH constructeur → récepteur (D17, U21) | Destinations = données (`push_to`, motif `^[A-Za-z0-9._@-]+$`) ; `ssh -o BatchMode=yes` (jamais d'invite) ; clé dédiée autorisée sur le récepteur **uniquement** par `command="/usr/bin/rrsync -wo /home/<utilisateur>/.local/share/livesync-cli/incoming",restrict,from="<IP tailnet de REDACTED-HOST>" ssh-ed25519 …` : écriture seule dans `incoming/`, aucun shell, aucune lecture, aucune commande distante hors le `rsync --server` imposé par `rrsync` (invariant « Clé de poussée confinée par rrsync ») ; le récepteur active lui-même et n'active que **sa** release épinglée au bon commit, OS, architecture et Node majeur (code 4 sinon) ; `<release>.ready` lu ligne à ligne (`CLE=valeur`), jamais sourcé ; aucun secret transféré (`dist/`, `node_modules`, `COMMIT`, pas de réglages) | Un constructeur compromis peut déposer un `node_modules` piégé que le récepteur exécutera (le `COMMIT` n'est qu'une déclaration du constructeur) ; borné par `from=`, la clé sans phrase réservée à ce seul usage et l'absence de shell ; risque accepté (U21) |
| Workflow de bump (D19) | `permissions: {}` au niveau du workflow, job : `contents: write`, `pull-requests: write`, `actions: write` seulement ; `GITHUB_TOKEN` passé par `env: GH_TOKEN` aux seules étapes `gh`, jamais en argv ni `echo` ; tag amont validé par motif avant tout usage shell (jamais d'interpolation `${{ }}` de données amont dans `run:`) ; pousse seulement `livesync/pin-bump` ; aucune fusion automatique | Un lockfile amont malveillant passe en PR : relu par Jérôme, canari `REDACTED-HOST` |
| Copie du crochet dans `/usr/local/bin` (PR #90) | `--check` affiche `updater=stale` si elle diffère de `~/.local/bin/livesync-update` ; `agents-update` la recopie à chaque passage | Écart entre deux passages d'`agents-update` (Q12) |

## 11. Data Model

**Access Patterns :**
1. Agent sur hôte démon : lecture/écriture de fichiers sous `~/vaults/<instance>`
   (secondes, fréquent) ; le démon propage en < 60 s.
2. Agent sur poste : `livesync sync` puis `cat`/`ls`/`put`/`info` (base CLI), puis
   `sync` après écriture ; quelques fois par heure, parfois plusieurs agents en même
   temps ⇒ sérialisés par le verrou d'instance (LevelDB exclusif ; chaque commande
   dure quelques secondes).
3. `livesync-update` : lecture `pin.env` + `update.env` (au bump, au passage
   d'`agents-update`) ; `livesync-setup` : `pin.env` + `instance.env` (rare).
4. `vault-git-backup` : parcours git du coffre de l'hôte de sauvegarde, horaire.
5. chezmoi : lecture `[data.livesync]` à chaque apply (horaire).

**Entités :**
- **Pin** (`dot_local/share/livesync-cli/pin.env`, format `CLE=valeur`, lisible
  par `.` en bash 3.2) : `LIVESYNC_REPO=https://github.com/vrtmrz/obsidian-livesync`,
  `LIVESYNC_TAG` (`^[0-9]+\.[0-9]+\.[0-9]+(-patch[0-9]+)?-cli$`), `LIVESYNC_COMMIT`,
  `LIVESYNC_RUNTIME_PKG_SHA256`, `NODE_MIN=22.22.0`.
- **Rôle de mise à jour** (`~/.config/livesync-cli/update.env`, 0600, facultatif ;
  écrit par le script chezmoi depuis `build`/`push_to`, ou à la main en amorçage B) :
  `LIVESYNC_BUILD=0|1` (défaut 1), `LIVESYNC_PUSH_TO="<hôte SSH> …"` (défaut vide) ;
  une variable d'environnement du même nom prime.
- **Dépôt de poussée** (récepteur, U21) : `~/.local/share/livesync-cli/incoming/`
  (0700, créé par `livesync-update` quand `LIVESYNC_BUILD=0`, seule racine exposée
  par `rrsync -wo`) contenant `<release>.push/` puis `<release>.ready` (lignes
  `RELEASE=`, `COMMIT=`, `OS=`, `ARCH=`, `NODE_MAJOR=`, écrit en dernier par le
  constructeur) ; `<release>.ready` et `<release>.push/` retirés après toute issue sauf le code 3 (§12). Constructeur :
  `~/.local/state/livesync-cli/pushed/<hôte>` = dernière release déposée avec succès.
- **Modèle de réglages** (`dot_local/share/livesync-cli/settings.base.json`, non
  secret, commun aux coffres) : clés partagées entre appareils ; ne contient
  jamais `couchDB_*`, `passphrase` ni `deviceAndVaultName` (test).
- **Sauvegarde** (`~/.config/livesync-cli/<instance>/backup.env`, 0600, hôte de
  sauvegarde seulement, écrit par `vault-git-backup init`) : `BACKUP_REMOTE=<URL
  SSH ou HTTPS sans identifiants>`, `BACKUP_BRANCH=main`,
  `VAULT_BACKUP_SSH_KEY=<chemin 0600 hors coffre>`.
- **Politique `.obsidian`** (`dot_local/share/livesync-cli/vault-gitignore`, non
  secret) : une ligne par motif gitignore (§10) ; lue par `vault-git-backup`.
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
      build = true    # false = récepteur (D17) : jamais de npm sur cet hôte
      push_to = []    # hôtes SSH récepteurs auxquels ce constructeur pousse la charge utile
      # liste vide = rien d'installé ; une entrée par coffre (U12)
      vaults = [
        { name = "<coffre>", path = "", mirror = true, backup = false },
      ]
      # name  : ^[a-z0-9][a-z0-9-]{0,31}$ (= instance, élément LiveSync-<name>)
      # path  : vide = ~/vaults/<name> en daemon ; en cli, information seulement (jamais passé à --vault)
      # mirror: true = démon livesync-mirror@<name> (hôte sans écran seulement), false = CLI seul
      # backup: true = cet hôte pousse la sauvegarde GitHub de ce coffre (REDACTED-HOST seulement, U7, sauf repli §20 étape 9)
      deny = false  # true = hôte interdit (marqueur ~/.config/livesync-cli/deny, rien installé)
  ```
- **Ensembles de coffres par défaut (U12)** : hôte sans écran = `noxys`, `jsoyer`
  (`mirror = true`) ; poste = `noxys`, `jsoyer`, `varonis` (`mirror = false`, `path = ""`
  généré ; en `cli` le chemin n'a aucun effet, saisie manuelle facultative pour
  information) ; `varonis` jamais sur un hôte sans écran (U14) ; `backup = false` partout
  à la génération ; `backup = true` est une **saisie manuelle** dans les données de
  `REDACTED-HOST` pour `noxys` et `jsoyer` (§20 étape 6), jamais un défaut généré. Correspondance élément : nom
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
- **Définitions** : *Clé de version* `<release>` = `<tag>-<12 premiers caractères de LIVESYNC_COMMIT>` (`LIVESYNC_RELEASE`, calculée depuis `pin.env`) : un changement de tag **ou** de commit donne un nouveau dossier `releases/<release>`, donc `previous` reste un retour arrière valide. *`--check` vert* = code de sortie 0 **et** ligne `version=` (release de
  `current/COMMIT`) = `pinned=` (`LIVESYNC_RELEASE` épinglée), `node=` ≥ `NODE_MIN`, `settings=0600`, `passphrase=set`,
  `opt_out=no` ; en `daemon` en plus `unit=active`, `linger=yes` (`update_hook=`
  et `updater=` sont informatifs, hors « vert », D16). *Hôte sans écran* = profil hors liste poste **et** aucune des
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
- **Hôtes interdits** (sur Linux et macOS seulement, les autres OS n'ayant rien d'installé ; code tiers, production exposée : `REDACTED-HOST`,
  `REDACTED-HOST`, serveurs du §3) : donnée par hôte `livesync.deny = true` ⇒ le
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
  `freebsd`, `windows` : `off` forcé. Hôte **sans chezmoi** (CT 207/210/211, amorçage A recommandé ou B, D13) :
  profil inconnu, compté hors liste poste ; les contrôles écran et config
  Obsidian s'appliquent seuls. Tous les postes sont gérés par chezmoi (§3), donc
  la garde de profil les couvre tous.
- **CLI `livesync-setup`** :
  `livesync-setup [--mode cli|daemon] [--instance N] [--vault P] [--interval S]
  [--no-node-install] [--force] [--dry-run] [--clear-host-opt-out]` (la charge
  utile est déléguée à `livesync-update --install`, D15) ;
  `livesync-setup --check [--instance N]` (sans `--instance` : toutes les
  instances présentes, une section par instance) ; `--mode` omis ⇒ mode déjà
  enregistré dans `instance.env`, sinon `cli` ; codes : 0 ok, 1 échec, 2 usage,
  3 verrou d'instance occupé au-delà de 120 s (amorçage `fetch`), 4 refus de sécurité (poste + daemon, coffre non vide sans base, opt-out sans
  `--force` ou marqueur d'hôte sans `--clear-host-opt-out`, marqueur `deny`, profil `mac-pro`, commit amont ≠ `LIVESYNC_COMMIT` (remonté de `livesync-update`), coffre réservé aux postes (`varonis`) hors poste, U14 ; en `daemon` : chemin `Varonis/` dans le coffre (U16, avant l'activation et après l'amorçage), `.stfolder` dans le coffre ou un parent jusqu'à `$HOME`, *base existante* avec *coffre vide* (le premier scan pourrait propager des suppressions)) ; 1 aussi quand le linger reste refusé (§8). Sortie `--check` : une ligne `clé=valeur` par contrôle
  (`version=`, `node=`, `mode=`, `unit=active|inactive|absent` (`absent` au sprint 2), `settings=0600`,
  `uri=` (sans identifiants), `dbname=`, `encrypt=true|false`,
  `passphrase=set|missing` (`settings=missing` si absent), `vault=`,
  `opt_out=yes|no`, `pinned=`, `updater=current|stale|absent` ; sprint 3 ajoute `linger=yes|no`, `update_hook=yes|no`).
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
  `--daemon-exec` utilise `exec` (sprint 3). Commande `daemon` appelée directement
  (hors `--daemon-exec`) : code 2 dans tous les modes (seule l'unité lance le
  démon). Interdites (code 2) : `rebuild`,
  `fetch`, `init-settings`, `setup`, toute sous-commande `remote-*` (au SHA épinglé :
  `remote-add|rm|set|activate|export` ; une future `remote-…` est refusée aussi),
  `p2p-host`. Commandes base avec démon actif ⇒ code 3. Sans démon (poste), les
  commandes base sont **sérialisées** par un verrou par instance
  (`~/.local/state/livesync-cli/<instance>.lock`, `mkdir` atomique, portable macOS ;
  attente ≤ 120 s puis code 3) car LevelDB est exclusif. Le même verrou est pris
  par `--daemon-exec` pendant toute la vie du démon et par `--pause-daemon`
  (arrêt de l'unité, prise du verrou, commande, libération, redémarrage ; à partir
  du sprint 3, sans unité `livesync-mirror@<instance>` (poste, hôte `cli`) ⇒ code 2). En mode
  `cli`, `mirror` est refusé (code 4) et `--vault` n'est jamais passé : le plugin
  reste seul à écrire dans le dossier Obsidian. `put`, `rm`, `resolve` : chemin
  obligatoirement sous un préfixe de `LIVESYNC_WRITE_PREFIXES` (`instance.env`,
  défaut : `Robot Workspace/:21 - AI-Memory/`), sinon code 2. Instance par défaut : la
  seule présente, sinon `LIVESYNC_INSTANCE`, sinon code 2.
- **`livesync-settings`** : `render --instance <coffre> (--from-op [REF] | --from-stdin) [--no-remote-tweaks]` (D23 : lecture via `secret-read --batch` sur `op://Infra/LiveSync-<Nom>/<champ>` ; D27 : valeurs `PREFERRED` de CouchDB adoptées, code 4 si changement structurant),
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
  `StartLimitIntervalSec=300` et `StartLimitBurst=5` dans `[Unit]` (D25),
  `Restart=on-failure`, `RestartSec=10`, `TimeoutStartSec=300`,
  `LimitNOFILE=65536`, `UMask=0077`, `NoNewPrivileges=yes`,
  `RestartPreventExitStatus=4`, `ExecStopPost=%h/.local/bin/livesync --instance %i --alert-on-exit` (alerte via
  `agent-alert` si `$SERVICE_RESULT` ≠ `success`, au plus 1 par 6 h et par
  instance), `WantedBy=default.target`.
- **`livesync-update`** (D15–D18, sprint 1) : `[--install] [--force] [--dry-run]`,
  `--check`, `--activate-incoming` (récepteur, local : unité `livesync-incoming.path`
  ou toute exécution sur un récepteur ; jamais appelé par SSH, U21),
  `--force` (reconstruit et rebascule même si `current` = release épinglée ; ne
  contourne **aucun** refus de code 4 ni `deny`/opt-out),
  `--refresh-lock` (explicite au bump : workflow D19 ou main, jamais le crochet) ; codes 0 (à jour, mis à jour, ou rien
  d'installé sans `--install`), 1 (échec, version active inchangée ou remise,
  alerte ≤ 1 / 6 h), 2 usage, 3 verrou `update.lock` occupé > 120 s, 4 refus
  (commit, SHA du `package.json` amont, release, OS, architecture ou Node majeur
  déposés ; `deny` ou opt-out d'hôte **avec** `--install`/`--activate-incoming`,
  sinon code 0 silencieux) ; disposition et `update.env` §8/§11 ; après
  bascule, redémarre les `livesync-mirror@*` actives puis dépose aux
  `LIVESYNC_PUSH_TO` (§10, U21). Crochet
  `ExecStopPost=-/usr/local/bin/livesync-update` posé par `agents-update` (PR #90).
- **Activation côté récepteur** (U21, sprint 1) : modèles
  `dot_local/share/livesync-cli/livesync-incoming.path` (`[Path]`
  `PathExistsGlob=%h/.local/share/livesync-cli/incoming/*.ready`,
  `WantedBy=default.target`) et `livesync-incoming.service` (`Type=oneshot`,
  `ExecStart=%h/.local/bin/livesync-update --activate-incoming`, `Nice=19`,
  `IOSchedulingClass=idle`) ; copiés dans `~/.config/systemd/user/` et
  `enable --now livesync-incoming.path` par `livesync-update` sous Linux quand
  `LIVESYNC_BUILD=0` (sans gestionnaire utilisateur joignable : avertissement,
  l'activation se fait au prochain passage chezmoi ou du crochet). Toute issue
  (succès, refus, échec) retire `<release>.ready` et `<release>.push/`, sauf le code 3 (verrou occupé)
  qui le laisse pour un nouveau déclenchement.
- **Clé de poussée** (U21, manuel §20) : sur chaque récepteur, une seule ligne
  `command="/usr/bin/rrsync -wo /home/<utilisateur>/.local/share/livesync-cli/incoming",restrict,from="<IP tailnet de REDACTED-HOST>" ssh-ed25519 …` ;
  chemin **absolu** de `rrsync` dans `command=` (le `PATH` de `sshd` n'est pas
  celui d'un shell) : `/usr/bin/rrsync` (paquet `rsync` ≥ 3.2.4, Debian 12 /
  Raspberry Pi OS bookworm et suivants) ; sinon copie de
  `/usr/share/doc/rsync/scripts/rrsync` (ou `.gz` décompressé) vers
  `/usr/local/bin/rrsync` (0755) et `command="/usr/local/bin/rrsync -wo …"`.
  Chemin `incoming` absolu (pas de `~`). `rrsync` sans `-no-del` accepte le
  `--delete` du dépôt, borné à `incoming/`.
- **Dossiers de travail** : constante `WORK_ONLY_DIRS="Varonis"` (liste séparée par
  des espaces, nom de dossier de premier niveau, pas un nom d'hôte) dans
  `livesync-setup`, `livesync` (`--daemon-exec`) et `vault-git-backup` ; un tel chemin
  dans le coffre (ou, pour la sauvegarde, dans l'arbre d'`origin`) ⇒ code 4 avec
  renvoi au sprint 0 (U16). L'unité porte `RestartPreventExitStatus=4` : pas de
  boucle de redémarrage, une alerte.
- **Hôte de sauvegarde** : donnée chezmoi par coffre `backup = true`, posée sur
  `REDACTED-HOST` seulement (U7, sauf repli §20 étape 9) ; pour un tel coffre en miroir, le script chezmoi lance
  `vault-git-backup --install-timer --instance <coffre>` (si son `backup.env`
  existe). Aucun nom d'hôte dans les scripts ni les unités : les cibles et le
  pousseur sont **uniquement** des données chezmoi par hôte (ou des arguments
  d'`agent-host-setup`). Bascule vers `REDACTED-HOST` = retirer `backup = true` sur
  `REDACTED-HOST` **avant** de le poser sur `REDACTED-HOST`.
- **`vault-git-backup`** : `run [--instance N] [--dry-run]`, `init --instance N
  --remote URL [--branch main]`, `--readonly-clone PATH`, `--install-timer
  --instance N`, `--uninstall-timer --instance N` (désactive N seulement ; modèles
  retirés quand il ne reste aucune instance) ; message de
  commit `vault: backup <hôte> <AAAA-MM-JJTHH:MMZ>` ; `run` = verrou, `fetch`,
  alerte listant les commits étrangers (SHA + auteur), `reset --mixed
  origin/<branche>` (le coffre n'est jamais écrit), politique `.obsidian` dans
  l'index, `add` sans entrées cachées, gardes, commit, `push` sans forçage (D14) ;
  codes 0, 1 (échec ou push refusé, alerte, refait au passage suivant), 2 usage,
  4 refus (`run` sans `backup.env`, c.-à-d. coffre non confié à cet hôte ; canari de secret hors politique ; chemin `WORK_ONLY_DIRS` ; suppression massive = au moins une de : plus de 20 fichiers suivis non cachés supprimés, plus de 10 % d'entre eux, ou disparition d'un dossier de premier niveau présent dans `HEAD` ; **pause puis acceptation automatique (D24)** : marqueur `backup-<instance>.pending` dans le dossier d'état, une seule alerte, acceptation après 24 h d'observation continue du même ensemble (`first_seen`/`last_seen`, écart ≤ 2 périodes de minuterie), ou tout de suite avec `<conf>/<instance>/allow-deletions` (consommé, lié à l'ensemble en pause, jamais permanent) ; `init` sur un autre `origin` ou URL à identifiants ; instance non démon) ; `run` sort en code 0 silencieux si `opt-out` ou `opt-out.d/<instance>` existe (§11).
- **`livesync-bump.yml`** (D19, sprint 5) : `on: schedule` (`cron: '17 5 * * 1'`) +
  `workflow_dispatch` ; `permissions: {}` au niveau du workflow, au job exactement
  `contents: write`, `pull-requests: write`, `actions: write` (§10) ;
  `concurrency: livesync-bump` ; étapes : lire `pin.env` ;
  tags amont (`gh api --paginate repos/vrtmrz/obsidian-livesync/tags`) filtrés par
  `^[0-9]+\.[0-9]+\.[0-9]+(-patch[0-9]+)?-cli$` (pré-versions exclues), plus grand
  par tri numérique en Python (pas `sort -V`) ; pas plus récent ⇒ fin, code 0 ;
  sinon commit du tag (`gh api repos/…/commits/<tag> --jq .sha`, 40 hex), réécriture
  de `LIVESYNC_TAG`/`LIVESYNC_COMMIT` dans `pin.env`, `actions/setup-node` (Node 22),
  `LIVESYNC_SHARE=$PWD/dot_local/share/livesync-cli bash
  dot_local/bin/executable_livesync-update --refresh-lock` (package.json, lockfile,
  SHA), `python3 scripts/test_livesync_update.py` ; commit `chore(livesync): bump
  pin to <tag>` sur `livesync/pin-bump` (repartie de `main`, poussée par `git push
  --force-with-lease`, **seule** poussée forcée admise du dépôt : branche du robot
  `livesync/pin-bump` seulement, jamais `main` ; testé au sprint 5 ; l'invariant « Pas
  de push forcé » ne vise que `vault-git-backup`) ; PR ouverte si aucune n'existe
  (`gh pr list --head livesync/pin-bump --state open`), sinon titre et corps mis à
  jour ; corps : lien `https://github.com/vrtmrz/obsidian-livesync/releases/tag/<tag>`,
  diff des dépendances de `runtime/package.json`, rappel « fusion manuelle, canari
  `REDACTED-HOST` d'abord » ; enfin `gh workflow run validate.yml --ref livesync/pin-bump`.
  Interdits (test) : `gh pr merge`, `--auto`, `secrets.`. Prérequis manuel : réglage
  du dépôt « Allow GitHub Actions to create and approve pull requests » activé.
- **agentsvc** : cible `livesync` (unités `livesync-mirror@*.service`,
  `vault-git-backup@.timer`, portée `--user`) ; `agentsvc update livesync` =
  `livesync-update`.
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
| Charge utile : un seul propriétaire, un seul chemin | `livesync-update` | D15 | `python3 scripts/test_livesync_update.py` + `grep` (INVARIANTS.md) |
| Bump proposé, jamais fusionné automatiquement | `livesync-bump.yml` | D19 | `grep` + `python3 scripts/test_livesync_chezmoi.py` (INVARIANTS.md) |
| Clé de poussée confinée par rrsync | `livesync-update` + README | U21 : `command="/usr/(local/)?bin/rrsync -wo …"` ; aucune commande distante hors `rsync --server` | `grep` + `python3 scripts/test_livesync_update.py` + `python3 scripts/test_livesync_chezmoi.py` (INVARIANTS.md) |
| Aucun secret LiveSync dans le dépôt | §10 | pas de `couchDB_PASSWORD` avec valeur, pas de `passphrase` non vide | `git grep` (INVARIANTS.md) |
| Pas de démon sur un poste | modèle chezmoi + `livesync-setup` | liste §12 | `python3 scripts/test_livesync_chezmoi.py` |
| Opt-out définitif | `livesync-uninstall` | marqueur | `python3 scripts/test_livesync_cli.py` |
| Aucun nom d'hôte codé ; hôte interdit | données chezmoi + marqueur `deny` | `grep` des noms du §3 dans les scripts | INVARIANTS.md |
| Commandes destructrices bloquées | `livesync` | liste §12 | test + `grep` |
| Pas de `--force` git | `vault-git-backup` | — | `grep` |
| Modes | `livesync-setup` | `off cli daemon` | `grep` |

## 14. Open Questions

Tranchées le 2026-12-01 (U7–U18 et défauts du §3) : hôte de sauvegarde
(`REDACTED-HOST`), `REDACTED-HOST` (non cible), noms des coffres et format 1Password
(`LiveSync-<Nom>`, 5 champs), hôtes sans écran, source de Node, clés de
déploiement, utilisateur CouchDB par coffre, préfixes d'écriture, Syncthing,
retrait de `Varonis/` (U16, ex-Q1), CT 207/VM 302 et amorçage sans chezmoi (U17,
ex-Q2), `settings.base.json` = défauts amont (U18, ex-Q3).
Restent (techniques, tranchées par les sprints) :

- [ ] **Q4 (technique, sprint 2)** : version `nodejs` candidate par hôte
  (`apt-cache policy nodejs` sur les Pi et CT Debian, `dnf info nodejs` sur
  Fedora) ; là où elle est < 22.22, mise prend le relais (U11) — à consigner.
- [ ] **Q5 (technique, sprint 2)** : le module natif LevelDB a-t-il un binaire
  précompilé pour linux-arm64 avec Node 22 (sinon `build-essential`/`python3`
  requis sur les Pi) ? Mesurer RAM/temps de construction sur un Pi. **Défaut** :
  pas de binaire ⇒ `npm ci` échoue, code 1, message nommant la dépendance, rien
  installé automatiquement ; Jérôme ajoute la dépendance. Pas d'artefact natif
  partagé entre hôtes (les `node_modules` natifs dépendent de l'architecture et de
  l'ABI Node : la poussée D17 exige donc la même architecture et la même version
  majeure de Node, sinon refus).
- [ ] **Q6 (technique, sprint 5, contrôle go/no-go)** : chezmoi réexpose-t-il
  `[data.livesync]` existant au modèle `.chezmoi.toml.tmpl` lors d'un `--init` ?
  **Défaut** : test de rendu au sprint 5 ; s'il échoue, sprint 5 `BLOCKED` (aucun
  modèle qui régénère `vaults = []` par-dessus des données existantes), question à
  Jérôme ; les sprints 1–4 n'en dépendent pas.

Ouvertes par la fusion de la PR #90 (2026-12-02), **tranchées le même jour (U20)** :

- [x] **Q7 (clé SSH de poussée)** (U20, **resserrée par U21**) : clé dédiée sans
  phrase sur le constructeur, autorisée sur `REDACTED-HOST` et `REDACTED-HOST` **seulement** par
  `command="/usr/bin/rrsync -wo /home/<utilisateur>/.local/share/livesync-cli/incoming",restrict,from="<IP tailnet de REDACTED-HOST>" ssh-ed25519 …` ;
  le récepteur active lui-même (`--activate-incoming`), aucun appel distant. Tant
  que la clé n'existe pas, le `rsync` échoue ⇒ code 1, alerte, marqueur `pushed/<hôte>`
  non écrit, `REDACTED-HOST` garde sa release.
- [x] **Q8 (CT 205 `orcadev`)** (défaut accepté, U20) : cible démon (comme la PR #90) ou non ?
  **Défaut** : non cible, aucune donnée ni `--livesync`.
- [x] **Q9 (constructeur de `REDACTED-HOST`)** : **tranchée autrement (U20)** : `REDACTED-HOST`
  (le moins chargé) construit l'arm64 et pousse à `REDACTED-HOST` et `REDACTED-HOST` (récepteurs) ;
  x86_64 construit localement (D20).
- [x] **Q10 (crochet au lieu de minuterie)** (défaut accepté, U20) : accepter que le bump arrive par le
  script chezmoi, le crochet `agents-update` et la main, sans minuterie hebdomadaire
  (D16) ? **Défaut** : oui.
- [x] **Q11 (garde réduite à la construction)** (défaut accepté, U20) : accepter qu'un hôte < 1 900 000 kio reste
  récepteur au lieu d'être sauté entièrement (D18) ? **Défaut** : oui.
- [x] **Q12 (copie `/usr/local/bin`)** (défaut accepté, U20) : accepter l'écart possible entre la copie
  du crochet et `~/.local/bin/livesync-update` entre deux passages
  d'`agents-update` (signalé par `updater=stale`) ? **Défaut** : oui.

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
  - `python3 scripts/test_livesync_update.py` (repris de la PR #90, complété :
    épinglage, lockfile, Node, garde, verrou, poussée/récepteur, migration,
    portabilité bash 3.2 ; chargement réel du module natif simulé par faux `node`) ;
  - `python3 scripts/test_livesync_settings.py` (pin, modèle de réglages,
    `livesync-settings`) ;
  - `python3 scripts/test_livesync_cli.py` (setup, enveloppe, opt-out,
    portabilité bash 3.2 par recherche de bash4-ismes) ;
  - `python3 scripts/test_livesync_daemon.py` (unité, amorçage, garde démon, mise à
    jour + retour arrière, agentsvc) ;
  - `python3 scripts/test_vault_git_backup.py` (vrai `git` dans un bac à sable avec
    dépôt nu local, commits étrangers, canari, politique `.obsidian`, garde
    `Varonis/`, entrées cachées) ;
  - `python3 scripts/test_livesync_chezmoi.py` (y compris le workflow
    `livesync-bump.yml` : permissions, interdits, motif de tag, exécution simulée
    des étapes avec faux `gh`/`npm`) ; (rendu du modèle de données pour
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

**Sprint 0 — prérequis manuels (Jérôme, jamais exécutés par un agent ; destructifs
ou hors de ce dépôt)** :
- (a) vérifier que le coffre `varonis` (sa propre base CouchDB) contient toutes les
  notes de `jsoyer/Varonis/` : diff des listes de fichiers et des contenus (ex.
  `diff -r` entre `Varonis/` du clone `jsoyer` et le dossier du coffre `varonis`) ;
  rien ne continue tant qu'une note manque ;
- (b) supprimer `Varonis/` du coffre `Jsoyer` **dans Obsidian** (plugin LiveSync
  actif) pour que la suppression se propage à la base CouchDB `jsoyer` ; vérifier
  ensuite sur un autre poste que le dossier a disparu ;
- (c) commiter le retrait dans `jsoyer/obsidian-vault` (`git rm -r Varonis .stfolder
  .stignore`, push normal) ;
- (d) facultatif, Jérôme seul : purge d'historique par `git filter-repo --path Varonis
  --invert-paths` puis force-push, **après** une sauvegarde complète (`git clone
  --mirror`) et avant de poser la règle anti force-push ; chaque clone doit ensuite
  être recloné ;
- (e) garde automatique (codée aux sprints 3 et 4, §12 « Dossiers de travail ») : le
  miroir et `vault-git-backup` refusent tant qu'un chemin `Varonis/` existe ;
- créer les éléments `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis`, les
  trois bases CouchDB et un utilisateur CouchDB CLI par coffre ; une clé de
  déploiement + une règle GitHub anti force-push par dépôt de coffre (après (d)).
Les sprints 1–5 n'en dépendent que pour les essais réels.

| Sprint | Titre | Dépend de | Batch | Modèle | Parallèle avec | Code de la PR #90 repris |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | Charge utile épinglée — `livesync-update` | — | 1 | sonnet | — | `executable_livesync-update`, `test_livesync_update.py` (fichiers) ; hunks `agents-update`, `test_obsidian_update.py`, `validate.yml` |
| 2 | Réglages, installateur d'instances, enveloppe et désinstallation (mode `cli`) | 1 | 2 | sonnet | — | — |
| 3 | Mode démon Linux et agentsvc | 1, 2 | 3 | sonnet | 4 | — (consomme le crochet du sprint 1) |
| 4 | Sauvegarde GitHub unique (`vault-git-backup`) | 1, 2 (lit seulement `instance.env` ; le mode démon est simulé par un `instance.env` écrit à la main dans le bac à sable, aucun code du sprint 3 appelé) | 3 | sonnet | 3 | — |
| 5 | Intégration chezmoi, CT d'agents, CI, bump automatisé et documentation | 1, 2, 3, 4 | 4 | sonnet | — | hunk « étape 9 » d'`agent-host-setup` (rendu opt-in), section README (réécrite) ; hunk `.chezmoiignore.tmpl` **rejeté** |

(Le sprint 5 vient en dernier : il câble chezmoi, les CT et la CI pour les scripts
des sprints 3 et 4.)

### Sprint 1 → `sprints/01-charge-utile-livesync-update.md`
**Objectif :** reprendre `livesync-update` et le crochet `agents-update` de la PR #90
(commit de reprise seul d'abord), puis les ramener au PRD : `pin.env`, notre
lockfile `runtime/`, Node U11, disposition unique `releases/current/previous`,
verrou, alerte, opt-in, poussée/récepteur vérifiés, garde D18, migration,
portabilité macOS. **Effort :** L.

### Sprint 2 → `sprints/02-reglages-installateur-enveloppe.md`
**Objectif :** `settings.base.json` (défauts amont, U18), `livesync-settings`
(réglages 0600 depuis 1Password ou stdin), `livesync-setup` (instances, mode `cli`,
appelle `livesync-update --install`, ne construit jamais), enveloppe `livesync`,
désinstallation définitive. **Effort :** L.
Crée `settings.base.json`, `livesync-settings`, `livesync-setup`, `livesync`,
`livesync-uninstall`, `scripts/test_livesync_settings.py`,
`scripts/test_livesync_cli.py` ; modifie `.github/workflows/validate.yml`.

### Sprint 3 → `sprints/03-demon-linux-agentsvc.md`
**Objectif :** mode démon (unité modèle, amorçage sûr, linger, gardes LevelDB,
`Varonis/` et Syncthing), redémarrage des instances par `livesync-update`, ligne
`update_hook`, cible agentsvc. **Effort :** M.

### Sprint 4 → `sprints/04-sauvegarde-github.md`
**Objectif :** `vault-git-backup` par coffre sur un seul hôte (`REDACTED-HOST`), commit
seul, politique `.obsidian`, clones en lecture seule. **Effort :** M.

### Sprint 5 → `sprints/05-integration-chezmoi-ct-docs.md`
**Objectif :** opt-in chezmoi, garde poste, CT via `agent-host-setup`, amorçage
sans chezmoi (U17), CI, workflow de bump `livesync-bump.yml` (D19), docs. **Effort :** M.

## 18. Execution Log

Rempli pendant l'exécution (`progress.json`).

## 19. Learnings

Rempli après les sprints (`/compound`).

## 20. Déploiement et suivis (hors dépôt)

**Grille de déploiement (manuelle, après fusion des 5 sprints)** — recopiée et
remplie dans `sprints/05-integration-chezmoi-ct-docs.md` :
1. Sprint 0 fait (retrait de `Varonis/` a–c, (d) facultatif, U16 ; éléments `LiveSync-Noxys`,
   `LiveSync-Jsoyer`, `LiveSync-Varonis` ; bases, utilisateurs CLI, clés, règles).
2. Constructeur puis Pi canari (`REDACTED-HOST`, récepteur D17, U20) : vérification
   manuelle `test -x /usr/bin/rrsync` sur `REDACTED-HOST` (sinon repli §12) ; clé de poussée dédiée de `REDACTED-HOST` autorisée
   sur `REDACTED-HOST` par la ligne `rrsync -wo` du §12 (Q7, U21) ; données de `REDACTED-HOST` :
   `noxys`, `jsoyer` en `mirror = false` (CLI seulement avant la porte 2b) et
   `push_to = ["REDACTED-HOST"]` ; `chezmoi apply` sur `REDACTED-HOST` (construction en basse
   priorité + poussée, aucun `npm` sur `REDACTED-HOST`) ; `build = false` dans les données
   de `REDACTED-HOST` ; puis sur `REDACTED-HOST` `chezmoi apply` → `livesync-setup --check --instance
   <coffre>` vert pour chaque coffre ; note créée sur le Mac visible dans
   `~/vaults/<coffre>` en ≤ 60 s ; fichier écrit sur le Pi visible dans Obsidian en
   ≤ 60 s.
   2b. Arrêter le démon du canari, modifier une note depuis le Mac, toucher (mtime
   postérieur d'au moins 60 s à l'édition du Mac, contenu ancien) la même note sur le Pi, redémarrer : la version du Mac
   doit l'emporter ou un conflit doit apparaître ; sinon désactiver le démon et
   rouvrir la décision D6. **Porte** : aucune autre activation de démon (étapes 3
   et suivantes, `REDACTED-HOST` compris) avant que 2b ait passé ; seul `REDACTED-HOST` porte
   `mirror = true` d'ici là.
3. Hôtes sans écran **sans chezmoi** (CT 211, puis CT 210 et CT 207 `openbot`,
   U17) — **amorçage A (recommandé)** : installer `chezmoi` (paquet de la
   distribution ou binaire officiel vérifié), écrire à la main
   `~/.config/chezmoi/chezmoi.toml` avec `machine_profile = "debian"` (profil
   sans écran), `package_profile = "base"` et le bloc `[data.livesync]` (`noxys`,
   `jsoyer`, `mirror = true`, `backup = false`), puis `chezmoi init --apply
   jsoyer` : le modèle conserve ce bloc (sprint 5 « Conservation ») et le script
   `run_onchange` installe ; réglages par stdin, puis `chezmoi apply` (ou
   `livesync-setup --mode daemon --instance <n>`) pour l'amorçage et l'activation.
   **Amorçage B (repli)** : `agent-host-setup --livesync noxys,jsoyer` depuis un
   clone à un SHA de `main` noté dans la grille, réglages par stdin, second
   `livesync-setup --mode daemon --instance <n>` ; les bumps exigent alors une
   recopie manuelle. Dans les deux cas : si `--check` affiche `linger=no` (code 1,
   commande affichée), lancer la commande affichée en root (`pct exec`/console)
   avant de juger le `--check` (vert exige `linger=yes`). VM 302 (`REDACTED-HOST`,
   chezmoi) : vérifier `chezmoi data` (profil sans écran, sinon `mirror` ramené
   à `cli`), ajouter les coffres, `chezmoi apply` ; puis `REDACTED-HOST` (récepteur :
   `build = false`, `rrsync` présent et clé de `REDACTED-HOST` autorisée par la ligne `rrsync -wo`, `REDACTED-HOST` ajouté à `push_to` de
   `REDACTED-HOST`, poussée vérifiée avant son `chezmoi apply`). Même essai que l'étape 2
   sur chaque hôte. CT 205 (`orcadev`) : non cible (U20). Sur un CT en amorçage B, vérifier aussi que le crochet
   `agents-update` existe (`update_hook=yes`, informatif).
4. Mac : `noxys`, `jsoyer`, `varonis` en CLI ; `livesync --instance <coffre> sync` puis `livesync
   --instance <coffre> ls | head` ; aucune unité/LaunchAgent LiveSync.
5. `livesync-uninstall --instance noxys --yes` puis `--instance jsoyer --yes` sur le canari, puis `chezmoi apply` ⇒ rien de réinstallé ;
   `livesync-setup --force --instance noxys` (puis `--instance jsoyer`) ⇒ réinstallé.
6. `REDACTED-HOST` (après la porte 2b) : d'abord `mirror = true` pour `noxys` et `jsoyer`,
   `chezmoi apply`, `livesync-setup --check` vert (démon actif) ; puis pour `noxys` et
   `jsoyer` (jamais `varonis`, U14 ; `init` refuse tant
   que `Varonis/` existe, U16), `vault-git-backup init` (lire les avertissements du
   canari : rotation/purge si un secret `.obsidian` est dans l'historique), un passage
   `run`, commit visible sur le dépôt GitHub du coffre (politique `.gitignore`
   incluse), `.obsidian/` intact hors fichiers de la politique ; sur chaque clone
   servant de dossier Obsidian, copier `.obsidian/plugins/*/data.json` et
   `workspace*.json` avant le `pull` suivant, puis les remettre.
7. Tous les autres clones : sous Linux `vault-git-backup --readonly-clone <chemin>`; sur macOS (`vault-git-backup` est Linux seulement, §8) : à la main `git -C <chemin> remote set-url --push origin DISABLED`.
8. Hôtes interdits : sur un hôte géré par chezmoi, `livesync.deny = true` dans ses
   données puis `chezmoi apply` ⇒ marqueur `deny` ; sur les hôtes exclus **sans
   chezmoi** (§3 : `REDACTED-HOST`, `REDACTED-HOST`, `docker`, `REDACTED-HOST`,
   `REDACTED-HOST`, `REDACTED-HOST`), marqueur posé **à la main** : `mkdir -p -m 0700
   ~/.config/livesync-cli && install -m 0600 /dev/null ~/.config/livesync-cli/deny`
   (même effet : `livesync-setup` code 4) ; ces hôtes ne reçoivent de toute façon
   aucun élément `LiveSync-*`.
9. Repli `REDACTED-HOST` (seulement si `REDACTED-HOST` est hors service depuis plus de 72 h ;
   `REDACTED-HOST` doit alors être « sans écran » au sens §12, sinon `mirror = true` est
   ramené à `cli` et `init` refuse) : retirer
   `backup = true` sur `REDACTED-HOST` (si joignable), le poser dans les données de
   `REDACTED-HOST` **avec `mirror = true`** (dérogation à U8 prévue à U8 : `REDACTED-HOST`
   devient un hôte démon ordinaire le temps du repli ; aucune option de
   contournement des gardes poste/écran n'existe ; si `REDACTED-HOST` n'est pas « sans
   écran », le repli est impossible : sauvegarde suspendue, alerte, attente du
   retour de `REDACTED-HOST`), `chezmoi apply`, `init` par coffre ; jamais deux pousseurs en même
   temps ; au retour de `REDACTED-HOST`, opération inverse et `livesync-uninstall` sur
   `REDACTED-HOST`.

**Évolution prévue (sans sprint) :** l'hébergement des agents (paseo, t3code,
openbot) pourrait passer sur un VPS Contabo, l'un de Contabo/`ovh-noxys` restant
dédié au produit, et Proxmox pourrait être arrêté (CT 207/210/211 et VM 302
disparaîtraient ; le VPS d'agents suivrait l'amorçage A). Comme les cibles ne sont que des données par hôte, rien n'est à
modifier dans le dépôt : le futur VPS d'agents devient une cible miroir sans
écran (`agent-host-setup --livesync …` ou données chezmoi) avec un durcissement
d'hôte exposé à Internet — réglages 0600, aucun identifiant CouchDB/admin autre
que l'utilisateur CLI du coffre, ensemble de coffres restreint au besoin des
agents (`noxys`, `jsoyer` au plus ; **jamais `varonis`**). Le VPS produit garde `deny = true`. `REDACTED-HOST`
reste le pousseur de sauvegarde quel que soit le sort de Proxmox.

**Bump d'épinglage (D19)** : la PR hebdomadaire `livesync/pin-bump` est relue
(notes de version, diff du lockfile, CI verte), fusionnée à la main ; `REDACTED-HOST`
reconstruit et pousse dans l'ordre de `push_to` (`REDACTED-HOST` en tête : canari,
`livesync-update --check` et un aller-retour de note) ; les autres hôtes ne sont
vérifiés qu'après le canari ; échec du canari ⇒ revert de la PR sur `main` (les
hôtes reviennent à `previous` au passage suivant).

**Suivis :** Windows (service ou tâche planifiée) ; LaunchAgent macOS (exigerait de
redéfinir « sans écran » pour macOS, §12) ; retrait automatique d'un coffre sorti de la liste chezmoi ; supervision du retard de
synchro (`livesync info` d'une note sentinelle) si le besoin apparaît.

## 21. Revue de la PR #90

PR #90 `feat(livesync): add livesync-update` (branche `feat/livesync-cli`, tête
`e69e776a2620de85aff91a47da94572d55863ecf`, base `4bc0b148`), relue le 2026-12-02 :
code, tests, README, corps et commentaires. Les 4 remarques du robot de revue
(`TimeoutStopSec`, lien atomique, poussée redondante, conservation
d'`obsidian.conf`) sont déjà corrigées par les derniers commits de la PR. `git apply
--check` des hunks repris est propre sur `main` @ `6a12f6a2`. La PR #90 reste ouverte
(ni fermée ni fusionnée) : son code entre par le sprint 1.

**Adopté (avec sprint) :**
- `dot_local/bin/executable_livesync-update` comme base du propriétaire unique de la
  charge utile (sprint 1, D15) : construction, test de démarrage avant bascule,
  échange atomique de `current`, poussée `rsync` (`--bwlimit`, `ionice` ;
  `--copy-dest` et l'appel distant abandonnés par U21), garde matérielle (réduite,
  D18), format de tag.
- `scripts/test_livesync_update.py` (14 tests) comme base des tests du sprint 1.
- Hunk `executable_agents-update` : boucle `for hook in obsidian-update
  livesync-update` en `ExecStopPost=-/usr/local/bin/<hook>`, `TimeoutStopSec=30min`,
  retrait d'`obsidian.conf` seulement si le remplaçant est écrit ; hunks
  `test_obsidian_update.py` et `validate.yml` (sprint 1, D16).
- Modèle récepteur/constructeur pour `REDACTED-HOST` (sprint 1 + données sprint 5, D17).
- Hunk « étape 9 » d'`agent-host-setup` (sprint 5, rendu opt-in derrière
  `--livesync`) ; section README (sprint 5, réécrite).

**Rejeté (et pourquoi) :**
- « Dernier tag `*-cli` » au lieu d'un tag + commit épinglés : contraire à D1 (bump =
  commit relu, retour arrière = tag précédent).
- `npm install --omit=dev` sans lockfile : versions différentes d'un hôte à l'autre ;
  remplacé par `npm ci --omit=dev` sur notre lockfile (§8).
- `node` pris dans le `PATH` et enveloppe `~/.local/bin/livesync-cli` exposant toutes
  les commandes amont (dont `rebuild`, `fetch`, `remote-*`) : remplacés par U11
  (`node-path` figé) et l'enveloppe `livesync` (§12).
- Installation par défaut à l'étape 9 d'`agent-host-setup` : contraire à l'opt-in par
  hôte et à CT 205 non tranché ; étape gardée derrière `--livesync`.
- Hunk `.chezmoiignore.tmpl` (`livesync-update` Linux seulement) : macOS en a besoin
  (postes en `cli`).
- Une seule version conservée (suppression des autres) : remplacé par
  `current`/`previous`.
- Instance unique (pas de multi-coffres) : remplacé par U12/D5 (le payload reste
  commun, les instances sont au sprint 2).

**Bogues relevés (corrigés au sprint 1 ou 5, chacun couvert par un test) :**
- `executable_livesync-update:78` `mv -T` : GNU seulement, échoue sur macOS ⇒
  `python3 os.replace`.
- `:58` mémoire lue dans `/proc/meminfo` seulement : sur macOS la garde saute
  toujours ⇒ `sysctl -n hw.memsize`.
- `:115` `sort -V` : absent du `sort` BSD ⇒ inutile (tag épinglé).
- `:79` supprime toutes les autres versions : plus de retour arrière, et peut
  supprimer une release `.push` en cours de réception ⇒ `previous` gardé, nettoyage
  limité aux releases ni `current` ni `previous` ni en cours.
- Pas de verrou : crochet `agents-update`, chezmoi et main peuvent se chevaucher ⇒
  `update.lock`.
- `:139` `npm install --omit=dev` sans lockfile (voir « Rejeté »).
- `:112-117` construit le dernier tag sans contrôle de commit ⇒ code 4 si commit ≠
  `LIVESYNC_COMMIT`.
- `:87` et `:141` test de démarrage `--help` seulement : le module natif LevelDB
  n'est jamais chargé ⇒ test qui ouvre une base temporaire.
- `:103` `command -v` sur le récepteur dans un `PATH` SSH non interactif, sans
  préflight avant `rsync` ⇒ plus aucun appel distant (U21) : dépôt `rrsync -wo`
  puis activation locale par le récepteur.
- `:96` « à jour » comparé sur le tag seul ⇒ clé de release tag + commit.
- `:63-66` enveloppe : `node` du `PATH` et commandes destructrices exposées (voir
  « Rejeté »).
- Le récepteur garde le chemin `node` du constructeur ⇒ `node-path` réécrit à
  l'activation.
- Seuil 1 900 000 kio limite pour un Pi de 2 Gio (`MemTotal` ≈ 1,8 M) ⇒ garde
  réduite à la construction (D18), récepteur possible.
- `executable_agents-update` : `ExecStopPost=-` ignore les échecs sans alerte ⇒
  alerte dans `livesync-update` ; la copie `/usr/local/bin` dérive de la copie
  chezmoi ⇒ `updater=stale` (Q12).
- `agent-host-setup` étape 9 installée par défaut (voir « Rejeté »).
- Tests : plusieurs se contentent de chercher une chaîne dans le script ⇒ remplacés
  par des exécutions dans un bac à sable (faux `node`/`npm`/`git`/`ssh`/`rsync`).

**Erreur du plan précédent corrigée au passage :** l'échange de lien `ln -sfn` puis
`mv -f` du plan du 2026-12-01 n'est pas atomique sur BSD (`mv` d'un lien vers un
lien de répertoire déplace **dans** le répertoire) ⇒ `python3 os.replace` partout.
