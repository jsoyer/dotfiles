#!/usr/bin/env python3
"""Behaviour tests for dot_local/bin/executable_nuke.tmpl (stdlib only).

The template is rendered for a profile (only `eq .machine_profile "mac-pro"`
blocks), then run in a sandbox HOME with stubbed chezmoi/brew/sudo/snap/curl/
sleep so nothing outside the sandbox is touched.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "dot_local/bin/executable_nuke.tmpl"
PRESERVED = (
    "Desktop",
    "Documents",
    "Downloads",
    "Pictures",
    "Music",
    "Videos",
    "Public",
    "Templates",
    "Library",
    "Applications",
)
BLOCK = re.compile(
    r'\{\{- if eq \.machine_profile "mac-pro" \}\}(.*?)'
    r"(?:\{\{- else \}\}(.*?))?\{\{- end \}\}",
    re.S,
)


def render(profile):
    text = BLOCK.sub(
        lambda m: m.group(1) if profile == "mac-pro" else (m.group(2) or ""),
        TEMPLATE.read_text(),
    )
    assert "{{" not in text, "unrendered template directive left"
    return text


class Nuke(unittest.TestCase):
    def run_nuke(self, profile, answer="NUKE\n", admin=True):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        home, stubs = tmp / "home", tmp / "stubs"
        stubs.mkdir()
        for name in ("chezmoi", "brew", "sudo", "snap", "curl", "sleep"):
            s = stubs / name
            s.write_text(f'#!/bin/sh\necho "{name} $*" >> "{tmp}/calls"\nexit 0\n')
            s.chmod(0o755)
        if not admin:
            # Non-admin Mac: `sudo -n` fails at once; an interactive sudo would
            # wait for a password that can never work (simulated as a hang).
            (stubs / "sudo").write_text(
                f'#!/bin/sh\necho "sudo $*" >> "{tmp}/calls"\n'
                'case "$1" in -n) exit 1 ;; esac\nexec /bin/sleep 300\n'
            )
            (stubs / "brew").write_text(
                f'#!/bin/sh\necho "brew $*" >> "{tmp}/calls"\n'
                'case "$1" in --prefix) echo /nonexistent/homebrew ;; esac\nexit 0\n'
            )
        self.calls = tmp / "calls"
        for d in PRESERVED:
            (home / d).mkdir(parents=True)
            (home / d / "keep.txt").write_text("x")
        for rel in (
            ".zshrc",
            ".config/chezmoi/chezmoi.toml",
            ".ssh/id_ed25519",
            ".claude/settings.json",
            ".cache/x",
            "..weird",
            "projects/a.txt",
        ):
            (home / rel).parent.mkdir(parents=True, exist_ok=True)
            (home / rel).write_text("x")
        (home / "dangling").symlink_to(tmp / "nowhere")
        script = tmp / "nuke"
        script.write_text(render(profile))
        r = subprocess.run(
            ["bash", str(script)],
            input=answer,
            text=True,
            capture_output=True,
            timeout=30,
            env={"HOME": str(home), "PATH": f"{stubs}:/usr/bin:/bin"},
        )
        return r, home

    def test_preserves_user_dirs_and_wipes_everything_else(self):
        r, home = self.run_nuke("mac-personal")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(os.listdir(home)), sorted(PRESERVED))
        for d in PRESERVED:
            self.assertTrue((home / d / "keep.txt").exists(), d)

    def test_mac_pro_empties_documents_downloads_and_applications_only(self):
        r, home = self.run_nuke("mac-pro")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sorted(os.listdir(home)), sorted(PRESERVED))
        for d in PRESERVED:
            emptied = d in ("Documents", "Downloads", "Applications")
            self.assertEqual((home / d / "keep.txt").exists(), not emptied, d)
        self.assertIn(
            "EVERYTHING inside ~/Documents, ~/Downloads and ~/Applications", r.stdout
        )

    def test_other_profiles_keep_applications(self):
        r, home = self.run_nuke("mac-personal")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue((home / "Applications/keep.txt").exists())

    def test_non_admin_mac_never_waits_for_a_sudo_password(self):
        r, home = self.run_nuke("mac-pro", admin=False)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self.calls.read_text() if self.calls.exists() else ""
        for line in calls.splitlines():
            if line.startswith("sudo "):
                self.assertTrue(line.startswith("sudo -n "), line)
        self.assertNotIn("curl ", calls)  # no uninstall.sh that would need admin
        self.assertIn("needs admin rights", r.stdout + r.stderr)
        self.assertEqual(sorted(os.listdir(home)), sorted(PRESERVED))

    def test_wrong_confirmation_touches_nothing(self):
        r, home = self.run_nuke("mac-pro", answer="nuke\n")
        self.assertEqual(r.returncode, 1)
        self.assertTrue((home / ".zshrc").exists())
        self.assertTrue((home / "Documents/keep.txt").exists())


if __name__ == "__main__":
    unittest.main()
