#!/usr/bin/env python3
"""Guard: media_automation scripts stay NAS-only (REDACTED-HOST / REDACTED-HOST).

serie_renommer.py was added after the ignore list and leaked onto Mac Pro.
These checks fail if another bin/ sibling is introduced without the same scope.
"""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IGNORE = ROOT / ".chezmoiignore.tmpl"


def nas_ignore_block():
    ignore = IGNORE.read_text()
    start = ignore.index("media_automation : NAS uniquement")
    return ignore[start : ignore.index("{{ end }}", start)]


def target_for(path: Path) -> str | None:
    if path.name.startswith("executable_"):
        return "bin/" + path.name.removeprefix("executable_")
    if path.name == "test_media_automation.py":
        return "bin/test_media_automation.py"
    if path.name == "media_automation":
        return "bin/media_automation"
    return None


class MediaScriptsStayNasOnly(unittest.TestCase):
    def test_every_bin_script_is_in_the_nas_ignore_list(self):
        block = nas_ignore_block()
        missing = []
        for path in sorted((ROOT / "bin").iterdir()):
            target = target_for(path)
            if target and target not in block:
                missing.append(target)
        self.assertEqual(missing, [], f"NAS ignore missing: {missing}")

    def test_future_bin_siblings_are_covered_by_glob(self):
        self.assertIn("bin/**", nas_ignore_block())

    def test_chezmoiremove_does_not_prompt_for_nas_scripts(self):
        remove = (ROOT / ".chezmoiremove.tmpl").read_text()
        self.assertNotIn("bin/serie_renommer.py", remove)


if __name__ == "__main__":
    unittest.main()
