#!/usr/bin/env python3
"""Guard: the history-purge placeholder must never come back into tracked files.

The purge replaced host names by a literal marker, including inside functional code
(ignore rules, install gates, fixtures). A marker in a tracked file means a name was
lost: host-specific behaviour must be driven by per-machine chezmoi data instead.
Python 3.9 compatible, stdlib only.
"""

import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = (b"redacted" + b"-host")  # lowercase compare; split so this file does not contain it
SELF = "scripts/test_no_redaction_marker.py"


def tracked_files():
    out = subprocess.run(
        ["git", "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True
    ).stdout
    return [n.decode() for n in out.split(b"\0") if n]


class NoRedactionMarker(unittest.TestCase):
    def test_no_tracked_file_contains_the_marker(self):
        offenders = []
        for name in tracked_files():
            if name == SELF:
                continue
            path = ROOT / name
            if not path.is_file() or path.is_symlink():
                continue
            if MARKER in path.read_bytes().lower():
                offenders.append(name)
        self.assertEqual(offenders, [], "redaction marker found in: %s" % offenders)

    def test_tracked_file_names_do_not_contain_the_marker(self):
        self.assertEqual([n for n in tracked_files() if MARKER.decode() in n.lower()], [])


if __name__ == "__main__":
    unittest.main()
