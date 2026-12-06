# Migration des machines vers les couches de paquets

Runbook de la migration `legacy` vers `base` + usage + machine, hôte par hôte : un
canari (vague 0), puis des vagues, avec vérification après chaque fusion et retour
arrière possible. Le modèle de couches est décrit dans `docs/PACKAGE_LAYERS.md`.

Règle d'or : **la migration est toujours lancée à la main, sur l'hôte lui-même**. Aucun
script chezmoi, aucun agent fleet, aucun outil de ce dépôt ne lance `package-plan ...
migrate`. Les blocs de commandes qui écrivent (`--write`) portent le commentaire
`# manuel sur l'hôte` en première ligne.

Conventions : `<hôte>` est le nom court de la machine, `<usage>` l'un de `base`,
`personal`, `professional`, `server`, `<hors dépôt>` un dossier hors du dépôt (par
exemple sous `~/.local/state/package-rollout/`). Les tables `hosts.tsv` et
`manifests.tsv` viennent du checkout des notes privées, jamais du dépôt public : elles
sont passées en `--table-dir <hors dépôt>/rollout`. Les commandes
`python3 scripts/package_rollout.py ...` se lancent depuis la source chezmoi
(`cd "$(chezmoi source-path)"`). Les captures (`avant.json`,
`après.json`) contiennent des listes de paquets : elles ne sont jamais commitées.

## 1. Prérequis

- [ ] **G3 franchie** : tables `hosts.tsv` et `manifests.tsv` du dossier `rollout/` du
      PRD relues et validées par Jérôme, puis
      `python3 scripts/package_rollout.py check --table-dir <hors dépôt>/rollout --require-validated`
      (`check --require-validated`) sort en 0.
- [ ] L'usage de l'hôte vient de `hosts.tsv` (colonne `proposed_usage`, ligne
      `validated=yes`). Contrôle des fichiers attendus :
      `python3 scripts/package_rollout.py expect --host <hôte> --table-dir <hors dépôt>/rollout`.
- [ ] L'hôte est à jour sur `main` : `chezmoi git -- switch main` puis `chezmoi update`,
      arbre propre (`chezmoi git -- status`).
- [ ] Un hôte du parc fleet ne passe en `base` qu'avec la note `base-ok` dans
      `hosts.tsv` : `base` désactive de nombreux scripts (agent fleet, 1Password,
      nettoyages ; `.chezmoiignore.tmpl`, `.chezmoiexternal.toml.tmpl`).
- [ ] Rapports du parc à jour : `fleet packages` (état de départ, voir section 5).

## 2. Flux git d'une vague

- Une branche par vague, `pkg/rollout-wave-<N>` (le canari est la vague 0), créée dans
  la source chezmoi de chaque hôte de la vague.
- `chezmoi git -- pull --rebase` avant chaque commit ; jamais de force-push ; jamais de
  déplacement d'un tag déjà poussé.
- Une pull request par vague ; seul Jérôme fusionne sur `main` ; jamais de push direct
  sur `main`.
- Après la fusion, chaque hôte revient sur `main` :
  `chezmoi git -- switch main && chezmoi update`.
- Les messages de commit et les PR ne contiennent aucun nom de domaine tailnet.

## 3. Canari (vague 0)

Un seul hôte, choisi par Jérôme, de préférence un serveur Linux accessible. Zéro perte
de paquet installé tolérée.

Sur l'hôte, préparation (aucune écriture dans le dépôt) :

```bash
chezmoi git -- fetch origin
# la branche existe déjà sur origin (2e hôte de la vague ou suivant) :
chezmoi git -- switch pkg/rollout-wave-0
chezmoi git -- pull --rebase origin pkg/rollout-wave-0
# sinon (premier hôte de la vague) :
chezmoi git -- switch -c pkg/rollout-wave-0
package-plan report --json --installed > <hors dépôt>/avant.json
package-plan migrate --to <usage>
```

L'aperçu de `migrate --to <usage>` (sans `--write`) est relu en entier : manifestes
réécrits, intention déclarée préservée, nouvelle base et nouvel usage soustraits.

Migration réelle, étape manuelle sur l'hôte, après relecture de l'aperçu :

```bash
# manuel sur l'hôte
package-plan migrate --to <usage> --write --register
```

`--write` sauvegarde dans `<config chezmoi>/package-layer-backups/<stamp>/` (avec
`migration.json`), met à jour `package_profile` local et réécrit les manifestes hôte ;
`--register` inscrit l'hôte dans `dot_private/package-machines.json` dans la même
exécution. `migrate` ne commit pas.

Application et contrôle :

```bash
chezmoi apply
exec $SHELL
package-plan preview
package-plan report --json --installed > <hors dépôt>/après.json
python3 scripts/package_rollout.py diff-installed <hors dépôt>/avant.json <hors dépôt>/après.json
```

`diff-installed` sort en 0 s'il n'y a que des ajouts ; en 1 il liste chaque identité
perdue (`gestionnaire: identité`). Sur le canari, toute perte arrête la vague : retour
arrière (section 7), analyse, puis nouvelle tentative.

Commit et PR (seulement les fichiers listés par `migrate`) :

```bash
chezmoi git -- add <fichiers listés par migrate>
chezmoi git -- pull --rebase
chezmoi git -- commit -m "chore(packages): migrate <hôte> to <usage>"
chezmoi git -- push -u origin pkg/rollout-wave-0
```

Ouvrir la PR (une par vague) ; Jérôme la fusionne.

### Après la fusion : G4

- [ ] Sur l'hôte : `chezmoi git -- switch main && chezmoi update`.
- [ ] Nouveau rapport : `fleet packages` (ou `package-plan report --json` collé et
      ingéré par `package_rollout.py ingest`).
- [ ] `python3 scripts/package_rollout.py verify --reports <rapports> --table-dir <hors dépôt>/rollout`
      affiche `OK <hôte>` pour le canari.
- [ ] **G4** : canari migré sans perte de paquet installé (sortie de `verify` et résultat
      de `diff-installed` consignés avec leur date dans `progress.json`).

## 4. Vagues suivantes

Même flux que le canari (branche `pkg/rollout-wave-<N>`, `chezmoi git -- pull --rebase`
avant chaque commit, une PR par vague, aperçu relu, `diff-installed` par hôte).

Sur chaque hôte de la vague, la branche est d'abord récupérée, puis créée ou rejointe :

```bash
chezmoi git -- fetch origin
# la branche existe sur origin :
chezmoi git -- switch pkg/rollout-wave-<N>
chezmoi git -- pull --rebase origin pkg/rollout-wave-<N>
# sinon (premier hôte de la vague) :
chezmoi git -- switch -c pkg/rollout-wave-<N>
```

Proposition d'ordre :

1. **Vague 1** : serveurs Linux, Raspberry Pi, OMV.
2. **Vague 2** : Macs ; M4, M6 et MacBook Pro 14 à la main, hôte par hôte.
3. **Vague 3** : machines Windows.
4. **Vague 4** : `jsoyer-macOS`, **à la main**, hors fleet et hors alerte : aucun
   `fleet packages`, aucun envoi d'alerte ; rapport collé (`package-plan report --json`)
   puis `ingest`, comme pour tout hôte sans agent.

Un hôte sans agent (Mac, Windows) fournit son rapport par collage ou Taildrop ; le
`verify` de fin de vague exige le rapport de chaque hôte de la vague.

## 5. Comparaison du parc

- Avant la vague : `fleet packages` et conservation de l'`installed_count` par
  gestionnaire et par hôte.
- Après la vague (et après retour sur `main`) : même commande, comparaison.
- Toute baisse d'`installed_count` d'un gestionnaire : `diff-installed` sur l'hôte,
  puis chaque identité perdue est consignée dans
  `~/.local/state/package-rollout/losses.tsv` (hors dépôt), une ligne par perte, colonnes
  `hostname manager identity cause validated`, et validée par Jérôme avant G5.
- Zéro perte tolérée sur le canari.

## 6. G5 : fin du déploiement

- [ ] Tous les hôtes à migrer de `hosts.tsv` (`source` = `fleet` ou `manual`,
      `proposed_usage` différent de `exclude`) sont enregistrés, non `legacy`, revenus
      sur `main`.
- [ ] `python3 scripts/package_rollout.py verify --reports <rapports> --table-dir <hors dépôt>/rollout`
      affiche uniquement des lignes `OK` (sortie 0). `verify` signale aussi
      `unregistered-report` pour tout rapport d'un hôte non enregistré dont l'usage
      n'est pas `exclude`.
- [ ] Les pertes consignées dans `losses.tsv` sont toutes validées.
- [ ] **G5** consignée avec preuves datées dans `progress.json`.

Codes de `verify` : `not-validated`, `missing-report`, `legacy`, `profile-mismatch`,
`unregistered-report`, `wrong-branch`, `files-differ`, `expect-failed` (les fichiers
attendus ne se calculent pas ; le détail est sur la sortie d'erreur).

## 7. Retour arrière d'un hôte

1. Dans `<config chezmoi>/package-layer-backups/<stamp>/`, lire `migration.json`.
2. Restaurer chaque fichier sauvegardé à son emplacement d'origine ; les fichiers
   absents avant la migration sont supprimés.
3. Retirer l'entrée de l'hôte de `dot_private/package-machines.json` dans la PR de la
   vague.
4. `chezmoi apply`, puis ouvrir un nouveau shell (`exec $SHELL`).
5. Contrôler : `package-plan preview` et un nouveau `report` (profil `legacy` rétabli).

Si la PR de la vague est déjà fusionnée : ne jamais revert directement sur `main` ni
forcer un push. Créer une nouvelle branche `pkg/rollback-<hôte>` depuis `main`
(`chezmoi git -- switch -c pkg/rollback-<hôte>`), y restaurer les fichiers et retirer
l'entrée de l'hôte de `dot_private/package-machines.json`, puis ouvrir une nouvelle PR
que Jérôme fusionne.

## 8. Interdits

- Lancer une migration depuis un script chezmoi ou depuis l'agent fleet.
- Migrer un hôte du parc vers `base` sans note `base-ok` validée.
- Pousser directement sur `main`, forcer un push, déplacer un tag déjà poussé.
- Écrire un nom de domaine tailnet, une adresse du réseau privé, un identifiant de
  discussion ou un nom d'utilisateur SSH dans un commit, une PR, une table ou ce
  runbook.
- Commiter une capture `--installed` (elles restent hors dépôt).
