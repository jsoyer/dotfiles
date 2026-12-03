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

- [ ] Écrire `scripts/test_secret_refs.py` (garde-fous ci-dessus, messages nommant fichier:ligne sans afficher de valeur).
- [ ] L'ajouter à `.github/workflows/validate.yml`.
- [ ] Écrire `docs/SECRETS.md`.
- [ ] Mettre à jour `CLAUDE.md`, `dot_local/bin/README.md`, `docs/ARCHITECTURE.md`, `docs/ONBOARDING.md`.
- [ ] Lancer toute la batterie de tests et consigner les sorties dans les Agent Notes.
- [ ] Préparer dans les Agent Notes la liste de contrôle canari (spec §20.2 étapes 2-5) à exécuter par Jérôme.

## Acceptance Criteria

- [ ] `python3 scripts/test_secret_refs.py` vert sur la branche d'intégration et **rouge** si l'on réintroduit `op://Private/Telegram/bot-token` dans `dot_local/share/fleet/fleet.yml` (test de mutation documenté dans les notes).
- [ ] `git grep -n 'op://Infra-Admin' -- ':!docs/tasks'` vide.
- [ ] `test_secret_refs` contient deux cas nommés et testés en rouge : (a) `test_no_varonis_in_infra` — une ligne `op://Infra/LiveSync-Varonis/password` injectée dans un fichier temporaire analysé par la même fonction ⇒ échec nommant fichier:ligne ; (b) `test_no_infra_admin_ref` — une ligne `op://` + `Infra-Admin/x/y` (construite par concaténation) injectée ⇒ échec ; sur le dépôt réel les deux passent. Le mot `Infra-Admin` hors de la liste permise ⇒ échec.
- [ ] `docs/SECRETS.md` couvre les 8 sections, dont le cas « headless de voyage » et la surcharge d'`op_backend`.
- [ ] `CLAUDE.md` ne mentionne plus `op://Private/Shell Secrets` comme source unique.
- [ ] CI `validate.yml` entière verte.

## Verification

- [ ] `python3 scripts/test_secret_refs.py`
- [ ] `python3 scripts/test_secret_read.py && python3 scripts/test_op_backend.py && python3 scripts/test_generated_config.py`
- [ ] `uvx pytest -q scripts/test_fleet_inventory.py scripts/test_fleet_report.py scripts/test_fleet_windows_contract.py`

## Agent Notes

(Rempli par l'exécutant.)
