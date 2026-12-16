#!/usr/bin/env python3
"""agents-update --install-timer installs a thin root launcher, not a full copy.

The system file only execs the user's current script (through /usr/bin/env, the
SELinux-safe pattern of paseo-setup), so a chezmoi update is enough to refresh
what the timer runs. No real systemd/sudo: id, getent and systemctl are fakes.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_paseo_npm_global import TOOLS, UPDATE, stub  # noqa: E402

EXTRA = "install cmp cp rm cut mktemp chmod".split()
OLD_COPY = "#!/usr/bin/env bash\necho old full copy\n"


class Launcher(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentslauncher-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        (self.home / ".local/bin").mkdir(parents=True)
        self.sysbin = self.tmp / "sysbin"
        self.units = self.tmp / "units"
        self.bin = self.tmp / "bin"
        for d in (self.sysbin, self.units, self.bin):
            d.mkdir()
        for t in [x for x in TOOLS if x != "id"] + EXTRA:
            found = shutil.which(t)
            if found and not (self.bin / t).exists():
                os.symlink(found, str(self.bin / t))
        stub(self.bin / "id", '[ "$1" = -u ] && echo 0 || echo tester\n')
        stub(self.bin / "getent", 'echo "$2:x:1000:1000::%s:/bin/bash"\n' % self.home)
        stub(self.bin / "systemctl", "exit 0\n")
        self.target = self.home / ".local/bin/agents-update"
        self.env = {
            "PATH": str(self.bin),
            "HOME": str(self.home),
            "LANG": "C",
            "AGENTS_UPDATE_SYSTEM_BIN": str(self.sysbin),
            "AGENTS_UPDATE_UNIT_DIR": str(self.units),
        }
        self.dest = self.sysbin / "agents-update"

    def install(self, *extra):
        return subprocess.run(
            ["bash", str(UPDATE), "--install-timer", "--user", "tester",
             "--restart-on", "paseo=paseo.service", *extra],
            env=self.env, capture_output=True, text=True, timeout=60,
        )

    def baks(self):
        return sorted(p.name for p in self.sysbin.glob("agents-update.bak-*"))

    def test_launcher_content_and_exec_target(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        text = self.dest.read_text()
        self.assertTrue(text.startswith("#!/bin/sh\n"))
        self.assertIn("t='%s'" % self.target, text)
        self.assertIn('exec /usr/bin/env bash "$t" "$@"', text)
        self.assertIn("exit 126", text)
        self.assertNotIn("stat ", text)  # no path-based owner check, root is refused outright
        self.assertLess(len(text), 500)
        self.assertTrue(os.access(str(self.dest), os.X_OK))

    def test_launcher_runs_the_users_script_with_args(self):
        self.install()
        stub(self.target, 'echo "ran: $*"\n')
        r = subprocess.run([str(self.dest), "--check", "x"], capture_output=True,
                           text=True, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(r.stdout.strip(), "ran: --check x")

    def test_missing_or_not_executable_target_fails_loudly(self):
        self.install()
        r = subprocess.run([str(self.dest)], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin"})
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("missing or not executable", r.stderr)
        self.target.write_text("#!/bin/sh\nexit 0\n")  # not chmod +x
        r = subprocess.run([str(self.dest)], capture_output=True, text=True,
                           env={"PATH": "/usr/bin:/bin"})
        self.assertNotEqual(r.returncode, 0)

    def fake_id(self, uid):
        d = self.tmp / ("fakeid%s" % uid)
        d.mkdir(exist_ok=True)
        stub(d / "id", "echo %s\n" % uid)
        return {"PATH": "%s:/usr/bin:/bin" % d}

    def test_root_is_refused_outright(self):
        self.install()
        stub(self.target, "echo ran\n")
        r = subprocess.run([str(self.dest)], capture_output=True, text=True,
                           env=self.fake_id(0))
        self.assertEqual(r.returncode, 126, r.stdout + r.stderr)
        self.assertIn("must not run as root", r.stderr)
        self.assertNotIn("ran", r.stdout)

    def test_non_root_uid_runs_normally(self):
        self.install()
        stub(self.target, "echo ran\n")
        r = subprocess.run([str(self.dest)], capture_output=True, text=True,
                           env=self.fake_id(1000))
        self.assertEqual(r.stdout.strip(), "ran")

    def test_symlinked_hook_is_not_copied_regular_one_is(self):
        stub(self.target, "exit 0\n")
        secret = self.tmp / "outside"
        secret.write_text("#!/bin/sh\n")
        secret.chmod(0o755)
        os.symlink(str(secret), str(self.home / ".local/bin/obsidian-update"))
        stub(self.home / ".local/bin/livesync-update", "exit 0\n")
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.sysbin / "obsidian-update").exists())
        self.assertTrue((self.sysbin / "livesync-update").is_file())
        self.assertIn("Skipping", r.stdout + r.stderr)
        svc = (self.units / "agents-update.service").read_text()
        self.assertNotIn("obsidian-update", svc)
        self.assertIn("ExecStopPost=-%s/livesync-update" % self.sysbin, svc)

    def test_idempotent_second_run_changes_nothing(self):
        self.install()
        before = self.dest.stat().st_mtime_ns
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("already up to date", r.stdout + r.stderr)
        self.assertEqual(self.dest.stat().st_mtime_ns, before)
        self.assertEqual(self.baks(), [])

    def test_old_full_copy_is_migrated_and_backed_up_once(self):
        self.dest.write_text(OLD_COPY)
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("exec /usr/bin/env bash", self.dest.read_text())
        baks = self.baks()
        self.assertEqual(len(baks), 1)
        self.assertEqual((self.sysbin / baks[0]).read_text(), OLD_COPY)
        self.assertIn(baks[0], r.stdout + r.stderr)

    def test_existing_backup_is_never_overwritten(self):
        self.dest.write_text("#!/bin/sh\necho changed launcher\n")
        out = subprocess.run(["date", "+%F"], capture_output=True, text=True).stdout.strip()
        bak = self.sysbin / ("agents-update.bak-" + out)
        bak.write_text(OLD_COPY)
        self.install()
        self.assertEqual(bak.read_text(), OLD_COPY)
        self.assertIn("exec /usr/bin/env bash", self.dest.read_text())

    def test_unit_fields_unchanged(self):
        self.install("--at", "05:30")
        svc = (self.units / "agents-update.service").read_text()
        self.assertIn("User=tester", svc)
        self.assertIn('Environment="HOME=%s"' % self.home, svc)
        self.assertIn('Environment="AGENTS_UPDATE_RESTART_ON=paseo=paseo.service"', svc)
        self.assertIn("mise/shims:%s/.local/bin" % self.home, svc)
        self.assertIn("ExecStart=%s/agents-update\n" % self.sysbin, svc)
        self.assertIn("TimeoutStartSec=45min", svc)
        timer = (self.units / "agents-update.timer").read_text()
        self.assertIn("OnCalendar=*-*-* 05:30:00", timer)
        self.assertIn("Persistent=true", timer)

    def test_dry_run_shows_launcher_and_writes_nothing(self):
        r = self.install("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("exec /usr/bin/env bash", r.stdout + r.stderr)
        self.assertIn(str(self.target), r.stdout + r.stderr)
        self.assertFalse(self.dest.exists())
        self.assertEqual(list(self.units.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
