#!/usr/bin/env python3
"""chezmoi-state-backup: never leaves the age key in clear, and restores."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "dot_local/bin/executable_chezmoi-state-backup"
KEY = "# created: now\n# public key: age1abc\nAGE-SECRET-KEY-1FAKE\n"


class Backup(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.key = self.tmp / "home/.config/chezmoi/key.txt"
        self.key.parent.mkdir(parents=True)
        self.key.write_text(KEY)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.fake("chezmoi", 'echo "$*" >> "$HOME/chezmoi.log"; echo "{}"')
        self.fake("age-keygen", "echo age1abc")
        # "Encryption" is a reversible marker, enough to tell clear from not.
        self.fake("age", '''if [ "$1" = -r ]; then { echo ENCRYPTED; base64; } > "$4"
else tail -n +2 "$4" | base64 -d; fi''')

    def fake(self, name, body):
        p = self.bin / name
        p.write_text("#!/bin/sh\n" + body + "\n")
        p.chmod(0o755)

    def run_script(self, *args):
        env = {"HOME": str(self.tmp / "home"), "PATH": "%s:%s" % (self.bin, os.environ["PATH"])}
        return subprocess.run(["bash", str(SCRIPT), *args], env=env, capture_output=True,
                              text=True, timeout=60)

    def archives(self):
        return sorted((self.tmp / "home/.cache/chezmoi-backups").glob("*"))

    def test_encrypted_and_restored(self):
        r = self.run_script()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        [archive] = self.archives()
        self.assertTrue(archive.name.endswith(".tar.gz.age"))
        self.assertTrue(archive.read_bytes().startswith(b"ENCRYPTED"))
        self.assertEqual(archive.stat().st_mode & 0o077, 0)
        r = self.run_script("--restore", str(archive))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Age key restored", r.stdout)
        self.assertNotIn("reset", (self.tmp / "home/chezmoi.log").read_text())

    def test_no_recipient_writes_nothing(self):
        self.fake("age-keygen", "exit 1")
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertEqual(self.archives(), [])

    def test_failed_encryption_writes_nothing(self):
        self.fake("age", "exit 1")
        self.assertNotEqual(self.run_script().returncode, 0)
        self.assertEqual(self.archives(), [])

    def test_old_clear_archive_is_reported_and_restorable(self):
        old = self.tmp / "old/chezmoi-state-h-1"
        old.mkdir(parents=True)
        (old / "key.txt").write_text(KEY)
        dest = self.tmp / "home/.cache/chezmoi-backups"
        dest.mkdir(parents=True)
        clear = dest / "chezmoi-state-h-1.tar.gz"
        subprocess.run(["tar", "czf", str(clear), "-C", str(old.parent), old.name], check=True)
        self.assertIn("unencrypted", self.run_script().stdout)
        self.key.write_text("other")
        self.assertEqual(self.run_script("--restore", str(clear)).returncode, 0)
        self.assertEqual(self.key.read_text(), KEY)


if __name__ == "__main__":
    unittest.main()
