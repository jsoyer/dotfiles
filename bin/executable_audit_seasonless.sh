#!/usr/bin/env bash
# Read-only audit: detects series mistakenly imported as movies due to the
# "seasonless episode" bug (E01 without S01) in media_automation.py.
#
# N'ecrit rien, ne deplace rien. A lancer sur n'importe quel hote concerne.
set -uo pipefail

LOG="${1:-$HOME/bin/media_automation.cron.log}"
CONFIG="${2:-$HOME/bin/media_automation/media_automation.toml}"

echo "### Audit: seasonless episode bug"
echo "log    : $LOG"
echo "config : $CONFIG"
echo

if [[ ! -r "$LOG" ]]; then
  echo "!! log illisible — rien a auditer"
  exit 1
fi

# 1. Releases imported as MOVIE even though the name has an episode pattern.
#    Exact signature of the bug: E01/EP01/Episode.01 without SxxExx.
echo "== 1. Suspicious releases (imported as MOVIE with an episode pattern) =="
suspects=$(grep -a -oP "\[IMPORT:MOVIE\] \K[^ ]*" "$LOG" 2>/dev/null \
  | grep -a -viE "S[0-9]{1,2}E[0-9]{1,3}" \
  | grep -a -iE "[._-](E|EP|EPISODE)[._-]?[0-9]{1,3}[._-]" \
  | sed -E 's/[._-](E|EP|EPISODE)[._-]?[0-9]{1,3}([._-].*)?$//I' \
  | sort | uniq -c | sort -rn)

if [[ -z "$suspects" ]]; then
  echo "  aucune — cet hote n'est pas touche."
else
  echo "$suspects" | while read -r count title; do
    echo "  $count episodes : $title"
  done
fi
echo

# 2. Affected destinations, with the repair mapping extracted from the log.
echo "== 2. Mapping de reparation (source -> fichier film actuel) =="
if [[ -z "$suspects" ]]; then
  echo "  n/a"
else
  echo "$suspects" | awk '{ $1=""; sub(/^ /,""); print }' | while read -r title; do
    echo "  --- $title ---"
    grep -a -oP "OK: \K\Q${title}\E[^ ]* -> .*" "$LOG" | tail -40 | sed 's/^/    /'
  done
fi
echo

# 3. Signature complementaire cote disque : dossiers movies/ a versions multiples.
#    A legitimate movie has 2-3 (qualities/editions); the bug produces dozens.
echo "== 3. Dossiers movies/ a versions multiples (>=4 = tres suspect) =="
movies_root=$(grep -a -oP '^\s*movies\s*=\s*"\K[^"]+' "$CONFIG" 2>/dev/null)
if [[ -z "$movies_root" || ! -d "$movies_root" ]]; then
  echo "  movies root not found in config — step skipped"
else
  found=0
  for dir in "$movies_root"/*/; do
    [[ -d "$dir" ]] || continue
    # The bug produces numeric suffixes " (2).mkv", " (3).mkv"...
    # Do not confuse with the "(year)" present in every movie name.
    n=$(find "$dir" -type f -regextype posix-extended \
          -regex '.*/[^/]+\) \([0-9]{1,3}\)\.mkv$' 2>/dev/null | wc -l)
    if (( n >= 2 )); then
      flag=""; (( n >= 4 )) && flag="   <== SUSPECT"
      printf '  %3d versions : %s%s\n' "$n" "$(basename "$dir")" "$flag"
      found=1
    fi
  done
  (( found == 0 )) && echo "  aucun"
fi
echo
echo "### Fin de l'audit (aucune modification effectuee)"
