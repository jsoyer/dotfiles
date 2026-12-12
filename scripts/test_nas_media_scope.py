#!/usr/bin/env python3
"""Guard: media_automation scripts stay NAS-only (per-machine `media_automation` flag).

serie_renommer.py was added after the ignore list and leaked onto Mac Pro.
These checks fail if another bin/ sibling is introduced without the same scope.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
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

    def test_scope_is_the_per_machine_flag_not_hostnames(self):
        block = nas_ignore_block()
        self.assertIn('index . "media_automation"', block)
        self.assertNotIn(".chezmoi.hostname", block)

    @unittest.skipUnless(shutil.which("chezmoi"), "chezmoi not installed")
    def test_flag_controls_the_rendered_ignore_list(self):
        for flag, ignored in ((None, True), (False, True), (True, False)):
            with self.subTest(flag=flag), tempfile.TemporaryDirectory() as tmp:
                cfg = Path(tmp) / "c.toml"
                cfg.write_text("", encoding="utf-8")
                pre = "" if flag is None else '{{- $_ := set . "media_automation" %s -}}' % str(flag).lower()
                out = subprocess.run(
                    ["chezmoi", "--config", str(cfg), "--source", str(ROOT), "execute-template"],
                    input=pre + nas_ignore_block() + "{{ end }}",
                    capture_output=True, text=True, timeout=30, check=True,
                ).stdout
                self.assertEqual("bin/media_automation.py" in out, ignored)

    def test_chezmoiremove_does_not_prompt_for_nas_scripts(self):
        remove = (ROOT / ".chezmoiremove.tmpl").read_text()
        self.assertNotIn("bin/serie_renommer.py", remove)


if __name__ == "__main__":
    unittest.main()
