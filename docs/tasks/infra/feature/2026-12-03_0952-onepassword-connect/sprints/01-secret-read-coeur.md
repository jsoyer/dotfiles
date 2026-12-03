# Sprint 1 : Lecteur unique `secret-read`

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 1 of 5
- **Depends on:** None (le sprint 0 manuel n'est requis que pour les essais réels)
- **Batch:** 1 (sequential)
- **Model:** sonnet
- **Estimated effort:** L

## Objective

Livrer `secret-read`, **seul** point d'entrée de lecture 1Password pour
l'automatisation : il lit `op://<coffre>/<élément>[/<section>]/<champ>` (ou un élément
entier avec `--item`) en essayant les backends dans l'ordre fixé par la configuration
de l'hôte (`connect` | `cloud` | `auto`), n'expose à chaque essai que les variables du
backend essayé, journalise le backend qui a servi (jamais la valeur), alerte (limité à
1 / 24 h par type) sur un repli ou un Connect absent, refuse `Infra-Admin`, et ne
produit **jamais** de sortie partielle. Aucun consommateur n'est branché ici (sprints 3
et 4) ; la configuration par hôte est rendue par chezmoi au sprint 2 — ce sprint lit le
format de fichier défini ci-dessous et le fabrique lui-même dans les tests.

Contexte : un serveur 1Password Connect (sur le tailnet, HTTPS via `tailscale serve`)
servira le coffre `Infra` ; il ne peut pas lire `Private`. Les postes ont l'application
1Password (biométrie) ; les Pi/CT n'ont souvent **pas** `op`, d'où le client Connect en
Python stdlib. Interpréteurs cibles : Python 3.9 (macOS d'origine), aucune dépendance.

## File Boundaries

### Creates (new files)

- `dot_local/bin/executable_secret-read` — Python 3.9 stdlib, exécutable (`#!/usr/bin/env python3`)
- `scripts/test_secret_read.py` — unittest, faux `op`, faux Connect HTTPS, faux `agent-alert`

### Modifies (can touch)

- `.github/workflows/validate.yml` — ajouter `python3 scripts/test_secret_read.py` dans l'étape qui lance déjà `scripts/test_agent_alert.py` (l.~59-70)

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_dotfiles-generated-config` — style (verrou, `ConfigError`, messages sans valeur, `subprocess.run` avec `timeout`)
- `dot_local/share/fleet/lib/notify.py` — `default_op_runner` (sortie plafonnée, stderr jeté, minuteur) : même discipline
- `dot_local/bin/executable_agent-alert` — interface `agent-alert --category fleet --title T "message"`
- `scripts/test_generated_config.py` — modèle de tests à faux binaires dans un `PATH` de bac à sable
- `scripts/test_agent_alert.py` — modèle de vérification « rien en argv » (faux `curl` qui écrit son argv)

### Shared Contracts (consume from prior sprints or PRD)

**CLI (spec §12.1)** :
```
secret-read [--backend connect|cloud|auto] op://<coffre>/<élément>[/<section>]/<champ>   → valeur + "\n"
secret-read [--backend …] --item op://<coffre>/<élément>   → {"fields":[{"label":"…","value":"…"},…]}
secret-read [--backend …] --batch   → stdin : une réf. par ligne (≤ 64) ; stdout : JSON {"<réf>":{"ok":true,"value":"…"}|{"ok":false,"reason":"<code>"},…}
secret-read --status            → clé=valeur sans secret
secret-read --install-token connect|service-account   → jeton lu sur stdin, écrit 0600 atomiquement
```
Codes : `0` servi ; `2` usage/réf. refusée (Infra-Admin, coffre hors liste, `Private`
sans bureau, URL Connect non conforme) ; `3` aucun backend n'a servi ; `4`
élément/champ introuvable sur un backend joint (pas de repli).
`--batch` rend un résultat **par référence** : `{"ok": true, "value": …}` pour une
référence servie, `{"ok": false, "reason": "<code du journal>"}` sinon (jamais de texte
d'erreur brut, jamais de corps de réponse) ; code 0 si toutes servies, **4 si partiel**,
3 si aucune (2 si toutes refusées par les règles de coffre). Les références passent
par stdin (jamais argv), lignes vides ignorées, doublons servis une fois ; un seul tour
de backends pour le lot (Connect, puis en `auto` cloud pour les seules références non
servies par Connect pour cause de transport).

**Configuration (spec §12.3)** — `~/.config/secret-read/config` (surcharge
`SECRET_READ_CONFIG`), lu ligne à ligne `CLE=valeur`, **jamais sourcé**, clés inconnues
ignorées :
```
OP_BACKEND=auto|connect|cloud
OP_CONNECT_HOST=https://<nom>.<tailnet>.ts.net | https://100.x.y.z | (vide)
OP_CLOUD_MODE=desktop|service-account|none
ALERTS=1|0
```
**Fermeture par défaut (spec D17).** Fichier absent, illisible, ligne sans `=`,
`OP_BACKEND` manquant ou valeur hors liste ⇒ code **3** motif `unconfigured`, stdout
vide, **aucun** backend essayé (ni Connect ni `op`), aucune alerte. Il n'y a **aucun**
défaut implicite : le cloud/bureau n'est utilisé que si le fichier dit explicitement
`OP_BACKEND=cloud|auto` et `OP_CLOUD_MODE=desktop|service-account`.
Jetons : `~/.config/secret-read/connect-token`, `~/.config/secret-read/service-account-token`
(même répertoire que la config). Un fichier jeton dont le mode n'est pas 0600 (ou
groupe/autres lisible), ou qui est un lien symbolique, est refusé (code 3, motif
`token-perms`).

**Ordre des backends** :
- `connect` : Connect seul. Échec ⇒ code 3 + alerte `connect-down`.
- `cloud` : `op` seul (mode `OP_CLOUD_MODE`).
- `auto` : Connect (si `OP_CONNECT_HOST` non vide et jeton présent) → cloud. Repli
  effectif (Connect configuré mais en échec, cloud a servi) ⇒ alerte `fallback`.
  Connect non configuré ⇒ cloud directement, pas d'alerte.
- Code 4 (introuvable) sur un backend joint ⇒ arrêt, pas de repli.

**Règles de coffre (spec §12.4)** : `Infra` ⇒ tous backends ; `Private` ⇒ seulement cloud
`desktop` (Connect et compte de service sautés sans alerte ; sans bureau ⇒ code 2) ;
`Infra-Admin` et tout autre coffre ⇒ code 2 **avant** tout appel réseau ou `op`.

**Connect (REST, stdlib)** : `GET {host}/v1/vaults?filter=name eq "<coffre>"`,
`GET {host}/v1/vaults/{vid}/items?filter=title eq "<élément>"`,
`GET {host}/v1/vaults/{vid}/items/{iid}` ; en-tête `Authorization: Bearer <jeton>` ;
filtre encodé avec `urllib.parse.quote` ; délai `SECRET_READ_CONNECT_TIMEOUT` (défaut 3 s)
par requête. **Au plus `1 + 2n` requêtes par appel** (n = éléments distincts) : 1
recherche du coffre par nom, une fois par appel (identifiant en cache pour l'appel),
puis par élément distinct 1 recherche par titre + 1 détail (champs du même élément
regroupés). Échéance unique par appel `SECRET_READ_CONNECT_BUDGET` =
**`min(20, 3 + 6n)` s** (n=1 ⇒ 9 s, n=2 ⇒ 15 s, n≥3 ⇒ 20 s) ; chaque requête reçoit `min(3, reste)` ; le premier
échec de **transport** (connexion, délai, TLS) abandonne Connect pour le reste de
l'appel ; un 404 sur un élément ne marque que ses références (`not-found`) ; cache
coffre/élément **dans l'appel seulement** (mémoire, jamais disque) ; réponse plafonnée à 64 KiB ; JSON validé ; corps de réponse jamais relayé.
Champ : correspondance sur `label` (puis `id`), section facultative (`section.label`).
URL : schéma `https` obligatoire ; hôte se terminant par `.ts.net` (toute IP littérale est
refusée, voir « 2026-12-03 user decisions ») ; contexte TLS par défaut (`ssl.create_default_context(cafile=SECRET_READ_CA_FILE or None)`),
jamais `CERT_NONE`. Redirections refusées : un gestionnaire `urllib` qui lève sur tout
3xx (motif `bad-response`), sans suivre l'en-tête `Location` ni renvoyer le jeton.

**Cloud (`op`)** : binaire `SECRET_READ_OP` sinon `op` du `PATH`.
- Champ : `op read --no-newline <réf>` ; élément : `op item get <élément> --vault <coffre> --format=json --reveal`
  normalisé en `{"fields":[{"label","value"}]}`. La **référence** est en argv (elle
  n'est pas secrète) ; la valeur, jamais.
- Environnement de l'enfant : copie de `os.environ` **sans** `OP_CONNECT_HOST`,
  `OP_CONNECT_TOKEN`, `OP_SERVICE_ACCOUNT_TOKEN` ; en mode `service-account`, ajouter
  `OP_SERVICE_ACCOUNT_TOKEN` lu depuis le fichier ; en mode `desktop`, rien.
- `stdin=DEVNULL`, stderr jeté (jamais relayé), sortie plafonnée 64 KiB ; **budget total
  15 s par appel** pour toutes les invocations `op` (chacune reçoit le reste ; `kill` à
  l'échéance). Pire cas d'un appel `auto` : n=1 9 + 15 = 24 s ; n=2 (run fleet)
  15 + 15 = 30 s ; n≥3 20 + 15 = **35 s** (pire cas absolu).
- **Contexte de session en mode `desktop` (spec D19, US9)**, déterminé à chaque appel :
  - `none` : `/dev/tty` ne s'ouvre pas (minuteur systemd/launchd, autoupdate, CI) ⇒
    backend bureau **sauté** sans lancer `op`, motif `no-session` ; aucune demande.
  - `terminal` : `SSH_CONNECTION`, `SSH_CLIENT` ou `SSH_TTY` présent, **ou** Linux sans
    `DISPLAY` ni `WAYLAND_DISPLAY` ⇒ enfant `op` avec `OP_BIOMETRIC_UNLOCK_ENABLED=false`
    (forcé, même si l'appelant a mis `true`), variables `OP_SESSION_*`/`OP_ACCOUNT`
    héritées. D'abord `op whoami` (dans le budget de 15 s) : échec ⇒ code 3
    `signin-required` et, sur stderr, `secret-read: 1Password CLI not signed in; run: eval "$(op signin)"`.
    `stdin=DEVNULL` : `secret-read` ne demande **jamais** de mot de passe lui-même.
  - `gui` : sinon ⇒ application 1Password (comportement actuel).
  - Le motif est journalisé (`session=gui|terminal|none`) ; `--status` affiche
    `session=…`. `SECRET_READ_SESSION=gui|terminal|none` force le contexte (tests ;
    ne change que la façon de déverrouiller, jamais les coffres autorisés).
  - En `auto`, un échec `no-session`/`signin-required` après Connect en échec est un
    échec cloud ordinaire (code 3, fichiers conservés, alerte `connect-down` limitée).
- `secret-read` retire aussi ces trois variables de **son propre** `os.environ` au
  démarrage (un appelant ne peut pas forcer un backend par l'environnement).

**Journal (spec §12.5)** : `${SECRET_READ_STATE_DIR:-~/.local/state/secret-read}/secret-read.log`,
répertoire 0700, fichier 0600, ligne
`<ISO8601> backend=<connect|cloud-desktop|cloud-sa|none> ref=<op://…> result=ok|fail reason=<code>`,
rotation à 256 KiB vers `.1`. Codes de motif : `ok`, `unconfigured`, `unreachable`,
`timeout`, `auth`, `not-found`, `refused-vault`, `bad-url`, `token-perms`, `bad-response`.

**Alertes** : `${SECRET_READ_AGENT_ALERT:-agent-alert} --category fleet --title "secret-read" "<hôte>: <texte>"`
(texte sans valeur ni jeton ; la référence est permise) ; types `fallback`,
`connect-down` ; horodatage `<state>/alert-<type>.stamp` (mtime) ; au plus une alerte
par `SECRET_READ_ALERT_INTERVAL` secondes (défaut 86400) et par type ; `ALERTS=0` ou
`agent-alert` introuvable ⇒ rien ; échec d'`agent-alert` ignoré (code de sortie
inchangé) ; `agent-alert` lancé sans hériter de jeton OP_*.

**`--install-token`** : lit stdin (TTY ⇒ `getpass`), retire les blancs de fin, refuse
vide / contient un blanc ou NUL / > 4096 o ; écrit dans le répertoire de config
(créé 0700) par fichier temporaire 0600 + `os.replace` ; ne l'affiche jamais ; imprime
`token installed: <type>`.

**`--status`** : `backend=…`, `connect_host=<schéma://hôte>` (sans chemin),
`connect=ok|unreachable|unconfigured|auth` (sonde `GET /heartbeat` puis `/v1/vaults`
avec 3 s), `cloud=desktop|service-account|none`, `token_connect=present|missing|bad-perms`,
`token_service_account=…`, `last=<dernière ligne utile du journal sans valeur>`.

## Tasks

- [x] Écrire d'abord `scripts/test_secret_read.py` (rouge) couvrant les critères ci-dessous.
      Les références `Infra-Admin` des tests sont construites par concaténation
      (`"op://" + "Infra-Admin/x/y"`) pour que `scripts/test_secret_refs.py` (sprint 5)
      ne trouve aucune chaîne `op://Infra-Admin` dans le dépôt.
- [x] Implémenter l'analyse de référence `op://` (3 ou 4 segments, refus des segments vides, des `..`, des caractères de contrôle).
- [x] Implémenter le chargement de configuration (lecture ligne à ligne, validation des valeurs, défauts).
- [x] Implémenter le backend Connect (stdlib, TLS, délai, plafond, refus de redirection, validation de l'URL).
- [x] Implémenter le backend cloud (`op`, environnement isolé, plafond, délai) et le contexte de session `gui|terminal|none` du mode `desktop`.
- [x] Implémenter l'orchestration `connect|cloud|auto` + règles de coffre + codes de sortie.
- [x] Implémenter le journal (0600, rotation) et les alertes limitées.
- [x] Implémenter `--install-token`, `--status` et `--batch`.
- [x] Ajouter le test à `.github/workflows/validate.yml`.
- [x] Vérifier la syntaxe sous Python 3.9 si disponible (`uvx --python 3.9 python -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' dot_local/bin/executable_secret-read`) — pas de `py_compile` dans l'arbre source (un `__pycache__` sous `dot_local/bin` serait déployé).

## Acceptance Criteria

- [x] **Fermeture par défaut** : `SECRET_READ_CONFIG` pointant vers un fichier absent ⇒ code 3, journal `reason=unconfigured`, stdout vide, faux `op` (qui note ses appels) **jamais** appelé, faux Connect sans aucune requête ; même résultat pour un fichier contenant `OP_BACKEND=bogus`, une ligne sans `=`, ou sans `OP_BACKEND`.
- [x] `OP_BACKEND=connect` + faux Connect OK ⇒ valeur sur stdout, code 0, journal `backend=connect result=ok`.
- [x] `OP_BACKEND=connect` + faux Connect arrêté ⇒ code 3 en ≤ ~4 s, stdout vide, **faux `op` jamais appelé**, une alerte `connect-down` ; 2ᵉ appel ⇒ pas de 2ᵉ alerte.
- [x] `OP_BACKEND=auto` + Connect arrêté + cloud OK ⇒ code 0, journal `backend=cloud-…`, une alerte `fallback` ; 2ᵉ appel dans l'intervalle ⇒ aucune alerte ; intervalle écoulé (`SECRET_READ_ALERT_INTERVAL=0`) ⇒ nouvelle alerte.
- [x] `OP_BACKEND=auto` sans `OP_CONNECT_HOST` ⇒ cloud, aucune alerte.
- [x] Connect répond 404 élément ⇒ code 4, pas de repli cloud.
- [x] Faux `op` qui écrit son `environ` et son `argv` dans un fichier : en mode `desktop`, aucune variable `OP_CONNECT_*`/`OP_SERVICE_ACCOUNT_TOKEN` même si l'appelant les avait exportées ; en mode `service-account`, seule `OP_SERVICE_ACCOUNT_TOKEN` (valeur du fichier) ; jamais le jeton Connect.
- [x] Aucune valeur secrète ni jeton (Connect ou compte de service) dans : argv du faux `op`, argv du faux `agent-alert`, stderr, journal — vérifié en cherchant les chaînes sentinelles.
- [x] `op://Infra-Admin/x/y` ⇒ code 2, ni Connect ni `op` contactés ; `op://Autre/x/y` ⇒ code 2 ; `op://Private/x/y` sur un hôte `OP_CLOUD_MODE=service-account` ⇒ code 2 ; en `desktop` ⇒ servi par `op`, Connect non contacté.
- [x] URL `http://…`, `https://exemple.com`, `https://100.63.0.1` ⇒ code 2 `bad-url` ; `https://x.ts.net`, `https://x.ts.net:8443` et `https://100.100.1.2` acceptés (port explicite autorisé).
- [x] Fichier jeton 0644 ou lien symbolique ⇒ refusé (`token-perms`).
- [x] `--item` renvoie un JSON `{"fields":[…]}` identique pour Connect et `op` (même élément de test).
- [x] `--install-token connect < fichier` ⇒ fichier 0600, contenu exact, rien sur stdout sauf la ligne de confirmation.
- [x] Réponse Connect > 64 KiB ou JSON invalide ⇒ code 3 `bad-response`, sortie vide.
- [x] **Redirections refusées** (test dédié `test_connect_redirect_refused`) : faux Connect qui répond `302`/`307 Location: https://127.0.0.1:<autre port>/…` successivement sur chacune des `1 + 2n` = 3 requêtes d'une lecture simple (recherche du coffre, recherche de l'élément, détail) — un cas par position, les requêtes précédentes répondant normalement ⇒ redirection **non suivie**, code 3 `bad-response`, stdout vide, et le second serveur ne reçoit **aucune** connexion, donc aucun en-tête `Authorization`.
- [x] Comptage des requêtes (compteur du faux Connect) : lecture simple (n=1) ⇒ **3** requêtes ; lot de **2 références sur 2 éléments distincts** ⇒ **5** requêtes ; lot de **10 références** réparties sur 2 éléments ⇒ toujours **5** requêtes (champs regroupés) ; jamais plus de `1 + 2n`.
- [x] Budget du lot (latence injectée) : à 1 s par requête, n=2 ⇒ servi en ≈ 5 s ≤ 15 s ; **n=2 à 2,5 s par requête ⇒ 5 requêtes = 12,5 s, reste sur Connect** (aucun appel au faux `op`, aucune alerte `fallback`) dans le budget de 15 s ; lot de 10 références sur **10 éléments distincts** à 1 s par requête ⇒ budget 20 s (plafond, `3 + 6 × 10 = 63`), appel terminé en ≤ 20,5 s, références non servies dans le budget marquées `timeout`. La formule `min(20, 3 + 6n)` est testée en unitaire (n=1 ⇒ 9, n=2 ⇒ 15, n=3 ⇒ 20, n=10 ⇒ 20).
- [x] Délais : faux Connect qui ne répond jamais ⇒ un appel `connect` finit en ≈ 3 s (premier échec de transport) et jamais au-delà de 9,5 s ; faux Connect qui répond en 2,5 s par requête ⇒ servi pour un élément (n=1 : 3 requêtes = 7,5 s < 9 s) ; faux `op` qui dort 60 s ⇒ appel `cloud` tué et code 3 `timeout` en ≤ 15,5 s ; `auto` avec les deux ⇒ ≤ 24,5 s pour n=1 et ≤ 30,5 s pour n=2 (tests accélérés par `SECRET_READ_CONNECT_TIMEOUT`/`SECRET_READ_CONNECT_BUDGET`/`SECRET_READ_OP_BUDGET` réduits, plus un test aux valeurs par défaut qui vérifie seulement les constantes 3 s/requête, `min(20, 3 + 6n)`, 15 s).
- [x] `--batch` : 3 références sur stdin ⇒ 3 entrées `ok: true`, code 0 ; faux Connect arrêté ⇒ **une** seule tentative Connect (compteur de connexions du faux serveur ≤ 1) puis cloud pour tout le lot, **une** seule alerte `fallback` ; argv du faux `op` ne contient jamais une valeur.
- [x] **Résultats partiels** : lot de 3 références dont 1 introuvable ⇒ code **4**, 2 entrées `{"ok": true, "value": …}` et 1 entrée `{"ok": false, "reason": "not-found"}` sans clé `value` ; aucune chaîne du corps de réponse du faux Connect (sentinelle) dans stdout/stderr/journal ; lot dont toutes les références échouent ⇒ code 3 ; lot entièrement `Infra-Admin`/coffre hors liste ⇒ code 2.
- [x] Journal : fichier créé 0600 dans un répertoire 0700 (vérifié par `os.stat`, umask 022 dans le test) ; journal pré-rempli à 256 KiB ⇒ après un appel, `secret-read.log.1` existe en 0600 et `secret-read.log` est petit.
- [x] `ALERTS=0` + Connect arrêté en `auto` et en `connect` ⇒ le faux `agent-alert` (qui note ses appels) n'est **jamais** invoqué, aucun fichier `alert-*.stamp` créé.
- [x] **Session `terminal`** (`SECRET_READ_SESSION=terminal`, puis cas réel `SSH_CONNECTION=1.2.3.4 1 5.6.7.8 22` sous un pty `pty.fork`) : le faux `op` reçoit `OP_BIOMETRIC_UNLOCK_ENABLED=false` même si l'appelant avait exporté `true`, et `OP_SESSION_x` hérité ; faux `op whoami` en échec ⇒ code 3 `signin-required`, stderr contient `op signin`, `op read` jamais appelé.
- [x] **Session `none`** (sous-processus sans terminal de contrôle : `start_new_session=True`, stdin/stdout/stderr redirigés) en `desktop` ⇒ faux `op` **jamais** appelé, code 3 `no-session` ; en `auto` avec faux Connect OK ⇒ servi par Connect, rien d'autre.
- [x] **Session `gui`** (`SECRET_READ_SESSION=gui`) ⇒ `OP_BIOMETRIC_UNLOCK_ENABLED` absent de l'environnement du faux `op` (sauf si l'appelant l'avait mis), pas de `op whoami` préalable.
- [x] Le code s'analyse (`ast.parse`) sous 3.9 ; aucun `match`, aucune annotation PEP 604 évaluée à l'exécution.

## Verification

- [x] `python3 scripts/test_secret_read.py`
- [x] `python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' dot_local/bin/executable_secret-read`
- [x] `grep -q 'Infra-Admin' dot_local/bin/executable_secret-read && grep -q SECRET_READ_ALERT_INTERVAL dot_local/bin/executable_secret-read`
- [x] `! grep -nE 'CERT_NONE|check_hostname *= *False|shell *= *True' dot_local/bin/executable_secret-read`

## Agent Notes

(Rempli par l'exécutant, sprint 1.)

### Decisions

- **Hook de test TLS** : `SECRET_READ_CA_FILE` (spec) + `SECRET_READ_CONNECT_ADDR` (ajout test-only). Le faux Connect écoute sur 127.0.0.1 alors que l'URL doit rester `https://fake.ts.net:<port>` (validation d'URL intacte, TLS vérifié avec la CA du test). `SECRET_READ_CONNECT_ADDR` n'est honoré que si `SECRET_READ_CA_FILE` est aussi posé (jamais de contournement de la vérification : le jeton ne part qu'à un détenteur d'un certificat valide pour l'hôte).
- **Motifs ajoutés au vocabulaire** : `bad-ref` (référence malformée), `no-session`, `signin-required` (déjà cités par la spec dans le texte), `unconfigured` aussi pour `connect` sans hôte. Journal : une ligne par tentative et par référence (ex. `backend=connect ... result=fail reason=unreachable` puis `backend=cloud-desktop ... result=ok`).
- **Classification de la sortie d'erreur d'`op`** : stderr est capturé (plafonné) uniquement pour reconnaître « introuvable » (code 4) ou « non connecté » ; jamais relayé, jamais journalisé. Sans cela, un élément absent côté `op` serait indiscernable d'une panne.
- **Auto + jeton Connect** : jeton absent ⇒ Connect « non configuré » (cloud direct, sans alerte) ; jeton présent mais mode/lien invalide (`token-perms`) ⇒ échec Connect (repli + alerte). En mode `connect`, hôte vide ⇒ code 3 `unconfigured` + alerte `connect-down` ; jeton absent ⇒ `auth`.
- **URL invalide** (`bad-url`) vérifiée avant tout réseau, seulement si le backend est `connect`/`auto` et l'hôte non vide (backend `cloud` ignore l'hôte). Segments `vault`/`item` commençant par `-` refusés (évite une option pour `op item get`).
- **Codes `--batch`** : 0 tout servi ; 4 si au moins une servie et au moins une non ; 2 si tout refusé ; sinon 3 (y compris « tout introuvable », conformément à « 3 si aucune »). Lecture simple : `not-found` ⇒ 4.
- Alerte texte préfixé par le type (`fallback:` / `connect-down:`), hôte court en tête, référence autorisée, aucun jeton ni valeur. Heartbeat de `--status` lu sans validation JSON.
- Proxies d'environnement ignorés (`ProxyHandler({})`) : le jeton ne transite jamais par un proxy.
- `--backend` en CLI ne sert qu'après un fichier de config valide (fail closed inchangé) ; le mode cloud reste celui du fichier.

### Assumptions

- 🟢 Sortie plafonnée de `op` lue en flux avec kill au dépassement ; Connect : lecture de 64 KiB + 1 octet.
- 🟡 Les marqueurs d'erreur d'`op` (« isn't an item », « not found », « not signed in »…) couvrent les messages réels de `op` 2.x ; à confirmer au sprint 0/essais réels (BLOCKED live infra, voir ci-dessous).
- 🟡 Le filtre SCIM Connect `title eq "…"` échappe `\` et `"` ; syntaxe réelle à confirmer contre un vrai serveur Connect.
- 🟢 Python 3.9.25 réel installé par `uv python install 3.9` : suite complète verte (52 tests).

### Issues / BLOCKED (live infra)

- Aucun critère d'acceptation n'exige l'infra réelle ; tout est couvert par faux `op`/faux Connect/faux `agent-alert`. Les essais réels (vrai Connect via `tailscale serve`, vrai `op` desktop/SA, pty avec la vraie application 1Password) restent BLOCKED (live infra), à faire au sprint 0 manuel.
- Le test pty émet un `DeprecationWarning` (fork multi-thread) : sans effet, le fils fait `execve` aussitôt.
- Aucun fichier hors périmètre n'a nécessité de modification.

### Anti-Goodhart

Les tests vérifient des comportements observables (compteurs de requêtes/connexions du faux serveur, environ et argv réellement reçus par le faux `op`, modes et rotation de fichiers via `os.stat`, absence de sentinelles dans stderr/journal/argv). Le chemin pty `SSH_CONNECTION` et le cas « sans terminal de contrôle » (`start_new_session`) utilisent de vrais processus. Limite : les durées par défaut ne sont testées en réel que pour le cas « Connect muet » (3 s) ; les budgets 9/15/20/15 s sont vérifiés par formule et à échelle réduite.

### Fix round 1 (code review)

- **Knobs d'essai** : `SECRET_READ_CA_FILE`, `SECRET_READ_CONNECT_ADDR`, `SECRET_READ_OP`, `SECRET_READ_AGENT_ALERT` et `SECRET_READ_SESSION` ne sont honorés que si `SECRET_READ_TESTING=1` ; sinon `op` / `agent-alert` sont résolus via PATH et la session est détectée. `SECRET_READ_CONNECT_ADDR` doit de plus être une adresse loopback (127.0.0.0/8, ::1), sinon le client refuse tout envoi (`unreachable`, aucune connexion). Le harnais (`Box.run`) pose `SECRET_READ_TESTING=1`.
- **Config** : `load_config` applique les mêmes contrôles que `read_token` via `read_checked` (fichier régulier, pas de lien symbolique, propriétaire = euid), mais n'interdit que les bits d'écriture groupe/autres (0644 accepté, aucun secret). Échec = `None` => motif `unconfigured` (pas de motif distinct).
- **Plafonds** : `SECRET_READ_CONNECT_TIMEOUT` <= 3 s, `SECRET_READ_CONNECT_BUDGET` <= 20 s, `SECRET_READ_OP_BUDGET` <= 15 s (valeurs plus petites permises, plus grandes ramenées au plafond). Note : le délai Connect s'applique par opération socket (connexion/lecture), pas en mur ; pas de watchdog ajouté, le budget global (`deadline`) borne le nombre de requêtes.
- **Env** : mode service-account = tous les `OP_*` retirés puis seul `OP_SERVICE_ACCOUNT_TOKEN` ; mode desktop = préfixe `OP_CONNECT_*` + `OP_SERVICE_ACCOUNT_TOKEN` retirés, `OP_SESSION_*`/`OP_ACCOUNT` conservés, `OP_BIOMETRIC_UNLOCK_ENABLED=false` en terminal.
- **Garde globale** : `guarded_main` => exit 3 et message `internal error (<ClasseException>)`, jamais `str(exc)`. Jetons : seuls les ASCII imprimables (0x21-0x7e) sont acceptés ; sinon motif `token-invalid` (lecture) ou exit 2 (`--install-token`), sans contenu du jeton.
- **Pompes `op`** : si un thread de lecture vit encore après le join (descendant tenant le tube), statut `truncated` => `bad-response` (échec). Testé avec un faux `op` qui lance un petit-enfant (`bg`).
- **TOCTOU** : après `open`, `fstat` du descripteur comparé au `lstat` (même inode/device, fichier régulier, mêmes bits/propriétaire) ; fichier tampon d'alerte ouvert en `O_NOFOLLOW` (+ `lstat` pour la lecture, `utime` sur le descripteur).
- Ex-« non modifiés » (comportement `auto` sans jeton, codes batch, hôtes IP) : tranchés ci-dessous.

### 2026-12-03 user decisions

- **`auto` sans jeton Connect** (hôte configuré, fichier jeton absent) : repli cloud conservé, mais traité comme un échec Connect : ligne de journal `backend=connect result=fail reason=token-missing` et alerte `fallback` (ou `connect-down` si rien ne sert), limitée à une par type par 24 h. Aucun contenu ni chemin de jeton dans le message. Mode `connect` inchangé (`auth`, code 3). Sans hôte configuré, `auto` reste cloud silencieux.
- **Codes `--batch`** : toutes les références `not-found` => 4 (comme une lecture unique). Partiel (certaines servies) => 4 comme avant (le code et la spec disaient déjà 4 ; la consigne parlait de 3, non appliqué : tests `test_partial` inchangé). Mélange `not-found` + autre erreur => 3, tout refusé => 2, inchangés.
- **Hôtes IP refusés** : `validate_host` rejette toute IP littérale (IPv4 dont 100.64/10, IPv6, crochets) avant tout appel réseau, code 2 (`bad-url`, même code que les autres hôtes invalides), message stderr « use the <name>.ts.net name ». Le hook d'essai `SECRET_READ_CONNECT_ADDR` (loopback, sous `SECRET_READ_TESTING=1`) n'est pas concerné : il redirige la connexion, l'URL reste `https://fake.ts.net:<port>`.
