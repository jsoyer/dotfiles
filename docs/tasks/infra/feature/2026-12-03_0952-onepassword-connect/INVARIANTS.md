# INVARIANTS — onepassword-connect

Contrats transverses du PRD `spec.md` (§12, §13). Chaque `Verify` sort en 0 si
l'invariant tient. Chemins relatifs à la racine du dépôt dotfiles. La ligne « Cible »
indique le sprint après lequel la commande doit passer et rester verte.

## Jamais Infra-Admin
- **Owner:** dépôt dotfiles ; refus codé dans `dot_local/bin/executable_secret-read`
- **Preconditions:** les accès d'administration (Proxmox, routeurs, DNS, Cloudflare, registraire) vivent dans `Infra-Admin`, accessible aux postes de Jérôme seulement.
- **Postconditions:** `secret-read` refuse `op://Infra-Admin/…` (code 2) avant tout appel réseau ou `op`.
- **Invariants:** aucune référence `op://Infra-Admin` dans le dépôt ; aucun jeton Connect, jeton machine ni compte de service n'a accès à `Infra-Admin` (revue sprint 0).
- **Verify:** `! git grep -q 'op://Infra-Admin' -- ':!docs/tasks' && grep -q 'Infra-Admin' dot_local/bin/executable_secret-read`
- **Fix:** retirer la référence ; si un jeton a eu accès au coffre, le révoquer et faire tourner les accès exposés.
- **Cible:** sprint 1.

## Private = personnel de bureau seulement
- **Owner:** `scripts/test_secret_refs.py` (liste blanche de spec §3.1 / sprint 5)
- **Preconditions:** tout secret lu sans surveillance vit dans `Infra`.
- **Postconditions:** les références `op://Private` / `--vault Private` restantes ne sont lues que sur un poste par l'application 1Password.
- **Invariants:** fichiers hors liste blanche sans `op://Private` ni `vault … Private` (hors `docs/tasks/`, `docs/session-learnings.md`).
- **Verify:** `python3 scripts/test_secret_refs.py`
- **Fix:** passer la référence sur `op://Infra/…` (si usage machine) ou ajouter le fichier à la liste blanche par décision datée en spec §14.
- **Cible:** sprint 5.

## Coffres autorisés par backend
- **Owner:** `dot_local/bin/executable_secret-read`
- **Preconditions:** l'appelant passe une référence `op://<coffre>/<élément>[/<section>]/<champ>`.
- **Postconditions:** `Infra` ⇒ backends machine ; `Private` ⇒ application de bureau seulement ; tout autre coffre ⇒ code 2.
- **Invariants:** Connect et compte de service ne sont jamais interrogés pour un coffre autre qu'`Infra`.
- **Verify:** `python3 scripts/test_secret_read.py`
- **Fix:** rétablir la table de spec §12.4 avant l'orchestration des backends.
- **Cible:** sprint 1.

## Jeton et secret jamais en argv ni dans les journaux
- **Owner:** `dot_local/bin/executable_secret-read`
- **Preconditions:** jetons lus depuis des fichiers 0600 (`~/.config/secret-read/`), installés par stdin.
- **Postconditions:** jeton Connect seulement dans l'en-tête HTTP du processus ; jeton de compte de service seulement dans l'environnement du sous-processus `op` ; valeurs seulement sur stdout.
- **Invariants:** aucune valeur ni jeton dans argv (`op`, `agent-alert`), stderr, `secret-read.log`.
- **Verify:** `python3 scripts/test_secret_read.py && ! grep -nE 'shell *= *True' dot_local/bin/executable_secret-read`
- **Fix:** repasser la donnée par en-tête/stdin/environnement ciblé ; révoquer le jeton exposé, purger `~/.local/state/secret-read/`.
- **Cible:** sprint 1.

## Isolation de l'environnement par backend
- **Owner:** `dot_local/bin/executable_secret-read`
- **Preconditions:** aucune (l'appelant peut avoir exporté n'importe quelle variable `OP_*`).
- **Postconditions:** `OP_CONNECT_HOST`, `OP_CONNECT_TOKEN`, `OP_SERVICE_ACCOUNT_TOKEN` retirés au démarrage ; l'enfant `op` ne reçoit que la variable du backend essayé.
- **Invariants:** `op` ne choisit jamais un backend de lui-même.
- **Verify:** `python3 scripts/test_secret_read.py && grep -q OP_SERVICE_ACCOUNT_TOKEN dot_local/bin/executable_secret-read`
- **Fix:** reconstruire l'environnement de l'enfant à partir d'une copie filtrée.
- **Cible:** sprint 1.

## Connect = HTTPS sur le tailnet, délai court
- **Owner:** `dot_local/bin/executable_secret-read`
- **Preconditions:** `op_connect_host` est une donnée par hôte, jamais codée.
- **Postconditions:** URL `https://` vers `*.ts.net` ou `100.64.0.0/10`, vérification TLS active, ≤ 3 s par requête, au plus `1 + 2n` requêtes par appel (n = éléments distincts), budget Connect par appel `min(20, 3 + 6n)` s, redirections (3xx) refusées sans suivre `Location`.
- **Invariants:** pas de `CERT_NONE`, pas d'`http://`, pas d'hôte Connect codé dans le dépôt.
- **Verify:** `f=dot_local/bin/executable_secret-read; ! grep -qE 'CERT_NONE|check_hostname *= *False' $f && grep -q SECRET_READ_CONNECT_TIMEOUT $f && python3 scripts/test_secret_read.py`
- **Fix:** rétablir la validation d'URL et le contexte TLS par défaut.
- **Cible:** sprint 1.

## Alertes limitées
- **Owner:** `dot_local/bin/executable_secret-read`
- **Preconditions:** `agent-alert` configuré (sinon rien n'est envoyé, sans erreur).
- **Postconditions:** au plus une alerte `fleet` par type (`fallback`, `connect-down`) et par `SECRET_READ_ALERT_INTERVAL` (défaut 86400 s) ; jamais si `ALERTS=0` (`mac-pro`).
- **Invariants:** un hôte de voyage en repli permanent n'envoie qu'une alerte par jour.
- **Verify:** `grep -q SECRET_READ_ALERT_INTERVAL dot_local/bin/executable_secret-read && python3 scripts/test_secret_read.py`
- **Fix:** rétablir l'horodatage d'état par type.
- **Cible:** sprint 1.

## Vocabulaire op_backend
- **Owner:** `.chezmoitemplates/op-backend-default` / `.chezmoitemplates/op-backend`
- **Preconditions:** tout modèle qui a besoin du backend passe par `includeTemplate "op-backend" .`.
- **Postconditions:** valeur ∈ `auto` `connect` `cloud` ; autre valeur ⇒ échec du rendu.
- **Invariants:** mêmes trois valeurs dans les modèles, `.chezmoi.toml.tmpl` et `secret-read`.
- **Verify:** `python3 scripts/test_op_backend.py && for v in auto connect cloud; do grep -qw "$v" dot_local/bin/executable_secret-read || exit 1; done`
- **Fix:** réaligner la liste sur spec §12.2.
- **Cible:** sprint 2.

## La donnée par hôte gagne sur le défaut du profil
- **Owner:** `.chezmoitemplates/op-backend`
- **Preconditions:** `op_backend` posé à l'init (`promptChoiceOnce`, défaut du profil présélectionné) ou édité ensuite dans `~/.config/chezmoi/chezmoi.toml`.
- **Postconditions:** valeur effective = donnée hôte si présente, sinon défaut du profil (bureaux `auto`, sans écran et inconnus `connect`).
- **Invariants:** aucun nom d'hôte codé (« de voyage » ou autre) dans les modèles ; un hôte sans écran peut passer en `auto` + compte de service par sa seule donnée.
- **Verify:** `python3 scripts/test_op_backend.py`
- **Fix:** lire `index . "op_backend"` avant le défaut ; retirer tout cas par nom d'hôte.
- **Cible:** sprint 2.

## Fichiers générés jamais vides ni partiels
- **Owner:** `dot_local/bin/executable_dotfiles-generated-config`
- **Preconditions:** lectures via `secret-read` (codes 0/2/3/4).
- **Postconditions:** tout code ≠ 0, JSON invalide, élément sans étiquette utile ou étiquette en double Infra/Private ⇒ aucun fichier publié, fichiers existants conservés, code 1.
- **Invariants:** `secrets.zsh`, `secrets-personal.zsh`, `agent-alert.conf` ne sont jamais remplacés par un contenu vide ou tronqué.
- **Verify:** `python3 scripts/test_generated_config.py`
- **Fix:** rétablir `ConfigError` avant `publish`.
- **Cible:** sprint 3.

## Fleet lit via secret-read et depuis Infra
- **Owner:** `dot_local/share/fleet/lib/notify.py` (runner) ; `dot_local/share/fleet/fleet.yml` (références)
- **Preconditions:** éléments `Infra/Telegram` et `Infra/Fleet` créés (sprint 0).
- **Postconditions:** `default_op_runner` exécute `secret-read` (sauf faux binaires de test) ; `fleet.yml`, `bootstrap.py`, l'installateur de l'agent ne référencent que `op://Infra/…`.
- **Invariants:** aucune référence `op://Private` dans le code et les tests fleet.
- **Verify:** `grep -q secret-read dot_local/share/fleet/lib/notify.py && grep -q 'op://Infra/Telegram/bot-token' dot_local/share/fleet/fleet.yml && ! grep -q 'op://Private' dot_local/share/fleet/fleet.yml dot_local/share/fleet/lib/bootstrap.py`
- **Fix:** repasser la référence sur `Infra` ; revue de Jérôme pour toute modification de l'installateur (`authorized_keys`).
- **Cible:** sprint 4.

## Contrat Windows
- **Owner:** `dot_local/share/fleet/agent/fleet-agent.ps1`, `dot_local/share/fleet/agent/fleet-bootstrap.ps1`
- **Preconditions:** le jeton Telegram est provisionné à la main dans `TELEGRAM_TOKEN_FILE`.
- **Postconditions:** aucun appel 1Password (`op`, Connect, `OP_*`, `secret-read`) dans les scripts PowerShell.
- **Invariants:** la seule mention `op://` permise est le commentaire `op://Infra/Fleet/public-key-<master>`.
- **Verify:** `uvx pytest -q scripts/test_fleet_windows_contract.py`
- **Fix:** retirer l'appel ; un besoin de lecture sur Windows rouvre spec Q6.
- **Cible:** sprint 4.

## Varonis hors Infra
- **Owner:** dépôt dotfiles
- **Preconditions:** les données employeur (dont `LiveSync-Varonis`) restent dans `Private` ou hors 1Password personnel.
- **Postconditions:** aucune référence `op://Infra/…` ne nomme Varonis ; Connect ne sert jamais une donnée Varonis.
- **Invariants:** décision D7.
- **Verify:** `! git grep -qiE 'op://Infra/[^/]*varonis' -- ':!docs/tasks'`
- **Fix:** remettre l'élément hors `Infra` ; vérifier qu'aucun hôte ne l'a mis en cache.
- **Cible:** passe aujourd'hui ; doit rester vert à chaque sprint.

## Portabilité macOS d'origine
- **Owner:** `dot_local/bin/executable_secret-read`, scripts `run_*` modifiés
- **Preconditions:** Python 3.9, bash 3.2, `stat` BSD.
- **Postconditions:** `secret-read` compile sous 3.9 ; aucune construction bash 4+.
- **Invariants:** `from __future__ import annotations`, pas de `match` ; pas de `declare -A`, `mapfile`, `readarray`, `${x,,}`, `&>>`, `|&`.
- **Verify:** `f=dot_local/bin/executable_secret-read; grep -q 'from __future__ import annotations' $f && ! grep -qE '^[[:space:]]*match ' $f && python3 -c 'import ast,sys; ast.parse(open(sys.argv[1]).read())' $f`
- **Fix:** réécrire la construction fautive.
- **Cible:** sprint 1.

## Fermeture par défaut (fail closed)
- **Owner:** `dot_local/bin/executable_secret-read` ; rendu : `dot_config/secret-read/private_config.tmpl`
- **Preconditions:** le fichier `~/.config/secret-read/config` est rendu par chezmoi sur **tous** les profils Unix (aucune exclusion par `package_profile`), en 0600.
- **Postconditions:** config absente ou illisible ⇒ code 3 `unconfigured`, stdout vide, aucun backend essayé.
- **Invariants:** aucun défaut implicite vers le cloud ou l'application de bureau ; le cloud n'est utilisé que si la config le dit explicitement.
- **Verify:** `python3 scripts/test_secret_read.py && python3 scripts/test_op_backend.py`
- **Fix:** retirer tout défaut de backend du code de chargement ; retirer toute branche qui vide le modèle de config.
- **Cible:** sprints 1 et 2.

## Budgets de délai et lecture groupée
- **Owner:** `dot_local/bin/executable_secret-read` ; appelant : `dot_local/share/fleet/lib/notify.py`
- **Preconditions:** un run fleet pré-lit toutes ses références par un seul `secret-read --batch` (références sur stdin).
- **Postconditions:** Connect ≤ `1 + 2n` requêtes et ≤ `min(20, 3 + 6n)` s (n = éléments distincts) et `op` ≤ 15 s par appel (≤ 35 s au pire ; run fleet n=2 ⇒ 30 s) ; minuteur appelant fleet 40 s ; un run fleet = au plus un appel `secret-read` ; `--batch` rend un résultat par référence (0 tout servi, 4 partiel, 3 rien) et une référence en échec n'empêche pas les autres d'être utilisées.
- **Invariants:** cache des identifiants/valeurs dans l'appel (ou le run) seulement, jamais sur disque ; jamais de référence ni de valeur en argv pour `--batch`.
- **Verify:** `python3 scripts/test_secret_read.py && grep -q 'prefetch_secrets' dot_local/share/fleet/lib/notify.py && uvx pytest -q scripts/test_fleet_report.py`
- **Fix:** rétablir 3 s/requête, `1 + 2n`, `min(20, 3 + 6n)`, 15 s et 40 s et l'appel groupé unique dans `orchestrate.py`.
- **Cible:** sprints 1 et 4.

## Déverrouillage selon la session (machine mixte)
- **Owner:** `dot_local/bin/executable_secret-read` ; shells : `dot_zsh/00-env.zsh.tmpl`, `dot_bash/00-env.bash.tmpl`
- **Preconditions:** `OP_CLOUD_MODE=desktop` ; l'appelant peut être en session graphique, en SSH ou sans terminal.
- **Postconditions:** `gui` ⇒ application 1Password ; `terminal` (SSH ou sans affichage) ⇒ `op` avec `OP_BIOMETRIC_UNLOCK_ENABLED=false` et session `op signin`, sinon code 3 `signin-required` ; `none` (pas de `/dev/tty`) ⇒ `op` jamais lancé, code 3 `no-session`.
- **Invariants:** aucune demande de l'application 1Password n'est déclenchée depuis une session SSH ou sans terminal ; `secret-read` ne lit jamais de mot de passe lui-même ; ce contexte ne change jamais les coffres autorisés.
- **Verify:** `python3 scripts/test_secret_read.py && grep -q OP_BIOMETRIC_UNLOCK_ENABLED dot_local/bin/executable_secret-read dot_zsh/00-env.zsh.tmpl dot_bash/00-env.bash.tmpl`
- **Fix:** rétablir la détection `gui|terminal|none` et le forçage `OP_BIOMETRIC_UNLOCK_ENABLED=false` hors session graphique.
- **Cible:** sprints 1 et 2.
