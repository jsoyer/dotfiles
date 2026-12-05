# Sprint 5 : Garde-fous dépôt, documentation, bascule

## Meta

- **PRD:** `../spec.md`
- **Sprint:** 5 of 5
- **Depends on:** Sprints 3, 4
- **Batch:** 4 (sequential)
- **Model:** sonnet
- **Estimated effort:** M

## Objective

Verrouiller dans la CI les règles de coffre au niveau du dépôt (plus aucune référence
machine à `Private`, jamais `Infra-Admin`, jamais Varonis dans `Infra`), documenter
l'exploitation (Connect, jetons par hôte, compte de service, **hôte sans écran de
voyage**, surcharge d'`op_backend`, révocation, bascule canari) et terminer la mise à
jour des références de documentation restantes. Aucun changement de comportement.

## File Boundaries

### Creates (new files)

- `scripts/test_secret_refs.py` — garde-fous dépôt (unittest, `git grep` dans le dépôt)
- `docs/SECRETS.md` — runbook 1Password Connect / coffres / jetons / voyage / accès SSH à une machine mixte (`op account add` une fois par poste, `eval "$(op signin)"`, motifs `signin-required`/`no-session`) / révocation / bascule

### Modifies (can touch)

- `.github/workflows/validate.yml` — ajouter `python3 scripts/test_secret_refs.py`
- `CLAUDE.md` — §Secret Management : `op://Infra/Shell Secrets` (machine) + `op://Private/Shell Secrets` (postes), `secret-read`, renvoi à `docs/SECRETS.md`
- `dot_local/bin/README.md` — l.~753 `op://Infra/Telegram` ; entrée `secret-read`
- `docs/ARCHITECTURE.md` — une ligne sur `secret-read` et les coffres (l.~223)
- `docs/ONBOARDING.md` — question `op_backend` à l'init, renvoi à `docs/SECRETS.md`

### Read-Only (reference but do NOT modify)

- `dot_local/bin/executable_secret-read`, `.chezmoitemplates/op-backend-default`, `.chezmoitemplates/op-backend`, `dot_config/secret-read/private_config.tmpl` — comportement à documenter
- `docs/GENERATED_CONFIG.md`, `docs/FLEET.md` — déjà mis à jour aux sprints 3 et 4 (lier, ne pas dupliquer)
- `docs/tasks/infra/feature/2026-12-03_0952-onepassword-connect/spec.md` — §3.1 (inventaire), §20 (sprint 0, déploiement)

### Shared Contracts (consume from prior sprints or PRD)

**Liste blanche `Private` (spec §3.1, BUREAU-PERSO)** — seuls fichiers où
`git grep -liE 'op://Private|vault[ ="]+Private'` peut trouver quelque chose (hors
`docs/tasks/`, `docs/session-learnings.md`) :
```
.chezmoi.toml.tmpl
.chezmoiscripts/03-configure/run_once_configure-gpg.sh.tmpl
.chezmoiscripts/03-configure/run_onchange_generate-secrets.sh.tmpl   (commentaire : Private/Shell Secrets personnel)
CLAUDE.md
README.md
docs/GENERATED_CONFIG.md
docs/ONBOARDING.md
docs/SECRETS.md
dot_aictx/agents/dotfiles-engineer.md
dot_config/isync/private_mbsyncrc.tmpl
dot_config/msmtp/private_config.tmpl
dot_config/nushell/config.nu
dot_config/nvim/README.md
dot_local/bin/executable_dotfiles-generated-config   (SSH Config macOS + Private/Shell Secrets personnel)
dot_local/bin/executable_secret-read                 (règles de coffre)
dot_shell_common/aliases.sh
scripts/test_generated_config.py
scripts/test_secret_read.py
scripts/test_secret_refs.py
```
Ajouter un fichier à cette liste = décision datée dans `spec.md` §9.

**Autres garde-fous** :
- `op://Infra-Admin` : aucune occurrence (hors `docs/tasks/`). Le mot `Infra-Admin`
  n'est permis que dans `dot_local/bin/executable_secret-read`, `scripts/test_secret_read.py`,
  `scripts/test_secret_refs.py`, `docs/SECRETS.md`, `CLAUDE.md`.
- Aucune référence `op://Infra/…` dont l'élément contient `varonis` (insensible à la casse).
- Aucune valeur au format de jeton Telegram (`[0-9]{6,}:[A-Za-z0-9_-]{30,}`) ni de
  jeton 1Password Connect (JWT `eyJ…` de ≥ 100 caractères) / compte de service
  (`ops_eyJ…`) dans le dépôt.
- `op_backend` : les trois valeurs `auto`, `connect`, `cloud` apparaissent dans
  `.chezmoitemplates/op-backend`, `dot_local/bin/executable_secret-read` et
  `.chezmoi.toml.tmpl`.

**`docs/SECRETS.md`** (anglais comme les autres docs du dépôt, ou français si Jérôme
préfère — suivre la langue de `docs/FLEET.md`) — sections attendues :
1. Coffres : `Infra` (machine), `Infra-Admin` (humain, postes seulement, jamais une
   machine), `Private` (personnel) ; Varonis jamais dans `Infra`.
2. `secret-read` : CLI, codes, journal, alertes (`fleet`, 1 / 24 h par type).
3. Backends et `op_backend` par hôte : tableau des défauts par profil ; **surcharge**
   (`chezmoi init` interactif ou `[data] op_backend` dans `~/.config/chezmoi/chezmoi.toml`
   puis `chezmoi apply`).
4. **Hôte sans écran de voyage** : `op_backend = "auto"`, `op_service_account = true`,
   installation du jeton de compte de service lecture seule `Infra` par stdin ; ce
   qui se passe en déplacement (repli cloud, une alerte par 24 h) et au retour
   (Connect de nouveau, sans action) ; comment revenir à `connect`.
5. Connect : hébergement hors dépôt, `tailscale serve` HTTPS, ACL, URL par hôte
   (`op_connect_host`) ; changer d'hôte Connect (Proxmox → Contabo) = changer la donnée
   sur chaque hôte, rien dans le dépôt.
6. Jetons : création par hôte (lecture seule, `Infra`), installation
   `… | ssh <hôte> secret-read --install-token connect`, révocation, rotation, fuite.
7. Diagnostic : `secret-read --status`, journal, cas `unconfigured`.
8. Bascule : canari `REDACTED-HOST`, puis parc, puis suppression des copies `Private` (spec §20.2).

## Tasks

- [x] Écrire `scripts/test_secret_refs.py` (garde-fous ci-dessus, messages nommant fichier:ligne sans afficher de valeur).
- [x] L'ajouter à `.github/workflows/validate.yml`.
- [x] Écrire `docs/SECRETS.md`.
- [x] Mettre à jour `CLAUDE.md`, `dot_local/bin/README.md`, `docs/ARCHITECTURE.md`, `docs/ONBOARDING.md`.
- [x] Lancer toute la batterie de tests et consigner les sorties dans les Agent Notes.
- [x] Préparer dans les Agent Notes la liste de contrôle canari (spec §20.2 étapes 2-5) à exécuter par Jérôme.

## Acceptance Criteria

- [x] `python3 scripts/test_secret_refs.py` vert sur la branche d'intégration et **rouge** si l'on réintroduit `op://Private/Telegram/bot-token` dans `dot_local/share/fleet/fleet.yml` (test de mutation documenté dans les notes).
- [x] `git grep -n 'op://Infra-Admin' -- ':!docs/tasks'` vide.
- [x] `test_secret_refs` contient deux cas nommés et testés en rouge : (a) `test_no_varonis_in_infra` — une ligne `op://Infra/LiveSync-Varonis/password` injectée dans un fichier temporaire analysé par la même fonction ⇒ échec nommant fichier:ligne ; (b) `test_no_infra_admin_ref` — une ligne `op://` + `Infra-Admin/x/y` (construite par concaténation) injectée ⇒ échec ; sur le dépôt réel les deux passent. Le mot `Infra-Admin` hors de la liste permise ⇒ échec.
- [x] `docs/SECRETS.md` couvre les 8 sections, dont le cas « headless de voyage » et la surcharge d'`op_backend`.
- [x] `CLAUDE.md` ne mentionne plus `op://Private/Shell Secrets` comme source unique.
- [ ] CI `validate.yml` entière verte. *(BLOCKED : flux local, aucun push ; étapes locales correspondantes vertes)*

## Verification

- [x] `python3 scripts/test_secret_refs.py`
- [x] `python3 scripts/test_secret_read.py && python3 scripts/test_op_backend.py && python3 scripts/test_generated_config.py`
- [x] `uvx pytest -q scripts/test_fleet_inventory.py scripts/test_fleet_report.py scripts/test_fleet_windows_contract.py`

## Agent Notes

### Décisions
- Liste blanche `Private` = §3.1 + `docs/ONEPASSWORD_ITEMS.md` + `scripts/test_livesync_settings.py` ; mot `Infra-Admin` = liste du sprint + `docs/ONEPASSWORD_ITEMS.md` (décision datée D20, spec §9). `docs/tasks/` et `docs/session-learnings.md` exclus de toutes les règles.
- `scripts/test_secret_refs.py` (15 tests, stdlib, py3.9) : `git grep --untracked -I` comme préfiltre, puis la même fonction `check_lines`/`scan_file` sur le dépôt et sur les fichiers temporaires injectés ; messages `fichier:ligne: règle`, jamais la valeur. Règles `Infra-Admin` (référence et mot) et Varonis insensibles à la casse ; Varonis = `op://Infra/[^"'/]*varonis` (noms d'éléments avec espaces) ; mot `Infra-Admin` ancré `(^|[^A-Za-z0-9-])` pour ne pas viser l'agent vendu `windows-infra-admin`. JWT = `eyJ` + ≥ 97 car. (`.` inclus), `ops_eyJ…`, Telegram `[0-9]{6,}:[A-Za-z0-9_-]{30,}`.
- Les littéraux de test Varonis sont coupés (`"op://" + "Infra/…"`) : sinon l'invariant `! git grep -qiE 'op://Infra/[^/]*varonis'` (INVARIANTS.md du PRD) les trouvait dans le fichier de test lui-même.
- `INVARIANTS.md` racine L30/L46 : `python3 -m pytest` → `uvx pytest` (pytest absent sous linuxbrew 3.15), décision de l'orchestrateur.
- `docs/SECRETS.md` en anglais, 8 sections, noms d'hôtes en espaces réservés (`<host>`, `<connect-host>`, `<canary-host>`) ; renvoie à `docs/ONEPASSWORD_ITEMS.md`, `docs/GENERATED_CONFIG.md`, `docs/FLEET.md`. Chaque option, code et motif cité (`--status`, `--install-token`, `--batch`, `--backend`, `--item`, `unconfigured`, `not-found`, `unreachable`, `signin-required`, `no-session`, `.log.1`…) vérifié par grep dans `executable_secret-read`.

### Preuves
- `python3` / `uvx --python 3.9 python` : test_secret_refs 15 OK / 15 OK ; test_secret_read 72 / 72 ; test_op_backend 17 / 17 ; test_generated_config 47 / 47.
- `uvx pytest -q scripts/test_fleet_inventory.py scripts/test_fleet_report.py scripts/test_fleet_windows_contract.py` : 279 passed, 20 subtests ; py3.9 `unittest` : 279 OK ; test_fleet_selector 12 passed.
- Mutation réelle : `op://` + `Private/Telegram/bot-token` ajouté à `dot_local/share/fleet/fleet.yml` ⇒ rouge `dot_local/share/fleet/fleet.yml:316: private-vault-outside-allowlist` ; idem `Infra/Work Varonis/x` ⇒ `…:316: varonis-item-in-infra` ; fichier restauré.
- `git grep -n 'op://Infra-Admin' -- ':!docs/tasks'` : vide. `git diff --check` : propre. `py_compile` : 0. 25/25 commandes Verify des deux INVARIANTS.md : vertes.
- Revue (sonnet) : NEEDS CHANGES, 0 bloquant ; 3 🟡 corrigés (Varonis avec espace, casse `Infra-Admin`, nom d'hôte réel dans SECRETS.md) + 2 🟢 (fichier supprimé ignoré, guillemets simples pour `op_backend`). Laissé : `-I` ignore les binaires ; assertion « pas de valeur » quasi redondante.

### Non vérifié / BLOCKED
- CI GitHub `validate.yml` (flux local, aucun push). 1Password/Connect en direct, compte de service, `--install-token` réel, Windows : BLOCKED par conception (faux seulement).
- `docs/SECRETS.md` dit que le jeton du compte de service est montré une fois et rangé avec les identifiants d'admin, jamais dans `Infra` : l'emplacement réel n'est pas dans le code, à confirmer par Jérôme.
- `op_connect_host` documenté comme nom `https://…ts.net` : `validate_host` refuse les IP ; spec §12.2 cite `https://100.x.y.z` (écart de spec, le code fait foi).

### Liste de contrôle canari pour Jérôme (spec §20.2 étapes 2-5, aussi dans docs/SECRETS.md §8)
1. Étape 2, sur `REDACTED-HOST` : suspendre chezmoi-autoupdate ; source chezmoi (`~/.local/share/chezmoi`) sur la branche à tester ; `chezmoi apply` ; `secret-read --status` ; `secret-read --backend connect op://Infra/Telegram/chat-id >/dev/null; echo $?` (puis `--backend cloud` si compte de service) ; vérifier journal et `ps` (aucun jeton en argv/env).
2. Étape 3 : Connect arrêté, `REDACTED-HOST` en `connect` ⇒ code 3, `sha256sum` des fichiers générés inchangé, une alerte `connect-down` ; en `auto` + compte de service ⇒ repli, une alerte `fallback`, aucune au 2e run ; Connect relancé ⇒ `backend=connect` au run suivant.
3. Étape 4 : un poste macOS en `auto` (Connect puis application + biométrie).
4. Étape 5 : depuis un master fleet, `fleet notify-test` et `fleet check` sur un hôte OPNsense ou HA.
5. Puis (étapes 6-7) : fusion dans `main`, `secret-read --status` hôte par hôte (corriger tout `unconfigured`) ; après 7 jours sans alerte inattendue, supprimer les copies `Private` des éléments machine.
