#!/usr/bin/env python3
"""Apply the importer's naming convention to an already-organized series.

The importer now names each incoming file after its title; the inherited
library carries bare codes instead. This tool applies the same rule
retroactively, series by series.

The rule is not rewritten here: it is borrowed from media_automation, the single
source of truth already pinned by its test suite. A copied rule is a rule that
will diverge — the first version of this tool rebuilt the name by hand and lost
the second number of double episodes, turning "S02E01-E02" into "S02E01" and
making an episode disappear from the library.

The tool is idempotent: a compliant file is left as is, so a run can be
resumed or rerun without an intermediate plan. It never renames onto an
existing target, and a title not provided by TMDb keeps the bare code rather
than inventing one.

Without --appliquer, nothing is touched.
"""

import argparse
import json
import re
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import media_automation as ma  # noqa: E402

# Full code, including double-episode range. The trailing guard avoids reading
# "S01E1109" as "S01E110" on long-running series.
CODE = re.compile(r"S(?P<s>\d{2})E(?P<e>\d{2,4})(?:-E(?P<e2>\d{2,4}))?(?!\d)")
VIDEO = (".mkv", ".mp4", ".avi", ".wmv", ".m4v", ".mov")
# Episode-specific artwork suffixes: Emby matches on these, and they must
# follow their episode rather than being treated as plain extensions.
SUFFIXES_ART = ("-thumb.jpg", "-thumb.png", "-poster.jpg", "-landscape.jpg")


def suffixe_de(nom):
    """Return the full file suffix, including episode artwork."""
    for suffixe in SUFFIXES_ART:
        if nom.lower().endswith(suffixe):
            return nom[-len(suffixe) :]
    return Path(nom).suffix


def base_cible(serie, saison, episodes, titre):
    """Base name of an episode, as the importer would build it.

    Route through get_episode_target_name so this tool and the importer cannot
    diverge, then strip the extension: sidecars attach with their own suffix.
    """
    nom = ma.get_episode_target_name(Path("x.mkv"), serie, saison, episodes, titre)
    return nom[: -len(".mkv")]


def titres_de_saison(tv_id, saison, cle, cache):
    if saison in cache:
        return cache[saison]
    url = (
        f"https://api.themoviedb.org/3/tv/{tv_id}/season/{saison}"
        f"?api_key={cle}&language=fr-FR"
    )
    try:
        with urllib.request.urlopen(url, timeout=90) as r:
            cache[saison] = {
                e["episode_number"]: e["name"]
                for e in json.loads(r.read().decode())["episodes"]
            }
    except Exception:
        # Une saison inconnue de TMDb n'est pas fatale : ces episodes garderont
        # leur code nu, et seront comptes comme tels.
        cache[saison] = {}
    return cache[saison]


def main():
    p = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    p.add_argument("dossier", type=Path)
    p.add_argument("--tmdb-id", type=int, required=True)
    p.add_argument("--cle", required=True)
    p.add_argument(
        "--serie", required=True, help="series name to write into filenames"
    )
    p.add_argument(
        "--renommer-dossier",
        metavar="NOUVEAU_NOM",
        help="also rename the series folder before anything else",
    )
    p.add_argument("--appliquer", action="store_true")
    args = p.parse_args()

    print(f"  ===== {'APPLICATION' if args.appliquer else 'SIMULATION'} =====\n")
    dossier = args.dossier

    if args.renommer_dossier:
        cible = dossier.parent / args.renommer_dossier
        if cible == dossier:
            print("  dossier : deja au bon nom")
        elif cible.exists():
            sys.exit(f"  ARRET : {cible.name} existe deja")
        else:
            print(f"  dossier : «{dossier.name}» -> «{cible.name}»")
            if args.appliquer:
                dossier.rename(cible)
                dossier = cible

    cache = {}
    groupes = defaultdict(list)
    for chemin in sorted(dossier.rglob("*")):
        if not chemin.is_file():
            continue
        m = CODE.search(chemin.name)
        if m:
            groupes[m.group(0)].append((chemin, m))

    renommes, deja, sans_titre, conflits = 0, 0, [], []
    for code in sorted(groupes):
        chemins = groupes[code]
        _, m = chemins[0]
        saison = int(m.group("s"))
        episodes = [int(m.group("e"))]
        if m.group("e2"):
            episodes.append(int(m.group("e2")))
        titre = titres_de_saison(args.tmdb_id, saison, args.cle, cache).get(
            episodes[0], ""
        )
        if not titre:
            sans_titre.append(code)
        base = base_cible(args.serie, saison, episodes, titre)

        mouvements = []
        for chemin, _ in chemins:
            cible = chemin.with_name(f"{base}{suffixe_de(chemin.name)}")
            if cible == chemin:
                deja += 1
            elif cible.exists():
                conflits.append((chemin.name, cible.name))
            else:
                mouvements.append((chemin, cible))
        if not mouvements:
            continue
        principal = next(
            (c for c, _ in mouvements if c.suffix.lower() in VIDEO), mouvements[0][0]
        )
        annexes = len(mouvements) - 1
        print(
            f"  {principal.name[:46]:<46} -> {base[:56]}"
            + (f"  (+{annexes} annexe(s))" if annexes else "")
        )
        if args.appliquer:
            for source, destination in mouvements:
                source.rename(destination)
        renommes += 1

    print(f"\n  {renommes} episode(s) renomme(s)")
    print(f"  {deja} fichier(s) deja conforme(s)")
    if sans_titre:
        print(
            f"  {len(sans_titre)} episode(s) sans titre chez TMDb : "
            f"{', '.join(sorted(sans_titre)[:12])}"
        )
    for source, cible in conflits:
        print(f"  CONFLIT : {source} -> {cible} existe deja")
    return 1 if conflits else 0


if __name__ == "__main__":
    sys.exit(main())
