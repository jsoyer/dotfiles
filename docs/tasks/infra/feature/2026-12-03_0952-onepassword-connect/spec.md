# 1Password Connect et coffre `Infra` pour les secrets machine : PRD

> **Statut : PROPOSÉ** (planification seule, aucune implémentation). Build Candidate
> `build-candidate/onepassword-connect` à poser sur `main` après relecture et fusion
> de la PR de planification (pas de tag dans la branche `plan/onepassword-connect`).
> Toute modification de périmètre passe ensuite par une décision datée en §14.
> **Révision du 2026-12-03 (hôtes sans écran « de voyage »)** : `op_backend` reste
> défini par profil mais **toujours surchargeable par hôte** (choix à l'init,
> modifiable ensuite dans `chezmoi.toml`) ; cas « headless de voyage » documenté
> (D4, §5 US6, §12) ; test « la surcharge gagne sur le défaut du profil » (sprint 2).
> **Révision du 2026-12-03 (revue de spec)** : fermeture par défaut (config absente
> ⇒ code 3, jamais de repli implicite), budgets de délai chiffrés et lecture groupée
> (`--batch`) pour fleet ; Q3/Q5/Q6/Q7 tranchées par Jérôme (§9 D13-D16) ; Q1/Q2/Q4/Q8
> deviennent des portes du sprint 0 (§14, `progress.json` `sprint_0.gates`).

## 1. What & Why

**Problème.** Tous les secrets utilisés sans surveillance (alertes Telegram, fleet,
`secrets.zsh`, futurs réglages LiveSync) vivent dans le coffre personnel `Private`
et ne sont lisibles que là où `op` est connecté à un compte humain (application de
bureau + biométrie, ou session interactive). Conséquences :

- les hôtes sans écran (Pi, CT/VM Proxmox, serveurs) n'ont pas de chemin de lecture
  automatisé : `run_onchange_generate-secrets` ne se rend même pas sans `op`
  (`lookPath "op"`), `agent-alert.conf` y est écrit à la main, la clé publique des
  masters fleet est lue « si `op` est connecté » ;
- un serveur 1Password Connect ne peut **pas** lire le coffre `Private` ; un compte de
  service non plus. Tant que les secrets machine restent dans `Private`, aucun accès
  machine révocable par hôte n'est possible ;
- les identifiants d'administration (Proxmox, routeurs, DNS, Cloudflare, registraire)
  sont mélangés aux secrets machine : rien ne garantit qu'un futur jeton machine ne
  les verra pas.

**Résultat voulu.**

1. Un coffre partagé **`Infra`** contient **tous les secrets machine** ; le dépôt ne
   les référence que par `op://Infra/<élément>/<champ>`.
2. Un coffre **`Infra-Admin`** (bureaux de Jérôme seulement) contient les accès
   d'administration ; il n'est accordé à **aucun** jeton Connect, jeton machine ni
   compte de service, et le dépôt ne le référence jamais.
3. Un point d'entrée unique **`secret-read op://…`** essaie les backends dans l'ordre
   fixé par la donnée chezmoi par hôte `op_backend` (`connect` | `cloud` | `auto`),
   n'expose à chaque essai que les variables du backend essayé, journalise le backend
   qui a servi (jamais le secret), alerte (limité) sur un repli `auto` → cloud, et
   **ne fait jamais écrire un fichier vide ou partiel** : un échec conserve les
   fichiers déjà générés.
4. Un jeton Connect **par hôte** (lecture seule, coffre `Infra` seulement), stocké
   0600 hors dépôt, révocable hôte par hôte.

**Justification maintenant.** La migration Telegram (PR #91) a rendu les alertes
dépendantes de `op://Private/Telegram` ; le plan LiveSync (`build-candidate/livesync-cli-v2`,
non exécuté) ajoute des éléments `LiveSync-<Coffre>` lus par des hôtes sans écran ;
l'infra peut quitter Proxmox pour un VPS Contabo. Poser le coffre `Infra` et le
lecteur unique avant ces chantiers évite de câbler deux fois.

## 2. Correctness Contract

**Audience.** Jérôme, qui exploite ~15 hôtes (postes macOS, Fedora, Pi, CT/VM
Proxmox, Windows), et l'automatisation qui lit des secrets sans surveillance :
chezmoi (`run_onchange_generate-secrets`, `chezmoi-autoupdate`), fleet (orchestrateur
sur les masters `REDACTED-HOST`/`REDACTED-HOST`, installation de l'agent), `agent-alert`.
Décision prise à partir de la sortie : « cet hôte a-t-il ses secrets à jour, par quel
chemin, et dois-je intervenir ? ».

**Vérification (réponse de Jérôme, déduite).** Sur le canari `REDACTED-HOST` :
`secret-read --backend <b>` pour chaque backend ; Connect arrêté ⇒ un hôte `connect`
échoue bruyamment et garde ses fichiers, un hôte `auto` se replie et envoie **une**
alerte Telegram ; `git grep "op://Private"` ne montre plus que des références
personnelles de bureau ; tests avec faux `op` et faux Connect prouvant qu'aucun
secret n'apparaît en argv ni dans les journaux et que l'environnement est isolé par
backend.

**Failure Definition.** Un hôte perd ses secrets **en silence** (alertes mortes,
bootstrap fleet en échec) ou reste **en silence** sur le cloud pour toujours (Connect
cassé sans que personne ne le sache).

**Danger Definition.** Un jeton ou un secret dans un journal, en argv ou dans git ;
`Infra-Admin` ou `Private` lisibles par une machine ; une donnée Varonis (employeur)
dans Connect ou `Infra`.

**Uncertainty Policy.** Backend injoignable ⇒ garder le fichier existant, échouer
bruyamment, ne jamais écrire de secret vide. En planification/exécution : **Stop**
pour tout ce qui touche jetons, coffres, sudoers, ACL Tailscale ; **Flag** pour le
reste.

**Risk Tolerance.** Zéro pour la sécurité : un refus (secret non lu, fichier
conservé, alerte) vaut toujours mieux qu'une réponse fausse ou un repli
silencieux. Déploiement canari d'abord (`REDACTED-HOST`), puis le reste.

**Termes définis (utilisés partout dans ce PRD).**
- **Hôte configuré** : `secret-read --status` affiche `connect=ok` **ou** `cloud≠none`
  (et le fichier `~/.config/secret-read/config` existe et s'analyse).
- **Hôte non configuré** (`unconfigured`) : fichier de config absent ou illisible,
  ou `OP_BACKEND=connect` sans `OP_CONNECT_HOST`/jeton, ou `OP_BACKEND=cloud` avec
  `OP_CLOUD_MODE=none`.
- **Alerte inattendue** : toute alerte `secret-read` dont le type n'est pas
  `fallback` ou `connect-down`, ou toute alerte `fallback`/`connect-down` d'un hôte qui
  n'est pas volontairement hors du tailnet, sur une fenêtre de 7 jours.
- **Budgets de délai** (§8) : Connect 3 s par requête, budget Connect par appel = `min(20, 3 + 6n)` s (n = éléments distincts : n=1 ⇒ 9 s, n=2 ⇒ 15 s, n≥3 ⇒ plafond 20 s) ;
  au plus `1 + 2n` requêtes par appel (1 recherche du coffre par nom, une fois par appel ; puis par élément distinct 1 recherche par titre + 1 détail) ; `op` ≤ 15 s par appel ; pire cas absolu d'un appel `auto` = 20 + 15 = **35 s** ; les
  appelants qui l'enrobent d'un minuteur lui laissent **40 s**.

## 3. Context Loaded

- `CLAUDE.md` (dépôt) : chezmoi, profils, `can-sudo`, fleet (`docs/FLEET.md`,
  Python 3.9 stdlib, tests `uvx pytest scripts/test_fleet_*.py`), **sudoers/ACL :
  revue de Jérôme avant fusion** (fusion sur `main` = déploiement par
  `chezmoi-autoupdate`).
- Mémoire : sources chezmoi doubles (`~/.local/share/chezmoi` ≠ dépôt de travail) ;
  interpréteurs macOS d'origine (bash 3.2, Python 3.9 : pas de PEP 604 hors
  annotations différées, pas de `match`) ; Mac de travail `mac-pro` exclu du fleet
  et de **toutes** les alertes ; alertes via un assistant unique (`agent-alert`) ;
  hébergement susceptible de bouger (Contabo, arrêt Proxmox) ⇒ hôtes pilotés par
  les données ; **ne jamais déplacer un tag poussé**.
- `docs/tasks/infra/feature/2026-11-24_1757-telegram-migration/` : élément
  `op://Private/Telegram` (champs `bot-token`, `chat-id`, `thread-fleet|agents|chezmoi|media`),
  `fleet.yml` porte des références seulement, `agent-alert.conf` généré 0600,
  jeton jamais en argv (`curl --config -`), bots Vigil hors dépôt (un élément par bot).
- `docs/tasks/infra/feature/2026-12-01_0950-livesync-cli/` (`build-candidate/livesync-cli-v2`,
  non exécuté) : éléments `LiveSync-Noxys`, `LiveSync-Jsoyer`, `LiveSync-Varonis`
  lus par `op item get "LiveSync-<Nom>" --vault Private` (spec §12 `livesync-settings`,
  §10 transfert par stdin). Voir §20.3 pour le report vers `Infra`.
- `dot_local/bin/executable_dotfiles-generated-config` : lectures `op item get "Shell
  Secrets" --vault Private` et `op item get Telegram --vault Private` (JSON
  `fields[].label/value`), validation stricte, publication atomique, **ancien fichier
  conservé sur tout échec** (`ConfigError`), `op` lancé avec `timeout=60` ; sous-commande
  `ssh` lit le document `Private/SSH Config` sur macOS seulement.
- `.chezmoiscripts/03-configure/run_onchange_generate-secrets.sh.tmpl` : rendu seulement
  si `lookPath "op"` ; sort en 0 sans compte/sans session ; `alert` sauté sur `mac-pro`.
- `dot_local/share/fleet/lib/notify.py` : **point d'étranglement unique** des lectures
  fleet, `default_op_runner(["op","read",ref])` (binaire surchargeable par `FLEET_OP`,
  sortie plafonnée 4096 o, stderr jeté, minuteur 20 s) ; utilisé par
  `resolve_telegram`, `api_opnsense.read_secret`, `api_homeassistant`, `bootstrap.py`
  (`OP_ITEM = "op://Private/Fleet"`, clés publiques des masters).
- `.chezmoiscripts/03-configure/run_onchange_install-fleet-agent.sh.tmpl` :
  `OP_ITEM="op://Private/Fleet"`, lit `public-key-<master>` pour `authorized_keys`
  (`restrict,command=…`) — **surface d'accès** : revue de Jérôme.
- Agents fleet (`fleet-agent.sh`, `fleet-agent.ps1`) : ne lisent **aucun** secret
  1Password ; le jeton Telegram vient du fichier `TELEGRAM_TOKEN_FILE` (0600) de
  `pull.conf`, provisionné à la main (`docs/FLEET.md` §pull). `fleet-bootstrap.ps1`
  ne lit aucun secret (test `test_fleet_windows_contract.py` l.544).
- `.chezmoi.toml.tmpl` : seul modèle qui appelle `onepasswordRead` (clé publique
  age, macOS avec l'application 1Password) ; pas de section `[onepassword]` ;
  données par hôte posées par `promptBoolOnce`/`promptStringOnce` (modèle à suivre
  pour `op_backend`).
- `bin/executable_media_automation.py` : jeton Telegram depuis le TOML chiffré age
  (`bin/media_automation/encrypted_private_media_automation.toml.tmpl`) ou
  `TELEGRAM_BOT_TOKEN` (env). Le TOML chiffré n'a pas pu être déchiffré ici (porte G3).
- `dot_zshrc.tmpl` / `dot_bashrc.tmpl` : chargent `~/.zsh/*.zsh` / `~/.bash/*` par
  glob ⇒ un second fichier de secrets est chargé sans câblage, **ordre non garanti**
  (d'où l'invariant « une étiquette vit dans un seul élément »).
- Skill plan : `prd-template-full.md`, `sprint-extraction-protocol.md`,
  `correctness-discovery.md`.

### 3.1 Inventaire des références 1Password (dépôt, hors `docs/tasks`)

Commande : `git grep -n "op://" -- ':!docs/tasks'` + références sans `op://`
(`--vault Private`, `OP_VAULT="Private"`). Relevé du 2026-12-03 sur `origin/main`
`4241f036`. **MACHINE** ⇒ `op://Infra/…` ; **BUREAU-PERSO** ⇒ reste `op://Private`
(lu seulement sur un poste par l'application 1Password, jamais par une machine) ;
**NEUTRE** ⇒ exemple générique, fixture de test, contrôle de préfixe ou historique
(inchangé).

| # | Fichier:ligne | Référence | Classe | Consommateur / raison | Sprint |
|---|---|---|---|---|---|
| 1 | `.chezmoiscripts/03-configure/run_onchange_generate-secrets.sh.tmpl:9` | `op://Private/Shell Secrets` (commentaire) | MACHINE (scindé) | `secrets.zsh` sur tous les hôtes ⇒ champs machine dans `Infra/Shell Secrets`, reste personnel dans `Private/Shell Secrets` (§12.6) | 3 |
| 2 | idem `:11` | `op://Private/Telegram` (commentaire) | MACHINE | `agent-alert.conf` | 3 |
| 3 | `dot_local/bin/executable_dotfiles-generated-config:177` | `item get "Shell Secrets" --vault Private` | MACHINE (scindé) | `secrets.zsh`/`secrets.bash` | 3 |
| 4 | idem `:295` | `item get Telegram --vault Private` | MACHINE | `agent-alert.conf` | 3 |
| 5 | `scripts/test_generated_config.py:371` | `item get Telegram --vault Private` | MACHINE | test du n°4 | 3 |
| 6 | `docs/GENERATED_CONFIG.md:28` | `op item get Telegram --vault Private` | MACHINE | doc du n°4 | 3 |
| 7 | `.chezmoiscripts/03-configure/run_onchange_install-fleet-agent.sh.tmpl:39` | `op://Private/Fleet` | MACHINE | clés publiques masters ⇒ `authorized_keys` | 4 |
| 8 | `dot_local/share/fleet/lib/bootstrap.py:60` | `op://Private/Fleet` | MACHINE | `fleet bootstrap` (omv, pikvm, macOS, windows) | 4 |
| 9 | `dot_local/share/fleet/fleet.yml:23` | `op://Private/Telegram/{bot-token,chat-id,thread-fleet}` (3 réf.) | MACHINE | canal Telegram fleet | 4 |
| 10 | `dot_local/share/fleet/fleet.yml:34` | `op://Private/Fleet/opnsense-api-{key,secret}` (2 réf.) | MACHINE | clé API OPNsense **restreinte aux mises à jour** (vérifiée par `verify_privileges`) ; l'identifiant admin OPNsense, lui, va dans `Infra-Admin` (§10) | 4 |
| 11 | `dot_local/share/fleet/fleet.yml:35-37` | `op://Private/Fleet/ha-{dijon,nice,garage}-token` (3 réf.) | MACHINE | Home Assistant (mises à jour) | 4 |
| 12 | `dot_local/share/fleet/agent/fleet-bootstrap.ps1:23` | `op://Private/Fleet/public-key-<master>` (commentaire) | MACHINE | doc du contrat Windows | 4 |
| 13 | `scripts/test_fleet_windows_contract.py:545` | `op://Private/Fleet/public-key-<master>` | MACHINE | test du n°12 | 4 |
| 14 | `scripts/test_fleet_inventory.py:571-573` | `op://Private/Telegram/…` (3) | MACHINE | test inventaire | 4 |
| 15 | `scripts/test_fleet_inventory.py:591` | `op://Private/Fleet/t` | MACHINE | test (ancien bloc ntfy refusé) | 4 |
| 16 | `scripts/test_fleet_report.py:1368-1369` | `op://Private/Telegram/…` (3) | MACHINE | test canal Telegram | 4 |
| 17 | `docs/FLEET.md:237,351,356,407,426,437,478` (7 lignes) | `op://Private/Fleet/…`, `op://Private/Telegram/…` | MACHINE | doc fleet (dont le provisionnement du fichier jeton Windows/Unix l.351-356) | 4 |
| 18 | `docs/CHEZMOISCRIPTS.md:110` | `op://Private/Fleet/public-key-<master>` | MACHINE | doc du n°7 | 4 |
| 19 | `CLAUDE.md:69` | `op://Private/Shell Secrets` | MACHINE (scindé) | doc | 5 |
| 20 | `dot_local/bin/README.md:753` | `op://Private/Telegram` | MACHINE | doc | 5 |
| 21 | `.chezmoi.toml.tmpl:137` | `op://Private/Age Encryption Key - Chezmoi/public key` | BUREAU-PERSO | `chezmoi init` sur macOS avec l'application ; clé **publique** ; jamais sans écran | — |
| 22 | `dot_config/isync/private_mbsyncrc.tmpl:9` | `op://Private/Gmail NeoMutt/password` | BUREAU-PERSO | `mbsync` interactif (D15) | — |
| 23 | `dot_config/msmtp/private_config.tmpl:15` | idem | BUREAU-PERSO | `msmtp` interactif (D15) | — |
| 24 | `README.md:697` | idem | BUREAU-PERSO | doc mail | — |
| 25 | `dot_config/nvim/README.md:70-73` (4 lignes) | `op://Private/{Anthropic,OpenAI,Gemini,Mistral} API/credential` | BUREAU-PERSO | Neovim interactif | — |
| 26 | `docs/ONBOARDING.md:240` | `op://Private/My Secret/password` | BUREAU-PERSO | exemple de modèle (poste) | — |
| 27 | `dot_aictx/agents/dotfiles-engineer.md:316` | `op://Private/API Key/credential` | BUREAU-PERSO | exemple dans un prompt d'agent | — |
| 28 | `dot_local/bin/executable_dotfiles-generated-config:363` | `document get --vault Private "SSH Config"` | BUREAU-PERSO | macOS seulement, `op whoami` requis | — |
| 29 | `docs/GENERATED_CONFIG.md:57` | `Private/SSH Config` | BUREAU-PERSO | doc du n°28 | — |
| 30 | `.chezmoiscripts/03-configure/run_once_configure-gpg.sh.tmpl:12` | `OP_VAULT="Private"` (clés GPG) | BUREAU-PERSO | rendu seulement si `/Applications/1Password.app` | — |
| 31 | `dot_config/nushell/config.nu:1498`, `dot_shell_common/aliases.sh:167` | `--vault "Private" "SSH Config"` | BUREAU-PERSO | alias `ssh-sync` macOS | — |
| — | `docs/ARCHITECTURE.md:223`, `docs/ONBOARDING.md:105` | `op://vault/item/field` | NEUTRE | gabarit générique | — |
| — | `docs/session-learnings.md:109,196` | `op://Private/Fleet`, `op://Private/Telegram` | NEUTRE | historique daté, jamais réécrit | — |
| — | `dot_local/share/fleet/lib/{api_opnsense,inventory}.py`, `scripts/test_fleet_{appliances,orchestrate}.py`, `scripts/test_fleet_inventory.py:610-611`, `scripts/test_fleet_report.py:35`, `scripts/test_telegram_egress_check.py:174` | `op://` (préfixe) ou `op://V/I/…` | NEUTRE | contrôle de préfixe / fixtures | — |

**Décompte (par ligne, hors NEUTRE).** **31 MACHINE** (n°1-20 : 27 lignes `op://`
+ 4 lignes `--vault Private` ; `fleet.yml` porte 8 références sur 5 lignes) ;
**15 BUREAU-PERSO** (n°21-31 : 10 lignes `op://` + 5 lignes `--vault`/`OP_VAULT`/
mention `Private/SSH Config`). **Hors dépôt**, à déplacer aussi vers `Infra`
(sprint 0) : les 4 éléments des bots Vigil, `LiveSync-Noxys`, `LiveSync-Jsoyer`.
**Jamais dans `Infra`** : `LiveSync-Varonis` et toute donnée Varonis (D7) ; les
accès d'administration (⇒ `Infra-Admin`).

## 4. Success Metrics

| Métrique | Actuel | Cible | Mesure |
|---|---|---|---|
| Références `op://Private` machine dans le dépôt | 31 lignes | 0 | invariant « Private = personnel seulement » (`scripts/test_secret_refs.py`) |
| Hôtes sans écran avec `secrets.zsh`/`agent-alert.conf` générés automatiquement | 0 (manuel) | tous les hôtes `connect`/`auto` configurés | `secret-read --status` + horodatage des fichiers sur chaque hôte |
| Secret ou jeton en argv/journal dans les tests | non testé pour 1Password | 0 | `scripts/test_secret_read.py` (faux `op`, faux Connect, `ps` simulé) |
| Repli `auto` → cloud non signalé | n/a | 0 (≥ 1 alerte par 24 h et par hôte tant que le repli dure) | test d'alerte limitée + essai canari |
| Jetons machine capables de lire `Infra-Admin`/`Private` | n/a | 0 | revue sprint 0 (portée de chaque jeton) + refus codé dans `secret-read` |

## 5. User Stories

- **US1** — GIVEN un Pi `op_backend=connect` avec jeton Connect installé, WHEN
  la génération tourne (`run_onchange_generate-secrets` relancé par
  `chezmoi-autoupdate` après un changement du générateur, de `secret-read` ou des
  données `op_*`, ou `dotfiles-generated-config secrets|alert` à la main), THEN
  `secrets.zsh` et `agent-alert.conf` sont régénérés
  depuis `op://Infra/…` via Connect, et le journal `secret-read` indique
  `backend=connect`.
- **US2** — GIVEN le même Pi et Connect arrêté, WHEN la génération tourne, THEN
  `secret-read` sort en 3, les fichiers existants restent identiques octet pour
  octet, une alerte `fleet` « Connect injoignable » part (au plus une par 24 h), et
  aucun repli cloud n'est tenté.
- **US3** — GIVEN un poste macOS `op_backend=auto` sans jeton stocké, WHEN Connect est
  joignable, THEN Connect sert ; WHEN Connect est injoignable, THEN l'application
  1Password de bureau (biométrie) sert, une alerte `fleet` limitée part, et rien n'est
  stocké sur disque comme jeton.
- **US4** — GIVEN le master `REDACTED-HOST` `op_backend=auto` + compte de service (opt-in),
  WHEN Connect tombe pendant un `fleet` planifié, THEN le compte de service (lecture
  seule, `Infra` seulement) sert, une alerte limitée part, le run fleet continue.
- **US5** — GIVEN n'importe quel hôte, WHEN un appelant demande `op://Infra-Admin/…`,
  THEN `secret-read` refuse (code 2) sans contacter aucun backend.
- **US6 (headless de voyage)** — GIVEN un hôte sans écran que Jérôme emporte en
  déplacement, pour lequel il a choisi `op_backend=auto` (au lieu du défaut
  `connect` de son profil) et installé un jeton de compte de service lecture seule
  `Infra`, WHEN l'hôte ne joint pas le Connect de la maison, THEN le compte de service
  sert, **une** alerte `fleet` part au plus toutes les 24 h pendant tout le voyage
  (pas une par lecture ni par run), et au retour Connect sert à nouveau sans
  intervention. Aucun hôte n'est codé « de voyage » dans le dépôt : c'est la seule
  donnée par hôte qui en décide.
- **US7** — GIVEN un nouvel hôte, WHEN `chezmoi init` tourne en interactif, THEN la
  question `op_backend` propose `auto|connect|cloud` avec le défaut du profil
  présélectionné ; la réponse est conservée (`promptChoiceOnce`) et Jérôme peut la
  changer plus tard dans `~/.config/chezmoi/chezmoi.toml` (`[data] op_backend`), ce
  qui gagne toujours sur le défaut du profil.
- **US8** — GIVEN un hôte Windows du fleet, WHEN l'agent pull notifie, THEN il lit
  son jeton dans `TELEGRAM_TOKEN_FILE` comme aujourd'hui ; ni `fleet-agent.ps1` ni
  `fleet-bootstrap.ps1` n'appellent `op`, Connect ou une variable `OP_*`.
- **US9 (machine mixte à distance)** — GIVEN un poste `op_backend=auto` (bureau +
  shell) où Jérôme est connecté en SSH, sans accès à l'écran, WHEN Connect sert,
  THEN aucune demande n'apparaît nulle part ; WHEN Connect est injoignable, THEN
  `secret-read` n'utilise **pas** l'application 1Password (sa demande s'afficherait sur
  un écran invisible) : il appelle `op` avec `OP_BIOMETRIC_UNLOCK_ENABLED=false` et la
  session `op signin` du terminal ; sans session, code 3 `signin-required` et un message
  sur stderr (`eval "$(op signin)"` puis relancer). Un `chezmoi apply` lancé en SSH
  demande le mot de passe maître dans le terminal (shells SSH :
  `OP_BIOMETRIC_UNLOCK_ENABLED=false`). Sans terminal (minuteur, autoupdate), aucune
  demande : Connect ou compte de service, sinon fichiers conservés.

## 6. Acceptance Criteria

- [ ] `secret-read op://Infra/<élément>/<champ>` imprime la valeur sur stdout et sort
      en 0 quand un backend autorisé la sert ; `--item op://Infra/<élément>` imprime
      `{"fields":[{"label":…,"value":…}]}`.
- [ ] Ordre des backends : `connect` = Connect seul ; `cloud` = `op` (bureau ou compte
      de service) seul ; `auto` = Connect → cloud → échec (fichiers conservés par
      l'appelant). Connect non configuré (`op_connect_host` vide) en `auto` ⇒ cloud
      directement, sans alerte de repli.
- [ ] À chaque essai, seules les variables du backend essayé existent dans
      l'environnement du sous-processus `op` ; `OP_CONNECT_HOST`, `OP_CONNECT_TOKEN`,
      `OP_SERVICE_ACCOUNT_TOKEN` hérités sont retirés (test à faux `op` qui écrit son
      environnement).
- [ ] **Fermeture par défaut** : fichier `~/.config/secret-read/config` absent ou
      illisible (ligne mal formée, valeur hors liste) ⇒ code 3 `unconfigured`, aucun
      backend essayé (ni Connect ni `op`) ; cloud/bureau seulement si le fichier rendu
      le dit explicitement (`OP_BACKEND=cloud|auto` + `OP_CLOUD_MODE=desktop|service-account`).
- [ ] Délais : ≤ 3 s par requête Connect (`SECRET_READ_CONNECT_TIMEOUT`) ; au plus `1 + 2n` requêtes par appel (1 recherche du coffre par nom, une fois par appel ; puis par élément distinct 1 recherche par titre + 1 détail) ;
      budget Connect par appel = `min(20, 3 + 6n)` s (n = éléments distincts : n=1 ⇒ 9 s, n=2 ⇒ 15 s, n≥3 ⇒ plafond 20 s) ;
      Connect abandonné pour le reste de l'appel au premier échec de transport ;
      ≤ 15 s pour tout `op` dans un appel ; URL Connect
      `https://` obligatoire, hôte nommé `<nom>.ts.net` uniquement ; une IP littérale
      (IPv4 dont 100.64/10, IPv6, entre crochets) est refusée avec un message invitant à
      utiliser le nom `<nom>.ts.net` (décision 2026-12-03) ; toute autre URL ⇒ code 2,
      avant tout appel réseau.
- [ ] Contexte de session en mode `desktop` (D19) : `gui` ⇒ application 1Password ;
      `terminal` (SSH, ou ni `DISPLAY` ni `WAYLAND_DISPLAY` sous Linux, avec `/dev/tty`
      ouvrable) ⇒ `op` avec `OP_BIOMETRIC_UNLOCK_ENABLED=false` et session existante,
      sinon code 3 `signin-required` ; `none` (pas de `/dev/tty`) ⇒ backend bureau
      sauté, code 3 `no-session`, jamais de demande. Shells SSH :
      `OP_BIOMETRIC_UNLOCK_ENABLED=false` exporté par `00-env`.
- [ ] `secret-read --batch` lit N références sur stdin et renvoie un JSON
      **par référence** `{"<réf>": {"ok": true, "value": "…"} | {"ok": false, "reason": "<code>"}}`
      en **un** seul tour de backends ; code 0 si tout est servi, 4 si partiel, 4 si toutes les références sont `not-found`
      (décision 2026-12-03), 3 (ou 2 si tout est refusé) pour tout autre échec, y compris un
      mélange `not-found` + autre erreur ; un run fleet = un appel `secret-read` au plus (test :
      faux `secret-read` qui compte ses appels) ; une référence facultative absente (ex.
      jeton HA) n'empêche pas l'alerte Telegram.
- [ ] Redirections HTTP de Connect refusées : aucun suivi, erreur `bad-response`, aucun
      jeton envoyé à la cible de la redirection (test sprint 1).
- [ ] Aucun secret ni jeton en argv (y compris du sous-processus `op`), dans le
      journal `~/.local/state/secret-read/secret-read.log` (0600) ni sur stderr.
- [ ] Coffres : `Infra` via backends machine ; `Private` uniquement via l'application
      de bureau (cloud mode `desktop`) ; `Infra-Admin` et tout autre coffre refusés
      (code 2) avant tout appel réseau.
- [ ] Repli `auto` → cloud et échec d'un hôte `connect` envoient chacun au plus une
      alerte `agent-alert --category fleet` par 24 h et par hôte
      (`SECRET_READ_ALERT_INTERVAL`), jamais sur `mac-pro`.
- [ ] `op_backend` : défaut par profil (§12.2 : postes personnels `auto`, `mac-pro`
      `cloud`, tout le reste dont `toolbox`/`fedora-atomic` `connect`), surchargeable
      par hôte ; tests : la surcharge gagne sur le défaut, `mac-pro` ⇒ `cloud`, une valeur
      hors `auto|connect|cloud` fait échouer le rendu ; le fichier de config est rendu
      sur **tous** les profils Unix (y compris `package_profile=base`) en 0600.
- [ ] `dotfiles-generated-config secrets|alert` lisent `Infra/Shell Secrets` et
      `Infra/Telegram` via `secret-read` ; un échec conserve les fichiers ; les champs
      personnels (`Private/Shell Secrets`) vont dans `secrets-personal.zsh` sur les
      postes seulement.
- [ ] fleet (`notify.py`, `bootstrap.py`, `fleet.yml`, installateur de l'agent) ne
      référence que `op://Infra/…` et lit via `secret-read`.
- [ ] `git grep -liE 'op://Private|vault[ ="]+Private'` (hors `docs/tasks`,
      `docs/session-learnings.md`) ne liste que les fichiers BUREAU-PERSO de §3.1 (+
      `secret-read`, sa doc et ses tests) ; `op://Infra-Admin` n'apparaît nulle part ;
      aucune référence `op://Infra/…` ne nomme Varonis.
- [ ] Contrat Windows : `scripts/test_fleet_windows_contract.py` vérifie l'absence de
      `op `, `OP_`, `secret-read` et d'URL Connect dans les deux scripts PowerShell.
- [ ] Toute la CI `validate.yml` verte ; scripts compatibles bash 3.2 / Python 3.9.

## 7. Non-Goals

- **Déployer ou héberger le serveur Connect dans le dépôt** (compose, CT, VPS) : c'est
  de l'infra qui va bouger (Proxmox → Contabo) ; le dépôt ne connaît que l'URL par
  hôte. Sprint 0, manuel.
- **Lire les secrets sur Windows via Connect.** Les agents Windows ne lisent que leur
  fichier jeton ; un `secret-read.ps1` n'est pas livré (contrat + doc seulement, §12.8).
  Un besoin futur rouvre la question (D16).
- **Migrer les références BUREAU-PERSO** (mail, clés d'API Neovim, GPG, SSH Config,
  clé age) : elles n'ont pas d'usage machine ; les mettre dans `Infra` élargirait la
  surface lisible par les machines.
- **Réécrire le plan LiveSync.** Seule une note de report est ajoutée (§20.3).
- **Faire passer les modèles chezmoi par Connect** (`onepassword.mode = "connect"`) :
  aucun modèle ne lit de secret machine ; on garde les lectures dans des scripts
  `run_*` qui appellent `secret-read` (D6).
- **Rotation automatique des jetons.** Révocation et rotation restent manuelles,
  hôte par hôte (runbook `docs/SECRETS.md`).
- **Supprimer les copies `Private`** des éléments machine : action manuelle après
  bascule complète (§20.2 étape 7), jamais par le code.
- **Toute donnée Varonis** : hors de ce chantier, jamais dans `Infra`/Connect.

## 8. Technical Constraints

- **Langages.** `secret-read` en **Python 3.9 stdlib** (`urllib.request`, `ssl`,
  `json`, `subprocess`) avec `from __future__ import annotations`, sans `match`, sans
  PEP 604/585 hors annotations ; scripts `run_*` en bash compatible 3.2 (pas de
  `declare -A`, `mapfile`, `${x,,}`, `&>>`, `|&`, `stat -c` seul).
- **Installation.** `dot_local/bin/executable_secret-read` → `~/.local/bin/secret-read`
  (Unix) ; les scripts chezmoi l'appellent par `{{ .chezmoi.sourceDir }}/dot_local/bin/executable_secret-read`
  (même motif que le générateur) pour ne pas dépendre de l'ordre d'application.
- **Fleet.** Python 3.9 stdlib ; le binaire lu par `notify.default_op_runner` devient
  `secret-read` (surcharge `FLEET_SECRET_READ`, tests : `FLEET_OP` conservé comme
  alias) ; chemin absolu `~/.local/bin/secret-read` en priorité (les unités systemd
  n'ont pas `~/.local/bin` dans `PATH`).
- **Tests.** `python3 scripts/test_*.py` (unittest, sans dépendance) ; fleet via
  `uvx pytest`. Faux Connect = `http.server` local en **HTTPS** avec certificat
  auto-signé généré par `openssl` au lancement (test sauté proprement si `openssl`
  absent ; CI Ubuntu l'a), passé par `SECRET_READ_CA_FILE` — aucune porte dérobée
  « http autorisé en test » dans le code de production.
- **Performance / délais (chiffrés).**
  - Connect : **au plus `1 + 2n` requêtes par appel** (n = éléments distincts) :
    1 recherche du coffre par nom, une fois par appel (identifiant en cache pour
    l'appel), puis pour chaque élément distinct 1 recherche par titre + 1 détail (les
    champs d'un même élément partagent ces 2 requêtes) ; si l'API permet moins, `1 + 2n`
    reste le maximum. 3 s par requête ; échéance unique par appel **`min(20, 3 + 6n)` s**
    (n=1 ⇒ 9 s, n=2 ⇒ 15 s, n≥3 ⇒ plafond 20 s) ;
    au premier échec de transport (connexion, délai, TLS), Connect est abandonné pour
    le reste de l'appel (pas de nouvel essai par référence). Hôte injoignable ⇒ ~3 s.
  - Cloud (`op`) : budget total **15 s par appel** (toutes invocations `op` cumulées).
  - Pire cas d'un appel `auto` : fleet (n=2 : `Telegram`, `Fleet`, 5 requêtes)
    15 + 15 = **30 s** ; n≥3 : 20 + 15 = **35 s** = pire cas absolu.
  - Minuteurs des appelants : `notify.default_op_runner`/lecture groupée fleet = **40 s**
    (≥ 35 s + 5 s de marge ; aujourd'hui 20 s, relevé au sprint 4) ;
    `dotfiles-generated-config` garde 60 s.
  - Cache des identifiants coffre/élément et des éléments lus : **dans l'appel
    seulement** (mémoire du processus, jamais sur disque, jamais entre deux appels) ;
    d'où `--batch` pour regrouper les lectures d'un run.

## 9. Architecture Decisions

| ID | Décision | Coût de retour | Alternatives | Justification |
|---|---|---|---|---|
| D1 | Coffre `Infra` = tous les secrets machine ; références `op://Infra/<élément>/<champ>` | Élevé | Rester dans `Private` (Connect/compte de service ne peuvent pas le lire) ; un coffre par usage (trop de jetons) | Décision de Jérôme ; seul moyen d'avoir un accès machine révocable |
| D2 | Coffre `Infra-Admin` jamais accordé à une machine ; aucune référence dans le dépôt ; `secret-read` le refuse en dur | Bas | Contrôle par la seule portée des jetons | Défense en profondeur : une erreur de portée de jeton ne suffit pas à l'exposer |
| D3 | `op_backend` ∈ `connect`\|`cloud`\|`auto` par hôte ; défaut par profil (§12.2) ; `promptChoiceOnce` à l'init, modifiable dans `chezmoi.toml` ; les modèles calculent la valeur effective `donnée hôte` sinon `défaut profil` (les hôtes existants ne relancent pas `chezmoi init`) | Moyen | Défaut codé par nom d'hôte ; variable d'environnement | Décision de Jérôme ; piloté par les données (infra mobile) |
| D4 | **Headless de voyage** = `op_backend=auto` + compte de service lecture seule `Infra` (opt-in `op_service_account=true`) sur l'hôte choisi par Jérôme ; jamais codé par nom d'hôte | Bas | Défaut `auto` pour tous les sans-écran (repli cloud silencieux partout) ; VPN permanent | Révision 2026-12-03 ; garde `connect` strict par défaut tout en permettant le voyage |
| D5 | Backend Connect parlé **en Python stdlib** (`urllib`, API REST Connect `/v1/vaults`, `/v1/vaults/{id}/items`, `/v1/vaults/{id}/items/{id}`), jeton en en-tête `Authorization` dans le processus ; backend cloud = `op` CLI (bureau sans variable, ou `OP_SERVICE_ACCOUNT_TOKEN` dans l'environnement du seul sous-processus) | Moyen | `op` CLI aussi pour Connect (`OP_CONNECT_HOST/TOKEN`) | Les Pi/CT n'ont pas `op` ; délai de 3 s exact par requête ; Connect ne met aucune variable dans l'environnement d'un enfant ⇒ isolation plus forte que l'exigence |
| D6 | Pas de `onepasswordRead` de secret machine dans un modèle ; `[onepassword] mode = "account"` écrit seulement sur les postes macOS où `.chezmoi.toml.tmpl` lit la clé age | Bas | `mode = "connect"` sur les sans-écran | `mode=connect` exigerait `OP_CONNECT_*` dans l'environnement de `chezmoi` entier (contraire à l'isolation) ; aucun modèle n'en a besoin |
| D7 | Varonis jamais dans `Infra`/Connect ; `LiveSync-Varonis` reste `Private`, provisionné depuis un poste par stdin : sur le poste (application 1Password déverrouillée) `op item get LiveSync-Varonis --vault Private --fields label=uri,label=user,label=password,label=dbname,label=passphrase --reveal --format json \| ssh <hôte> livesync-settings render --instance varonis --from-stdin` — la sortie ne passe que par le tube, jamais par argv, fichier temporaire ou variable exportée | Bas | Coffre `Infra-Varonis` | Décision de Jérôme (données employeur) |
| D8 | Fichiers générés : un échec de lecture ne publie rien (fichier existant conservé) — comportement actuel de `dotfiles-generated-config`, étendu à tous les appelants de `secret-read` | Bas | Écrire un fichier vide « pour signaler » | Uncertainty policy |
| D9 | `Shell Secrets` scindé en deux éléments : `Infra/Shell Secrets` (champs machine) ⇒ `~/.zsh/secrets.zsh` ; `Private/Shell Secrets` (champs personnels) ⇒ `~/.zsh/secrets-personal.zsh`, postes seulement. Le code ne code pas la liste par élément : Jérôme range chaque étiquette dans **un seul** élément ; doublon détecté ⇒ refus, fichiers conservés | Moyen | Tout dans `Infra` (élargit la surface machine) ; liste figée dans le code | Décision « les champs de Shell Secrets dont les hôtes ont besoin » ; le classement reste une donnée 1Password |
| D10 | Alertes de `secret-read` : `agent-alert --category fleet`, limitées par horodatage d'état par type (`fallback`, `connect-down`), défaut 24 h, jamais sur `mac-pro` | Bas | Une alerte par lecture (spam en voyage) ; aucun signal (repli silencieux = Failure) | D4 (voyage), D5 (backends) ; décision de Jérôme n°5 |
| D11 | Windows : contrat seulement (pas de `secret-read.ps1`, port reporté en suivi) ; le fichier `TELEGRAM_TOKEN_FILE` est provisionné à la main par stdin (étapes complètes en §12.8, jeton jamais en argv) | Bas | Port PowerShell de `secret-read` | Aucun lecteur 1Password sur Windows aujourd'hui ; un port ajouterait du code root/SYSTEM sans besoin |
| D12 | Bascule sans coupure : sprint 0 **copie** les éléments vers `Infra` (les originaux `Private` restent) ; suppression des copies `Private` seulement après bascule complète | Bas | Déplacement immédiat (casse les hôtes pas encore mis à jour) | `chezmoi-autoupdate` déploie hôte par hôte |
| D13 | **Tranché par Jérôme (ex-Q5)** : `mac-pro` (MacBook Air de travail géré par l'employeur) n'a **ni** jeton Connect **ni** compte de service ; défaut `op_backend=cloud`, `OP_CLOUD_MODE=desktop` (application + biométrie), `ALERTS=0` | Bas | `auto` avec Connect | Appareil géré par l'employeur : aucun accès machine à `Infra` stocké |
| D14 | **Tranché par Jérôme (ex-Q7)** : `toolbox` et `fedora-atomic` ont le défaut `connect` (fermeture par défaut) ; l'accès à l'application de bureau n'est pas supposé ; surcharge par hôte possible | Bas | `auto` codé | Fail closed |
| D15 | **Tranché par Jérôme (ex-Q3)** : aucun hôte sans écran ne synchronise le mail ; `Gmail NeoMutt` reste `Private`, postes seulement | Bas | Élément mail dans `Infra` | Pas d'usage machine |
| D16 | **Tranché par Jérôme (ex-Q6)** : Windows reste en contrat seul dans ce plan ; un `secret-read.ps1` éventuel est un suivi (`progress.json` `follow_ups`) | Bas | Port maintenant | Pas de besoin actuel |
| D17 | Fermeture par défaut : config absente/illisible ⇒ code 3 `unconfigured` ; aucun backend implicite | Bas | Défaut « cloud bureau » quand la config manque | Revue de spec : un défaut implicite pourrait lire hors de la politique de l'hôte |
| D18 | Lecture groupée `--batch` (références sur stdin, JSON **par référence** sur stdout, code 0/4/3) ; fleet pré-lit toutes ses références en un appel par run ; Connect ≤ `1 + 2n` requêtes, budget `min(20, 3 + 6n)` s ; pire cas 35 s, run fleet 30 s ; minuteur appelant 40 s | Moyen | Un appel par référence (≤ 10 × 24 s au pire) | Budget de délai borné par run ; un seul tour de repli, une seule alerte |
| D19 | **Tranché par Jérôme (2026-12-03)** : sur une machine mixte, le mode `desktop` dépend de la session. GUI locale ⇒ application (biométrie) ; SSH ou sans affichage avec terminal ⇒ `op` sans l'application (`OP_BIOMETRIC_UNLOCK_ENABLED=false`, session `op signin`, mot de passe maître) ; sans terminal ⇒ jamais de demande. Prérequis unique par poste : `op account add` (documenté dans `docs/SECRETS.md`) | Bas | Toujours l'application | En SSH la demande de l'application s'affiche sur un écran que Jérôme ne voit pas (ou bloque jusqu'au délai) |
| D20 | **2026-12-04 (orchestrateur, sprint 5)** : liste blanche `Private` de `test_secret_refs.py` = §3.1 + `docs/ONEPASSWORD_ITEMS.md` (liste de contrôle des coffres ; contrôle des doublons `Shell Secrets` contre `Private`) + `scripts/test_livesync_settings.py` (montages LiveSync `Private`, migration vers `Infra` = plan LiveSync en suivi) ; liste du mot `Infra-Admin` = sprint 5 + `docs/ONEPASSWORD_ITEMS.md` | Bas | Réécrire ces fichiers dans ce sprint (hors périmètre) | Fichiers ajoutés après la rédaction du §3.1 (#108, #113) ; références personnelles ou documentaires, aucune lecture machine |
| D21 | **2026-12-05 (Jérôme, vérification combinée lot 4)** : liste blanche `Private` + `dot_local/bin/README.md` et `dot_local/bin/executable_agent-host-setup` (aide affichée `op item get LiveSync-<Coffre> --vault Private … \| ssh <ct> livesync-settings render --from-stdin`, lancée par un humain depuis son poste) | Bas | Passer les items LiveSync dans `Infra` (création manuelle des items) ; retirer `--vault` | Conflit sémantique entre `feat/op-connect-b4` (garde) et `feat/livesync-b4` (lignes d'aide) ; commandes affichées pour un humain, aucune lecture machine ; migration LiveSync vers `Infra` reste en suivi |
| D22 | Hôte Connect toujours en nom `….ts.net` (jamais d'IP) ; jeton du compte de service rangé dans `Infra-Admin` (ou `Private` tant qu'`Infra-Admin` n'existe pas), jamais dans `Infra` | Faible | IP tailnet ; jeton dans `Infra` | Décision de Jérôme 2026-12-05 : un jeton qui lit `Infra` ne doit pas être servi par Connect ; TLS et `secret-read` imposent un nom |

## 10. Security Boundaries

- **Modèle d'accès.**
  - Jeton Connect **par hôte** : lecture seule, coffre `Infra` seulement, nommé
    d'après l'hôte, révocable seul (`op connect token delete`). Fichier
    `~/.config/secret-read/connect-token`, 0600, répertoire 0700, hors dépôt, jamais
    en argv (installé par stdin : `secret-read --install-token connect`).
  - Compte de service (opt-in : masters fleet, hôtes de voyage) : lecture seule,
    `Infra` seulement ; `~/.config/secret-read/service-account-token`, mêmes règles.
  - Postes : application 1Password + biométrie, **aucun jeton stocké** (sauf choix
    explicite de Jérôme).
  - `Infra-Admin` : accès humain sur les postes uniquement ; refus codé dans
    `secret-read`.
- **Frontières de confiance.** Le serveur Connect n'est joignable que par le tailnet
  (`tailscale serve` HTTPS, aucun port public) ; ACL Tailscale limitant le port HTTPS (8443 constaté) du
  Connect aux hôtes autorisés — **changement d'ACL = revue de Jérôme**. L'URL Connect
  est une donnée par hôte (`op_connect_host`), jamais codée. La réponse JSON de
  Connect et la sortie de `op` sont des données non fiables : taille plafonnée
  (64 KiB), JSON validé, champ absent ≠ échec réseau.
- **Sensibilité.** Jetons Connect/compte de service (accès à tout `Infra`), jeton du
  bot d'envoi, clés API fleet. Le journal contient : horodatage, backend, référence
  (`op://Infra/Élément[/champ]`), résultat, code de motif — jamais une valeur. Les
  messages d'erreur ne relaient jamais le corps d'une réponse HTTP.
- **Isolation des environnements.** `secret-read` retire `OP_CONNECT_HOST`,
  `OP_CONNECT_TOKEN`, `OP_SERVICE_ACCOUNT_TOKEN` de son propre environnement au
  démarrage ; le sous-processus `op` reçoit seulement ce dont le backend essayé a
  besoin (`OP_SERVICE_ACCOUNT_TOKEN` en mode compte de service, rien en mode bureau).
  Les fichiers de jetons sont lus par `secret-read` seulement, jamais sourcés.
- **Surfaces à revue de Jérôme avant fusion.** `authorized_keys` produit par
  `run_onchange_install-fleet-agent` (sprint 4 : source des clés publiques changée),
  toute règle sudoers (aucune prévue), ACL Tailscale (sprint 0).
- **Jeton exposé.** Révoquer le jeton de l'hôte (Connect) ou le compte de service,
  en recréer un, purger `~/.local/state/secret-read/` et les journaux concernés.

## 11. Data Model

**Accès.**
1. `chezmoi-autoupdate` (toutes les heures env.) : 2 lectures d'élément
   (`Infra/Shell Secrets`, `Infra/Telegram`), + 1 (`Private/Shell Secrets`) sur poste.
2. fleet (master, à la demande et planifié) : ≤ 10 références par run, lues en **un**
   appel `secret-read --batch` (D18).
3. `install-fleet-agent` : 2 lectures (`public-key-REDACTED-HOST`, `public-key-REDACTED-HOST`) à
   chaque changement de l'agent.
4. Latence : Connect ≤ 3 s par requête, au plus `1 + 2n` requêtes par appel, budget
   `min(20, 3 + 6n)` s (n=1 ⇒ 9 s, n=2 ⇒ 15 s, n≥3 ⇒ 20 s) ; `op` ≤ 15 s par appel ; pire
   cas d'un run fleet (n=2) 15 + 15 = 30 s, pire cas absolu 20 + 15 = 35 s ; minuteur
   appelant 40 s ; Connect sain : cible < 1 s par appel (`1 + 2n` requêtes sur le tailnet).

**Éléments du coffre `Infra` (sprint 0).**

| Élément | Champs | Consommateurs |
|---|---|---|
| `Telegram` | `bot-token`, `chat-id`, `thread-fleet`, `thread-agents`, `thread-chezmoi`, `thread-media` | `agent-alert.conf`, fleet, (provisionnement manuel `TELEGRAM_TOKEN_FILE`) |
| `Fleet` | `public-key-REDACTED-HOST`, `public-key-REDACTED-HOST`, `opnsense-api-key`, `opnsense-api-secret`, `REDACTED-HOST-token`, `REDACTED-HOST-token`, `REDACTED-HOST-token` | fleet, installateur de l'agent |
| `Shell Secrets` | champs machine (proposition §12.6) | `secrets.zsh` / `secrets.bash` |
| `LiveSync-Noxys`, `LiveSync-Jsoyer` | `uri`, `user`, `password`, `dbname`, `passphrase` | plan LiveSync (§20.3) |
| `Vigil-<routeur>` ×4 (noms actuels conservés) | jeton du bot | hors dépôt |

**Données chezmoi par hôte** (`[data]` de `chezmoi.toml`) : `op_backend`,
`op_connect_host`, `op_service_account` (§12.2).

## 12. Shared Contracts

### 12.1 CLI `secret-read`

```
secret-read [--backend connect|cloud|auto] op://<coffre>/<élément>[/<section>]/<champ>
    → valeur + "\n" sur stdout
secret-read [--backend …] --item op://<coffre>/<élément>
    → JSON {"fields":[{"label":"…","value":"…"}, …]} (étiquettes en double conservées : l'appelant décide)
secret-read [--backend …] --batch
    → stdin : une référence op://…/<champ> par ligne (≤ 64) ; stdout : JSON {"<réf>":"<valeur>", …}
      → résultat PAR référence : {"<réf>": {"ok": true, "value": "…"}} ou {"<réf>": {"ok": false, "reason": "<code>"}}
        (valeur seulement pour les réf. servies ; `reason` ∈ codes du journal §12.5, jamais de texte d'erreur brut)
      code 0 si toutes servies, 4 si partiel, 3 si aucune (2 si toutes refusées par les règles de coffre)
secret-read --status
    → lignes clé=valeur sans secret : backend, op_connect_host (schéma+hôte), connect=ok|unreachable|unconfigured,
      cloud=desktop|service-account|none, token_files=present|missing, last_backend=<b> <horodatage>
secret-read --install-token connect|service-account
    → lit le jeton sur stdin (si TTY : lecture masquée), valide la forme, écrit 0600 atomiquement
```

Codes de sortie : `0` servi ; `2` usage, référence malformée ou refusée (`Infra-Admin`,
coffre hors liste, `Private` sans application de bureau, URL Connect non conforme) ;
`3` aucun backend n'a pu servir (injoignable, authentification, délai, **config absente ou
illisible = `unconfigured`**) ;
`4` élément ou champ introuvable sur un backend joint (pas de repli : un autre
backend lit le même coffre). stderr : une ligne `secret-read: <réf>: <motif>` sans
valeur. `--backend` force un backend (diagnostic, canari) mais ne contourne jamais
les règles de coffre.

### 12.2 Données chezmoi par hôte

| Clé | Valeurs | Défaut | Posée par |
|---|---|---|---|
| `op_backend` | `auto`\|`connect`\|`cloud` | `.chezmoitemplates/op-backend-default` : `auto` pour `mac-personal`, `fedora-desktop`, `ubuntu-desktop`, `arch-desktop`, `omarchy`, `windows` ; **`cloud` pour `mac-pro`** (D13) ; `connect` pour `toolbox`, `fedora-atomic` (D14), `rpi`, `debian`, `ubuntu-server`, `fedora-server`, `arch-server`, `arch-container`, `alpine`, `freebsd` et tout profil inconnu | `promptChoiceOnce . "op_backend" … (list "auto" "connect" "cloud") <défaut>` |
| `op_connect_host` | `https://<nom>.<tailnet>.ts.net` ou vide (pas d'IP : `secret-read` les refuse et le certificat TLS porte le nom ; D22) | vide | `promptStringOnce`, demandé seulement si `op_backend` ≠ `cloud` |
| `op_service_account` | booléen | `false` | `promptBoolOnce`, demandé seulement si `op_backend` ≠ `connect` sur un profil sans écran (et proposé aux masters) |

Valeur effective (modèle `.chezmoitemplates/op-backend`) : `index . "op_backend"` si
présent, sinon défaut du profil ; valeur hors liste ⇒ `fail`. **La donnée par hôte
gagne toujours.** Changer plus tard : éditer `~/.config/chezmoi/chezmoi.toml`
(`[data] op_backend = "auto"`), puis `chezmoi apply`.

### 12.3 Fichier de configuration par hôte (non secret)

`~/.config/secret-read/config` (0600, généré par chezmoi depuis
`dot_config/secret-read/private_config.tmpl`, jamais sourcé, lu ligne à ligne
`CLE=valeur`) :

```
OP_BACKEND=auto|connect|cloud
OP_CONNECT_HOST=https://…        # vide = pas de Connect
OP_CLOUD_MODE=desktop|service-account|none
ALERTS=1|0                        # 0 sur mac-pro
```

`OP_CLOUD_MODE` = `service-account` si `op_service_account=true` (jamais sur `mac-pro`) ;
sinon `desktop` pour `mac-personal`, `mac-pro`, `fedora-desktop`, `ubuntu-desktop`,
`arch-desktop`, `omarchy` ; sinon `none` (dont `toolbox`, `fedora-atomic`, D14).
Sur `mac-pro`, `op_connect_host` n'est ni demandé ni rendu et `op_service_account`
est forcé à `false` (D13).

**Fermeture par défaut (D17).** Le fichier est rendu sur **tous** les profils Unix,
quel que soit `package_profile` (pas d'exclusion `base`), en 0600 (`private_`). S'il
est absent ou illisible (ligne sans `=`, clé obligatoire manquante, valeur hors
liste), `secret-read` sort en 3 `unconfigured` sans essayer aucun backend ; il
n'existe **aucun** défaut implicite vers le cloud ou l'application de bureau. Jetons :
`~/.config/secret-read/connect-token`, `~/.config/secret-read/service-account-token`
(chemins fixes, 0600). Surcharge pour tests seulement : `SECRET_READ_CONFIG`,
`SECRET_READ_STATE_DIR`, `SECRET_READ_CA_FILE`, `SECRET_READ_OP` (binaire `op`),
`SECRET_READ_AGENT_ALERT`, `SECRET_READ_CONNECT_TIMEOUT`, `SECRET_READ_ALERT_INTERVAL`.

### 12.4 Règles de coffre

| Coffre | `connect` | `cloud` service-account | `cloud` desktop |
|---|---|---|---|
| `Infra` | oui | oui | oui |
| `Private` | non (sauté, pas d'alerte) | non | oui |
| `Infra-Admin` | refus code 2 | refus | refus |
| autre | refus code 2 | refus | refus |

### 12.5 Journal et alertes

- Journal : `~/.local/state/secret-read/secret-read.log`, 0600, une ligne
  `ISO8601 backend=<b> ref=<op://…> result=ok|fail reason=<code>` ; rotation à 256 KiB
  (`.1`).
- Alertes : `agent-alert --category fleet --title "secret-read" "<hôte>: <motif>"`,
  types `fallback` (auto → cloud) et `connect-down` (hôte `connect` sans Connect ou non
  configuré) ; horodatage `~/.local/state/secret-read/alert-<type>.stamp` ; au plus une
  par `SECRET_READ_ALERT_INTERVAL` (défaut 86400 s) ; `ALERTS=0` ou `agent-alert`
  absent ⇒ rien ; une alerte qui échoue ne change pas le code de sortie.

### 12.6 Scission de `Shell Secrets` (proposition, à valider au sprint 0)

| Étiquette | Élément proposé | Raison |
|---|---|---|
| `GITHUB_TOKEN` | `Infra` (jeton fin dédié machine recommandé) | agents/brew sur hôtes sans écran |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | `Infra` | repli env de `media_automation` |
| `DISCORD_WEBHOOK_URL`, `SLACK_BOT_TOKEN`, `SLACK_TEAM_ID` | `Infra` | notifications d'agents |
| `BRAVE_API_KEY`, `OBSIDIAN_API_KEY` | `Infra` | MCP des agents sans écran |
| `LINEAR_API_KEY`, `NOTION_API_KEY` | `Private` | usage interactif (à confirmer, porte G2) |

Le générateur lit `SECRET_FIELDS` dans chaque élément ; `Infra` ⇒ `secrets.zsh`
(tous les hôtes) ; `Private` ⇒ `secrets-personal.zsh`/`.bash` (postes, `OP_CLOUD_MODE=desktop`).
Étiquette présente dans les deux ⇒ `ConfigError`, rien publié.

### 12.7 fleet

`notify.default_op_runner(args)` garde sa signature (`args = ["op","read",ref]`) ; il
exécute `[FLEET_SECRET_READ, ref]` si cette variable est posée ; sinon
`[FLEET_OP, "read", ref]` si `FLEET_OP` est posée (faux `op` des tests existants,
sémantique inchangée) ; sinon `[~/.local/bin/secret-read, ref]` s'il existe, sinon
`["secret-read", ref]` du `PATH`. Plafond 4096 o conservé ; minuteur porté à **40 s**
(Connect au plus `1 + 2n` requêtes en `min(20, 3 + 6n)` s ; run fleet n=2 : 15 + 15 = 30 s ; pire cas absolu 20 + 15 = 35 s, §8).

**Lecture groupée par run (D18).** Au début d'un run qui a besoin de secrets,
`notify.prefetch_secrets(refs, env)` collecte toutes les références nécessaires
(`telegram.*_ref`, `api.*.*_ref`, `public-key-<master>`) et appelle **une** fois
`secret-read --batch` (références sur stdin, JSON sur stdout, plafond 64 KiB,
minuteur 40 s) ; les valeurs **servies** restent en mémoire du processus pour ce run
seulement ; une référence en échec (`ok: false`) est marquée comme telle dans le cache
et son consommateur se comporte comme aujourd'hui sur un échec de lecture (canal ou
client API désactivé avec un motif sans valeur) sans toucher aux autres : un jeton HA
absent n'empêche pas l'alerte Telegram. Code 0 ou 4 = lot exploitable ; autre code ou
JSON invalide = cache vide. `default_op_runner` sert d'abord ce cache et n'appelle
`secret-read` à l'unité que pour une référence absente du lot. Un run = au plus un
tour de backends, donc au plus une alerte de repli.

**Résultats partiels côté configuration générée.** `dotfiles-generated-config` lit
par élément (`--item`) ; chaque fichier est publié à partir des seuls éléments lus
avec succès, et un élément en échec conserve le fichier existant (D8) : l'échec de
`Private/Shell Secrets` ne bloque pas `secrets.zsh` (Infra), ni l'inverse.

### 12.8 Contrat Windows

`fleet-agent.ps1` et `fleet-bootstrap.ps1` ne contiennent ni `op `/`op.exe`, ni
`OP_`, ni `secret-read`, ni URL Connect ; le jeton Telegram vient uniquement du
fichier `TELEGRAM_TOKEN_FILE` de `pull.conf`, provisionné à la main depuis
`op://Infra/Telegram/bot-token`. Étapes :
1. Sur un poste (application 1Password déverrouillée) :
   `op read op://Infra/Telegram/bot-token | ssh <utilisateur>@<hôte-windows> "powershell -NoProfile -Command \"\$t=[Console]::In.ReadToEnd().Trim(); \$p='<TELEGRAM_TOKEN_FILE>'; Set-Content -LiteralPath \$p -Value \$t -NoNewline; icacls \$p /inheritance:r /grant:r 'SYSTEM:F' 'Administrators:F'\""`
   (`<TELEGRAM_TOKEN_FILE>` = valeur de `pull.conf` ; le jeton passe par le tube, jamais
   par argv, historique PowerShell ni `pull.conf`).
2. Vérifier : `fleet notify-test` depuis un master atteint le sujet `fleet`.
3. Rotation : changer `op://Infra/Telegram/bot-token`, puis refaire l'étape 1.

## 13. Architecture Invariant Registry

| Concept | Propriétaire | Format / valeurs | Vérification |
|---|---|---|---|
| Vocabulaire `op_backend` | `.chezmoitemplates/op-backend-default` | `auto` `connect` `cloud` | grep des 3 valeurs dans le modèle, `secret-read`, `.chezmoi.toml.tmpl` |
| Surcharge par hôte | `.chezmoitemplates/op-backend` | donnée hôte > défaut profil | `python3 scripts/test_op_backend.py` |
| Coffres autorisés | `secret-read` | `Infra`, `Private` ; `Infra-Admin` refusé | `scripts/test_secret_read.py` |
| Aucune réf. `Infra-Admin` | dépôt | — | `git grep` |
| `Private` = personnel | dépôt | liste blanche §3.1 | `scripts/test_secret_refs.py` |
| Jeton/secret jamais en argv/journal | `secret-read` | — | `scripts/test_secret_read.py` |
| Isolation env par backend | `secret-read` | — | `scripts/test_secret_read.py` |
| Connect = HTTPS tailnet | `secret-read` | `https://*.ts.net` (pas d'IP littérale) | test + grep |
| Fichiers jamais vides | `dotfiles-generated-config` | — | `scripts/test_generated_config.py` |
| Fleet via `secret-read`, réf. `Infra` | `notify.py`, `fleet.yml` | — | grep + `uvx pytest` |
| Varonis hors `Infra` | dépôt | — | `git grep` |
| Contrat Windows | `fleet-agent.ps1`, `fleet-bootstrap.ps1` | — | `test_fleet_windows_contract.py` |

Direction des dépendances : consommateurs (générateur, fleet, installateur) → `secret-read`
→ données chezmoi (`op-backend`). `secret-read` possède le contrat CLI §12.1 ;
`.chezmoitemplates/op-backend*` possède le vocabulaire `op_backend`.

## 14. Open Questions

Toutes les questions de conception sont tranchées (Q3 ⇒ D15, Q5 ⇒ D13, Q6 ⇒ D16,
Q7 ⇒ D14). Il ne reste que des **portes du sprint 0**, tenues par Jérôme, dont la
preuve est consignée dans `progress.json` (`sprint_0.gates[].evidence`) :

| Porte | Ex-question | Objet | Bloque |
|---|---|---|---|
| G1 | Q1 | Hôte du serveur Connect et nom tailnet (jamais écrit dans le dépôt) | déploiement canari (§20.2) |
| G2 | Q2 | Liste définitive des étiquettes `Infra/Shell Secrets` vs `Private/Shell Secrets` (§12.6) | **démarrage du sprint 3** |
| G3 | Q4 | Le TOML chiffré `media_automation` appelle-t-il `onepasswordRead` ? (`chezmoi decrypt … \| grep -c onepassword`, sans afficher de valeur) ; si oui, ajout au sprint 3 avant son démarrage | sprint 3 |
| G4 | Q8 | Syntaxe exacte de `op connect token create` / `op service-account create` (lecture seule, `Infra` seul) | création des jetons (§20.1) |
| G5 | — | Portée de chaque jeton Connect et du compte de service = `Infra` lecture seule (capture de la liste des jetons / du détail du compte de service, sans valeur) | fusion sur `main` |
| G6 | — | `Infra-Admin` accordé à aucun jeton, serveur Connect ni compte de service | fusion sur `main` |
| G7 | — | ACL Tailscale du port HTTPS du Connect (8443 constaté) relue et appliquée | canari |
| G8 | — | Revue de Jérôme : changement `authorized_keys` (sprint 4) ; aucune règle sudoers prévue (toute apparition = revue avant fusion) | fusion du sprint 4 |

## 15. Uncertainty Policy

- Backend injoignable ou réponse invalide ⇒ code 3, fichiers conservés, alerte
  limitée ; jamais d'écriture vide ou partielle.
- Conflit entre commodité et isolation (p. ex. `op` sur Connect par variables) ⇒
  l'isolation gagne.
- Exécution : **Stop** et question à Jérôme pour tout changement de portée de jeton,
  d'ACL, de `authorized_keys`, de sudoers ; **Flag** (note d'agent) pour le reste.
- Conflit entre ce PRD et le plan LiveSync ⇒ ce PRD gagne pour le coffre ; le plan
  LiveSync gagne pour tout le reste.

## 16. Verification

- **Déterministe.** `python3 scripts/test_secret_read.py`,
  `python3 scripts/test_op_backend.py`, `python3 scripts/test_generated_config.py`,
  `python3 scripts/test_secret_refs.py`, `uvx pytest -q scripts/test_fleet_*.py`,
  `python3 scripts/test_chezmoi_consistency.py`, `bash -n` des scripts, CI
  `validate.yml` (dont `chezmoi init --no-tty` et le contrat Windows).
- **Manuel (canari `REDACTED-HOST`, voir §20.2).** `secret-read --backend connect|cloud`,
  `secret-read --status`, Connect arrêté (hôte `connect` puis hôte `auto`), une seule
  alerte par 24 h, fichiers inchangés (`sha256sum` avant/après), `ps`/journal sans
  secret, `git grep "op://Private"`.

## 17. Sprint Decomposition

| Sprint | Titre | Dépend de | Batch | Modèle | En parallèle avec |
|---|---|---|---|---|---|
| 1 | Lecteur unique `secret-read` | — | 1 | sonnet | — |
| 2 | Données chezmoi `op_backend` et configuration par hôte | 1 | 2 | sonnet | — |
| 3 | Configuration générée depuis `Infra` | 1, 2 | 3 | sonnet | 4 |
| 4 | Fleet sur `Infra` et contrat Windows | 1, 2 | 3 | sonnet | 3 |
| 5 | Garde-fous dépôt, documentation, bascule | 3, 4 | 4 | sonnet | — |

### Sprint 1 → `sprints/01-secret-read-coeur.md`
`secret-read` (Python 3.9 stdlib) : backends Connect (REST, 3 s, HTTPS tailnet) et
cloud (`op`, bureau ou compte de service), ordre par `OP_BACKEND`, isolation de
l'environnement, règles de coffre, journal, alertes limitées, `--install-token`,
`--status`, tests à faux `op`/faux Connect ; ajout CI.

### Sprint 2 → `sprints/02-donnees-chezmoi-op-backend.md`
Modèles `op-backend-default`/`op-backend`, questions `promptChoiceOnce`/`promptStringOnce`/
`promptBoolOnce`, fichier `~/.config/secret-read/config`, `[onepassword] mode` (postes
macOS), exclusions Windows, test « la surcharge gagne » ; CI `chezmoi init` toujours verte.

### Sprint 3 → `sprints/03-config-generee-infra.md`
`dotfiles-generated-config` via `secret-read` (`Infra/Shell Secrets`,
`Infra/Telegram`, `Private/Shell Secrets` ⇒ `secrets-personal`), garde « jamais vide »,
`run_onchange_generate-secrets` rendu quand `secret-read` est configuré (plus seulement
`lookPath "op"`), doc `docs/GENERATED_CONFIG.md`.

### Sprint 4 → `sprints/04-fleet-infra-windows.md`
`notify.default_op_runner` → `secret-read`, `bootstrap.py`/installateur de l'agent/
`fleet.yml` sur `op://Infra/…`, tests fleet, contrat Windows renforcé, `docs/FLEET.md`,
`docs/CHEZMOISCRIPTS.md`. **Revue de Jérôme avant fusion** (`authorized_keys`).

### Sprint 5 → `sprints/05-garde-fous-docs-bascule.md`
`scripts/test_secret_refs.py` (liste blanche `Private`, pas d'`Infra-Admin`, pas de
Varonis dans `Infra`), `docs/SECRETS.md` (runbook Connect, jetons, voyage, révocation),
`CLAUDE.md`, `dot_local/bin/README.md`, CI ; préparation du canari.

## 18. Execution Log

Suivi dans `progress.json`.

## 19. Learnings

(À remplir après les sprints.)

## 20. Sprint 0 manuel, déploiement et suivis

### 20.1 Sprint 0 — manuel (Jérôme), avant toute fusion de code

- [ ] Créer le coffre **`Infra`** (partagé) et le coffre **`Infra-Admin`** ; ranger dans
      `Infra-Admin` les accès Proxmox, routeurs (admin OPNsense), DNS, Cloudflare,
      registraire. Vérifier qu'aucun jeton/compte de service n'y a accès.
- [ ] **Copier** (pas déplacer, D12) vers `Infra` : `Telegram` (6 champs), `Fleet`
      (7 champs), les 4 éléments des bots Vigil, `LiveSync-Noxys` et `LiveSync-Jsoyer`
      s'ils existent ; créer `Infra/Shell Secrets` avec les champs machine (§12.6,
      porte G2) et retirer ces champs de `Private/Shell Secrets` **seulement après** la
      bascule (étape 20.2.7). Rien de Varonis, pas `LiveSync-Varonis`.
- [ ] Déployer 1Password Connect (`connect-api` + `connect-sync`, fichier
      `1password-credentials.json` hors dépôt) sur l'hôte choisi (porte G1), exposé
      **seulement** par `tailscale serve` en HTTPS (`https://<nom>.<tailnet>.ts.net[:port]`, 8443 constaté le 2026-12-03),
      aucun port public ; serveur Connect autorisé sur le seul coffre `Infra`.
- [ ] ACL Tailscale : port HTTPS (8443) du Connect ouvert aux seuls hôtes qui en ont besoin
      (relecture par Jérôme, changement d'ACL).
- [ ] Un jeton Connect **par hôte** `connect`/`auto` (lecture seule, `Infra`), nommé
      d'après l'hôte (porte G4 pour la syntaxe) ; l'installer **par stdin**, jamais en argv :
      avant le sprint 1, `… | ssh <hôte> 'umask 077; mkdir -p ~/.config/secret-read && cat > ~/.config/secret-read/connect-token'` ;
      après, `… | ssh <hôte> secret-read --install-token connect`.
- [ ] Compte de service lecture seule `Infra` pour les hôtes qui l'ont choisi
      (masters `REDACTED-HOST`/`REDACTED-HOST`, hôtes de voyage) ; installé par stdin comme
      ci-dessus (`service-account-token`).
- [ ] Sur chaque hôte existant : ajouter à `~/.config/chezmoi/chezmoi.toml` `[data]`
      `op_connect_host = "https://…"` (et, si différent du défaut du profil,
      `op_backend`, `op_service_account`) — clés inertes tant que le sprint 2 n'est pas
      fusionné.
- [ ] Mettre à jour l'entrée Telegram de la checklist manuelle vers `op://Infra/Telegram`.
- [ ] Lever les portes G1-G8 (§14) et consigner la preuve de chacune dans
      `progress.json` (`sprint_0.gates[].evidence`, `status: "passed"`). G2 et G3 avant
      le sprint 3 ; G5, G6, G8 avant la fusion sur `main`.

### 20.2 Déploiement (canari d'abord)

1. Sprints 1-5 fusionnés sur une branche d'intégration ; CI verte ; revue de Jérôme
   pour le sprint 4 (`authorized_keys`).
2. **Canari `REDACTED-HOST`** (autoupdate en pause, branche d'intégration extraite dans
   `~/.local/share/chezmoi` — attention aux sources doubles) : `chezmoi apply` ;
   `secret-read --status` ; `secret-read --backend connect op://Infra/Telegram/chat-id`
   puis `--backend cloud` (si compte de service) ; vérifier journal/`ps` sans secret.
3. Connect arrêté : `REDACTED-HOST` en `connect` ⇒ code 3, `sha256sum` des fichiers
   inchangé, une alerte `connect-down` ; repasser `REDACTED-HOST` en `auto` + compte de
   service ⇒ repli, **une** alerte `fallback`, 2ᵉ run sans alerte ; Connect relancé ⇒
   `backend=connect` au run suivant.
4. Un poste macOS en `auto` (Connect puis application de bureau, biométrie).
5. Un master fleet : `fleet notify-test`, `fleet check` sur un hôte OPNsense/HA.
6. Fusion sur `main` ⇒ `chezmoi-autoupdate` déploie ; suivre `secret-read --status`
   hôte par hôte (fleet), corriger les hôtes `unconfigured`.
7. Après 7 jours sans alerte inattendue (définie en §2) et avec tous les hôtes
   configurés (§2) : supprimer les copies `Private` des éléments
   machine (`Telegram`, `Fleet`, champs machine de `Shell Secrets`) ; vérifier qu'aucun
   hôte ne lit encore `Private` pour eux (journal `secret-read`).
8. Windows : refaire le fichier `TELEGRAM_TOKEN_FILE` depuis `op://Infra/Telegram/bot-token`
   si le jeton tourne (procédure `docs/FLEET.md`).

### 20.3 Report vers le plan LiveSync (`build-candidate/livesync-cli-v2`, non exécuté)

Le plan LiveSync n'est **pas** réécrit. Une note datée est ajoutée en tête de son
`spec.md` ; à l'exécution de ce plan (après la fusion de celui-ci) :

- `LiveSync-Noxys`, `LiveSync-Jsoyer` sont créés **dans `Infra`** ; `livesync-settings
  render --from-op` lit via `secret-read --item op://Infra/LiveSync-<Nom>` (au lieu de
  `op item get … --vault Private`), ce qui marche sur les hôtes sans écran ;
- `LiveSync-Varonis` reste dans `Private` (D7) et n'est provisionné que depuis un poste
  par le transfert stdin déjà prévu (`op item get … --vault Private … | ssh <hôte>
  livesync-settings render --from-stdin`) ;
- le sprint qui écrit `livesync-settings` reçoit cette consigne dans ses `shared_contracts`
  (mise à jour de son fichier de sprint au moment de l'exécution, pas maintenant).
