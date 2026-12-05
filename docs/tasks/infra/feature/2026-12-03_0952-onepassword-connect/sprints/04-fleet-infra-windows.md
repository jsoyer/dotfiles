# Sprint 4 : Fleet sur `Infra` et contrat Windows

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 4 of 5
- **Depends on:** Sprints 1, 2
- **Batch:** 3 (parallèle avec le sprint 3 : aucun fichier commun)
- **Model:** sonnet
- **Estimated effort:** M
- **Revue obligatoire de Jérôme avant fusion** : ce sprint change la source des clés
  publiques écrites dans `~/.ssh/authorized_keys` (`restrict,command="/usr/local/libexec/fleet-agent"`)
  par `run_onchange_install-fleet-agent` et `fleet bootstrap` ; la fusion sur `main`
  se déploie partout par `chezmoi-autoupdate`.

## Objective

Faire lire **tous** les secrets fleet par `secret-read` et depuis le coffre `Infra` :
canal Telegram (`fleet.yml`), clés API OPNsense / Home Assistant, clés publiques des
masters (`bootstrap.py`, installateur de l'agent). Renforcer le contrat Windows : les
agents PowerShell ne lisent jamais 1Password ; seul le fichier `TELEGRAM_TOKEN_FILE`
porte le jeton, provisionné à la main depuis `op://Infra/Telegram/bot-token`.

## File Boundaries

### Creates (new files)

- (aucun)

### Modifies (can touch)

- `dot_local/share/fleet/lib/notify.py` — `default_op_runner` appelle `secret-read` ; `prefetch_secrets` (lecture groupée, cache du run, résultats par référence) ; minuteur 40 s
- `dot_local/share/fleet/lib/orchestrate.py` — au début d'un run qui notifie ou appelle une API, un seul `notify.prefetch_secrets(refs, env)` avec toutes les références `*_ref` de l'inventaire utilisées par ce run
- `dot_local/share/fleet/lib/bootstrap.py` — `OP_ITEM = "op://Infra/Fleet"`
- `dot_local/share/fleet/fleet.yml` — références `op://Infra/Telegram/…`, `op://Infra/Fleet/…`
- `.chezmoiscripts/03-configure/run_onchange_install-fleet-agent.sh.tmpl` — lecture des clés publiques via `secret-read`, `OP_ITEM="op://Infra/Fleet"`, empreinte
- `dot_local/share/fleet/agent/fleet-bootstrap.ps1` — commentaire l.22-23 (`op://Infra/Fleet/public-key-<master>`) seulement
- `scripts/test_fleet_report.py` — runner, références `Infra`
- `scripts/test_fleet_inventory.py` — références `Infra` (l.571-573, 591)
- `scripts/test_fleet_windows_contract.py` — contrat renforcé
- `scripts/test_fleet_agent.py` — seulement si un test lit le modèle de l'installateur et doit suivre le changement
- `docs/FLEET.md` — références et procédure de provisionnement du fichier jeton (l.237, 351-356, 397-437, 478)
- `docs/CHEZMOISCRIPTS.md` — l.110

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_secret-read` — CLI (sprint 1)
- `dot_local/share/fleet/lib/inventory.py` — validation `op://` (préfixe seulement : inchangé)
- `dot_local/share/fleet/lib/api_opnsense.py`, `dot_local/share/fleet/lib/api_homeassistant.py` — appellent `notify.default_op_runner` (servi par le cache du run, aucun changement)
- `dot_local/share/fleet/agent/fleet-agent.sh`, `dot_local/share/fleet/agent/fleet-agent.ps1` — lecture du fichier jeton (inchangée)
- `.chezmoitemplates/op-backend` — valeur effective (sprint 2)

### Shared Contracts (consume from prior sprints or PRD)

**`secret-read` (sprint 1)** : `secret-read op://<coffre>/<élément>/<champ>` ⇒ valeur
+ `\n` ; codes `0`/`2`/`3`/`4` ; jamais de valeur sur stderr.

**Runner fleet (spec §12.7)** — `notify.default_op_runner(args, env)` garde sa signature
(`args = ["op","read",ref]`) :
1. `env["FLEET_SECRET_READ"]` posé ⇒ `[FLEET_SECRET_READ, ref]` ;
2. sinon `env["FLEET_OP"]` posé ⇒ `[FLEET_OP, "read", ref]` (faux `op` des tests existants, inchangé) ;
3. sinon `~/.local/bin/secret-read` (chemin absolu, les unités systemd n'ont pas `~/.local/bin` dans `PATH`) s'il est exécutable ⇒ `[ce chemin, ref]` ;
4. sinon `["secret-read", ref]`.
Plafond 4096 o, stderr jeté, `stdin=DEVNULL` inchangés ; **minuteur porté de 20 s à
40 s** (un appel `secret-read` dure au plus 20 s Connect + 15 s `op` = 35 s au plafond ;
un run fleet lit n=2 éléments distincts, `Telegram` et `Fleet` : au plus 1 + 2 × 2 = 5
requêtes Connect, budget `min(20, 3 + 6 × 2)` = 15 s, donc 15 + 15 = 30 s ; spec §8).
Code ≠ 0 ⇒ `OSError("secret read failed")` (message sans référence ni valeur).

**Lecture groupée (spec §12.7, D18)** — `notify.prefetch_secrets(refs, env) -> None` :
- dédoublonne `refs`, appelle **une** fois le même exécutable que le runner (ordre 1/3/4
  ci-dessus) avec `--batch`, les références écrites sur **stdin** (jamais argv), sortie
  JSON plafonnée à 64 KiB, minuteur 40 s ; avec `FLEET_OP` (2), pas de lot : le cache
  reste vide et le runner garde l'appel `op read` à l'unité (tests existants inchangés) ;
- remplit un cache **en mémoire du processus**, vidé en fin de run (jamais sur disque,
  jamais dans `state/`) ; `default_op_runner` sert d'abord ce cache ;
- résultats **par référence** (code 0 ou 4) : les références `ok: true` sont servies
  depuis le cache ; une référence `ok: false` est marquée en échec et seul son
  consommateur échoue comme aujourd'hui (canal Telegram ou client API désactivé avec un
  motif sans valeur) — un jeton HA ou une clé OPNsense manquants **n'empêchent pas**
  l'alerte Telegram ; pas de nouvelle lecture à l'unité pour une référence du lot ;
- échec global (code 2/3, JSON invalide, délai) ⇒ toutes les références du lot marquées
  en échec, pas de nouvel essai groupé ni à l'unité ;
- un run = au plus **un** appel `secret-read` (donc un tour de Connect et au plus une
  alerte de repli).

**Références (spec §11)** :
```
telegram: {token_ref: "op://Infra/Telegram/bot-token", chat_ref: "op://Infra/Telegram/chat-id", thread_ref: "op://Infra/Telegram/thread-fleet"}
api.REDACTED-HOST: key_ref "op://Infra/Fleet/opnsense-api-key", secret_ref "op://Infra/Fleet/opnsense-api-secret"
api.ha-*: token_ref "op://Infra/Fleet/ha-<site>-token"
OP_ITEM = "op://Infra/Fleet"  (public-key-REDACTED-HOST, public-key-REDACTED-HOST)
```

**Installateur de l'agent** : remplacer `op read "${OP_ITEM}/public-key-${master}"` par
`"$SECRET_READ" "${OP_ITEM}/public-key-${master}"` avec
`SECRET_READ="{{ .chezmoi.sourceDir }}/dot_local/bin/executable_secret-read"` (pas de
dépendance à l'ordre d'application) ; garder **toute** la validation existante
(ed25519, blob, ligne existante conservée si lecture impossible, révocation des masters
retirés) ; empreinte : ajouter le hash de `secret-read` et la valeur de `op-backend`
dans les commentaires d'en-tête ; supprimer la ligne « 1Password CLI présent au rendu »
au profit de « secret-read configuré : backend=<…> ».

**Contrat Windows (spec §12.8)** : dans `fleet-agent.ps1` **et** `fleet-bootstrap.ps1`,
aucune occurrence de `op read`, `op.exe`, `op item`, `OP_CONNECT`, `OP_SERVICE_ACCOUNT`,
`secret-read`, `/v1/vaults` ; la seule mention `op://` permise est
`op://Infra/Fleet/public-key-<master>` (commentaire de `fleet-bootstrap.ps1`).
`docs/FLEET.md` : provisionnement du fichier jeton —
Unix : `secret-read op://Infra/Telegram/bot-token | install -m 600 /dev/stdin ~/.config/fleet-agent/telegram-token` (ou depuis un poste par `ssh … 'umask 077; cat > …'`) ;
Windows : lecture sur un poste, copie par stdin SSH, ACL restreinte (procédure existante, référence changée).

## Tasks

- [x] Tests d'abord : `test_fleet_report.py` (runner : ordre `FLEET_SECRET_READ` > `FLEET_OP` > `~/.local/bin/secret-read` > `PATH`, argv attendu, plafond, message d'erreur sans réf.), `test_fleet_inventory.py` (réf. `Infra`), `test_fleet_windows_contract.py` (motifs interdits ci-dessus).
- [x] Modifier `notify.default_op_runner` (minuteur 40 s) et ajouter `notify.prefetch_secrets`.
- [x] Dans `orchestrate.py`, appeler `prefetch_secrets` une fois par run, avant `_make_notifier` et la construction des clients API, avec les références de l'inventaire effectivement utilisées (aucun appel en `--dry-run`).
- [x] Basculer `bootstrap.py`, `fleet.yml`, le commentaire de `fleet-bootstrap.ps1` sur `Infra`.
- [x] Modifier l'installateur de l'agent (lecture via `secret-read`, empreinte) — vérifier `bash -n` du rendu.
- [x] Mettre à jour `docs/FLEET.md` et `docs/CHEZMOISCRIPTS.md`.
- [x] Rédiger dans les Agent Notes le diff exact de la logique `authorized_keys` pour la revue de Jérôme (attendu : seule la commande de lecture change).

## Acceptance Criteria

- [x] `git grep -n 'op://Private' -- dot_local/share/fleet .chezmoiscripts/03-configure/run_onchange_install-fleet-agent.sh.tmpl scripts/test_fleet_*.py docs/FLEET.md docs/CHEZMOISCRIPTS.md` vide.
- [x] `fleet.yml` validé par `inventory.py` (tests verts) avec les références `Infra`.
- [x] Runner : avec `FLEET_SECRET_READ=<faux>` le faux reçoit exactement `[ref]` ; avec `FLEET_OP=<faux op>` il reçoit `["read", ref]` ; sans les deux et `~/.local/bin/secret-read` présent (HOME de bac à sable) ⇒ ce binaire est appelé.
- [x] **Un appel par run** : `FLEET_SECRET_READ=<faux secret-read qui ajoute une ligne à un compteur et répond au `--batch`>` ; un run planifié avec Telegram + OPNsense + HA ⇒ compteur = **1**, argv du faux = `["--batch"]` (aucune référence ni valeur en argv), toutes les valeurs servies depuis le cache ; lot en échec ⇒ compteur = 1 aussi (pas de rafale d'appels à l'unité).
- [x] **Référence facultative manquante** : le faux `--batch` rend code 4 avec `op://Infra/Fleet/ha-<site>-token` en `{"ok": false, "reason": "not-found"}` et les trois références `op://Infra/Telegram/…` en `ok: true` ⇒ le client HA concerné est sauté avec un motif sans valeur, **l'alerte Telegram part** (faux transport Telegram appelé une fois), code de sortie du run inchangé par rapport à aujourd'hui pour une API indisponible.
- [x] Minuteur : `default_op_runner` et `prefetch_secrets` tuent un faux `secret-read` qui dort au-delà du minuteur (test accéléré par une constante de module surchargée) et la constante par défaut vaut 40 (≥ 35 s, pire cas absolu d'un appel, + marge).
- [x] Installateur rendu (`chezmoi execute-template`) : `bash -n` OK ; aucune occurrence de `op read` ; clé invalide ⇒ ligne existante conservée (test existant ou nouveau).
- [x] Contrat Windows : les motifs interdits sont absents des deux `.ps1` (test).
- [x] `uvx pytest -q scripts/test_fleet_*.py` vert ; Python 3.9 compatible (pas de nouvelle syntaxe).
- [x] Revue de Jérôme consignée (progress.json `review`) avant fusion sur `main`. (2026-12-05, faite après la fusion de la PR #110)

## Verification

- [x] `uvx pytest -q scripts/test_fleet_inventory.py scripts/test_fleet_selector.py scripts/test_fleet_report.py scripts/test_fleet_windows_contract.py scripts/test_fleet_orchestrate.py scripts/test_fleet_appliances.py scripts/test_fleet_agent.py scripts/test_fleet_pull.py`
- [x] `grep -q 'op://Infra/Telegram/bot-token' dot_local/share/fleet/fleet.yml && grep -q 'op://Infra/Fleet' dot_local/share/fleet/lib/bootstrap.py`

## Agent Notes

### Décisions
- `notify.py` : `default_op_runner` sert d'abord le cache du run, puis `FLEET_SECRET_READ` > `FLEET_OP` > `~/.local/bin/secret-read` (HOME de l'env fourni) > `secret-read` (PATH du processus). Minuteur = constante de module `SECRET_TIMEOUT = 40`. `prefetch_secrets` : un seul `--batch` (références sur stdin), plafond 64 KiB, codes 0/4 seuls acceptés ; tout autre cas ou JSON invalide ou dépassement => toutes les références en échec (None), jamais de relecture à l'unité pour une référence du lot. Avec `FLEET_OP`, pas de lot. Cache en mémoire, vidé par `notify.clear_secret_cache()` dans un `finally` de `orchestrate.main`.
- `orchestrate.py` : `run_secret_refs` (références Telegram sauf si surchargées par `FLEET_TELEGRAM_*`, plus les `*_ref` des hôtes API cibles) et `prefetch_run_secrets`, appelés une fois après le verrou et avant `_make_notifier` pour `up`/`reboot` (jamais en `--dry-run`), et pour `notify-test`/`reminder` (Telegram seul).
- `fleet bootstrap` (`bootstrap.py`) lit ses clés publiques à l'unité via `default_op_runner` (donc `secret-read`, sans lot) : 2 lectures, hors périmètre « un appel par run ».
- Installateur : `python3 "$SECRET_READ"` (le fichier source est en mode 644, précédent `python3 "$HELPER"` dans `run_onchange_02-untap-blacklisted-taps`). Les tests de l'installateur (`test_fleet_agent.py`) remplacent la ligne `SECRET_READ=` du rendu par un faux en python3 ; `op` y est un piège (ne doit jamais être appelé).
- Outil de format automatique du dépôt : il reformate tout fichier édité via Edit ; les fichiers de lib et de tests ont donc été modifiés par script pour garder des diffs minimaux.

### Diff de la logique `authorized_keys` pour la revue de Jérôme
Fichier : `.chezmoiscripts/03-configure/run_onchange_install-fleet-agent.sh.tmpl`. Seules la source de lecture, son garde-fou et `</dev/null` (stdin fermé : un backend interactif ne peut pas bloquer `chezmoi apply`) changent ; ed25519, contrôle du blob base64, ligne existante conservée si lecture impossible, révocation des masters retirés, écriture atomique, lien symbolique, `exit 0` : inchangés.
```
-OP_ITEM="op://Private/Fleet"
+OP_ITEM="op://Infra/Fleet"
+SECRET_READ="{{ .chezmoi.sourceDir }}/dot_local/bin/executable_secret-read"
-if ! command -v op >/dev/null 2>&1; then
-    warn "1Password CLI (op) absent : cles des masters non installees (authorized_keys inchange)."
+if [ ! -f "$SECRET_READ" ] || ! command -v python3 >/dev/null 2>&1; then
+    warn "secret-read ou python3 absent : cles des masters non installees (authorized_keys inchange)."
-    key="$(op read "${OP_ITEM}/public-key-${master}" 2>/dev/null || true)"
+    key="$(python3 "$SECRET_READ" "${OP_ITEM}/public-key-${master}" 2>/dev/null </dev/null || true)"
```
En-tête (empreinte) : ligne `1Password CLI present au rendu` remplacée par `secret sha256: <hash de executable_secret-read>` et `secret-read configure : backend=<op-backend>`. Même changement de source côté `bootstrap.py` : `OP_ITEM = "op://Infra/Fleet"` et lecture via `default_op_runner` (donc `secret-read`).

### Hypothèses
- 🟢 `secret-read --batch` : JSON `{ref: {ok, value} | {ok: false, reason}}`, codes 0/4 exploitables (lu dans `executable_secret-read`).
- 🟡 Aucune vérification en direct de 1Password/Connect/Windows : tout est testé avec de faux exécutables.
- 🟡 Pas de test `main()` de bout en bout pour le câblage du prefetch (les tests `RunPrefetch` appellent `prefetch_run_secrets` + les consommateurs réels) ; le câblage est couvert par les tests existants (`FLEET_OP`, aucun lot) et par lecture.

### Problèmes
- Aucun fichier hors périmètre modifié. `test_fleet_agent.py` modifié (autorisé : suit le modèle de l'installateur).
- Un faux `secret-read` qui dort doit faire `exec sleep` : un `sleep` enfant garde le tube ouvert après `proc.kill()` (comportement préexistant du lecteur plafonné).
- Revue de Jérôme (G8) : acceptée le 2026-12-05, après la fusion de la PR #110 (la porte n'a pas été tenue avant fusion).
