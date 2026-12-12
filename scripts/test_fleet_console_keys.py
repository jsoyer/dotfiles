#!/usr/bin/env python3
"""Console keys: additive, master-only authorized_keys entries. Temp HOME, stdlib only, Python 3.9."""

import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dot_local/share/fleet/lib"))

import console_keys as ck  # noqa: E402

BLOB = "AAAAC3NzaC1lZDI1NTE5AAAAIBCXp5pBdHoxVQNS0T2gyOT7N4swsTpCTpBdZhaCj3Qk"
BLOB2 = "AAAAC3NzaC1lZDI1NTE5AAAAIOtherOtherOtherOtherOtherOtherOtherOtherOth"
YML = """masters: [alpha]
hosts:
  alpha:
    tailnet_name: alpha
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: j
"""
FLEET_LINE = 'restrict,command="/usr/local/libexec/fleet-agent" ssh-ed25519 AAAAfleet fleet-master-alpha'
USER_LINE = "ssh-ed25519 AAAAuser jerome@laptop"


class ConsoleKeys(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        (d / "fleet.yml").write_text(YML)
        (d / "keys").write_text("# c\nws ssh-ed25519 %s\n" % BLOB)
        self.ak = d / "home" / ".ssh" / "authorized_keys"
        self.env = {"FLEET_YML": str(d / "fleet.yml"), "FLEET_CONSOLE_KEYS": str(d / "keys"),
                    "FLEET_AUTHORIZED_KEYS": str(self.ak), "FLEET_HOSTNAME": "alpha.example"}

    def go(self, **over):
        err = io.StringIO()
        rc = ck.main(dict(self.env, **over), err)
        return rc, err.getvalue()

    def test_exact_entry_format(self):
        self.assertEqual(ck.entry("ws", BLOB),
                         'from="100.64.0.0/10,fd7a:115c:a1e0::/48",no-agent-forwarding,no-X11-forwarding,'
                         'no-port-forwarding ssh-ed25519 %s fleet-console ws' % BLOB)

    def test_adds_without_touching_others_and_is_idempotent(self):
        self.ak.parent.mkdir(parents=True)
        self.ak.write_text(FLEET_LINE + "\n" + USER_LINE + "\n")
        self.assertEqual(self.go()[0], 0)
        lines = self.ak.read_text().splitlines()
        self.assertEqual(lines[:2], [FLEET_LINE, USER_LINE])
        self.assertEqual(lines[2], ck.entry("ws", BLOB))
        self.assertEqual(len(lines), 3)
        self.assertEqual(stat.S_IMODE(self.ak.stat().st_mode), 0o600)
        before = self.ak.read_text()
        self.go()
        self.assertEqual(self.ak.read_text(), before)

    def test_renamed_alias_with_same_key_adds_no_duplicate_line(self):
        self.ak.parent.mkdir(parents=True)
        old = ck.entry("old-alias", BLOB) + "\n"
        self.ak.write_text(old)
        self.go()
        self.assertEqual(self.ak.read_text(), old)

    def test_creates_missing_file(self):
        self.go()
        self.assertEqual(self.ak.read_text(), ck.entry("ws", BLOB) + "\n")

    def test_not_a_master_is_noop(self):
        self.assertEqual(self.go(FLEET_HOSTNAME="not-a-master")[0], 0)
        self.assertFalse(self.ak.exists())

    def test_existing_same_key_untouched(self):
        self.ak.parent.mkdir(parents=True)
        self.ak.write_text("ssh-ed25519 %s mine\n" % BLOB)
        self.go()
        self.assertEqual(self.ak.read_text(), "ssh-ed25519 %s mine\n" % BLOB)

    def test_rotation_replaces_only_same_alias(self):
        self.ak.parent.mkdir(parents=True)
        self.ak.write_text(ck.entry("ws", BLOB2) + "\n" + ck.entry("other", BLOB2) + "\n" + USER_LINE + "\n")
        self.go()
        text = self.ak.read_text()
        self.assertIn(ck.entry("ws", BLOB), text)
        self.assertNotIn(ck.entry("ws", BLOB2), text)
        self.assertIn(ck.entry("other", BLOB2), text)
        self.assertIn(USER_LINE, text)

    def test_symlink_target_written_link_kept(self):
        self.ak.parent.mkdir(parents=True)
        target = Path(self.tmp.name) / "real_ak"
        target.write_text(USER_LINE + "\n")
        self.ak.symlink_to(target)
        self.go()
        self.assertTrue(self.ak.is_symlink())
        self.assertIn(ck.entry("ws", BLOB), target.read_text())

    def test_malformed_lines_skipped_and_never_fails(self):
        Path(self.env["FLEET_CONSOLE_KEYS"]).write_text("ws ssh-rsa AAAA\nbad line here now\n")
        rc, err = self.go()
        self.assertEqual(rc, 0)
        self.assertIn("ignored", err)
        self.assertFalse(self.ak.exists())

    def test_missing_files_exit_zero(self):
        rc, err = self.go(FLEET_YML="/nonexistent/fleet.yml")
        self.assertEqual(rc, 0)
        self.assertIn("skipped", err)

    def test_shipped_keys_file_parses(self):
        keys, warns = ck.parse_keys((ROOT / "dot_local/share/fleet/console-keys").read_text())
        self.assertEqual(warns, [])
        self.assertIn("pve-console", [a for a, _ in keys])


if __name__ == "__main__":
    unittest.main()
