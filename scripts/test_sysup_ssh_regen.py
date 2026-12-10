#!/usr/bin/env python3
"""sysup and chezmoi-autoupdate invoke `dotfiles-generated-config ssh --if-changed` as the user."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYSUP = ROOT / "dot_local/bin/executable_sysup"
AUTOUPDATE = ROOT / "dot_local/bin/executable_chezmoi-autoupdate"
SUDOERS = ROOT / ".chezmoiscripts/03-configure/run_always_install-sudoers-sysup.sh.tmpl"


class SysupAndAutoupdateSshRegenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ssh-regen-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.calls = self.tmp / "calls.log"

    def _stub(self, name: str, body: str) -> None:
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body)
        p.chmod(0o755)

    def _calls(self) -> list[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def _run_sysup(self, ostype: str, profile: str = "debian") -> subprocess.CompletedProcess:
        for name in ("sudo", "apt-get", "brew", "breww", "flatpak", "mas", "mise", "herdr"):
            if not (self.bin / name).exists():
                self._stub(name, f'echo "{name} $*" >> "$CALLS_LOG"\nexit 0\n')
        body = SYSUP.read_text().rsplit('\nsysup "$@"', 1)[0]
        body += (
            f'\nOSTYPE={ostype}\n'
            'update-omz() { :; }\n'
            'update-ai() { :; }\n'
            '_update_mise_if_present() { return 0; }\n'
            '_update_herdr_if_present() { :; }\n'
            'sysup\nexit "$_sysup_rc"\n'
        )
        if ostype == "darwin":
            body = 'uname() { echo Darwin; }\n' + body
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "MACHINE_PROFILE": profile,
            "SYSUP_NO_OS_CHECK": "1",
            "CALLS_LOG": str(self.calls),
        }
        return subprocess.run(["bash", "-c", body], env=env, capture_output=True, text=True, timeout=15)

    def test_sysup_linux_calls_ssh_if_changed_without_sudo(self):
        self._stub(
            "dotfiles-generated-config",
            'echo "dotfiles-generated-config $*" >> "$CALLS_LOG"\n'
            'exit "${STUB_SSH_RC:-0}"\n',
        )
        r = self._run_sysup("linux-gnu", "debian")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self._calls()
        self.assertIn("dotfiles-generated-config ssh --if-changed", calls)
        self.assertFalse(any("sudo" in c and "dotfiles-generated-config" in c for c in calls), calls)

    def test_sysup_darwin_calls_ssh_if_changed_without_sudo(self):
        self._stub(
            "dotfiles-generated-config",
            'echo "dotfiles-generated-config $*" >> "$CALLS_LOG"\nexit 0\n',
        )
        r = self._run_sysup("darwin", "mac-personal")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self._calls()
        self.assertIn("dotfiles-generated-config ssh --if-changed", calls)
        self.assertFalse(any("sudo" in c and "dotfiles-generated-config" in c for c in calls), calls)

    def test_sysup_warns_without_failing_if_ssh_regen_errors(self):
        self._stub(
            "dotfiles-generated-config",
            'echo "dotfiles-generated-config $*" >> "$CALLS_LOG"\n'
            'echo "Warning: bad SSH syntax" >&2\n'
            "exit 1\n",
        )
        r = self._run_sysup("linux-gnu", "debian")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("SSH", r.stderr)

    def test_autoupdate_phase_b_calls_ssh_if_changed_after_apply(self):
        src = self.home / ".local/share/chezmoi"
        (src / ".git").mkdir(parents=True)
        self._stub(
            "git",
            'echo "git $*" >> "$CALLS_LOG"\n'
            'case "$*" in *rev-parse*) echo deadbeef;; esac\n'
            "exit 0\n",
        )
        self._stub("chezmoi", 'echo "chezmoi $*" >> "$CALLS_LOG"\nexit 0\n')
        self._stub(
            "dotfiles-generated-config",
            'echo "dotfiles-generated-config $*" >> "$CALLS_LOG"\nexit 0\n',
        )
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "CALLS_LOG": str(self.calls),
        }
        r = subprocess.run(["bash", str(AUTOUPDATE)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self._calls()
        apply_idx = next(i for i, c in enumerate(calls) if c.startswith("chezmoi apply"))
        ssh_idx = calls.index("dotfiles-generated-config ssh --if-changed")
        self.assertGreater(ssh_idx, apply_idx)

    def test_autoupdate_skips_ssh_regen_when_pull_non_ff_fails(self):
        src = self.home / ".local/share/chezmoi"
        (src / ".git").mkdir(parents=True)
        self._stub(
            "git",
            'echo "git $*" >> "$CALLS_LOG"\n'
            'case "$*" in *pull*) echo "fatal: Not possible to fast-forward" >&2; exit 128;; esac\n'
            'case "$*" in *rev-parse*) echo deadbeef;; esac\n'
            "exit 0\n",
        )
        self._stub("chezmoi", 'echo "chezmoi $*" >> "$CALLS_LOG"\nexit 0\n')
        self._stub(
            "dotfiles-generated-config",
            'echo "dotfiles-generated-config $*" >> "$CALLS_LOG"\nexit 0\n',
        )
        self._stub(
            "agent-alert",
            'echo "agent-alert $*" >> "$CALLS_LOG"\n'
            'echo "alert result=ok backend=telegram reason=-" >&2\nexit 0\n',
        )
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "CALLS_LOG": str(self.calls),
        }
        r = subprocess.run(["bash", str(AUTOUPDATE)], env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(r.returncode, 0)
        calls = self._calls()
        self.assertNotIn("dotfiles-generated-config ssh --if-changed", calls)
        self.assertFalse(any(c.startswith("chezmoi apply") for c in calls), calls)
        self.assertTrue(any(c.startswith("agent-alert ") for c in calls), calls)

    def test_sudoers_sysup_unchanged_no_generated_config(self):
        self.assertNotIn("dotfiles-generated-config", SUDOERS.read_text())


if __name__ == "__main__":
    unittest.main()
