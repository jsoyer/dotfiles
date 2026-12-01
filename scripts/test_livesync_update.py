#!/usr/bin/env python3
"""livesync-update: hardware guard, receiver mode, tag choice, agents-update/agent-host-setup wiring."""

import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_livesync-update"
TEXT = SCRIPT.read_text()
UPDATE = (ROOT / "dot_local/bin/executable_agents-update").read_text()
HOST = (ROOT / "dot_local/bin/executable_agent-host-setup").read_text()
IGNORE = (ROOT / ".chezmoiignore.tmpl").read_text()

GIT = """#!/bin/sh
# fake `git ls-remote --tags --refs <repo>`
printf 'x\\trefs/tags/1.0.9-cli\\nx\\trefs/tags/1.0.53\\nx\\trefs/tags/1.0.53-cli\\n'
printf 'x\\trefs/tags/1.0.54-rc1-cli\\nx\\trefs/tags/1.0.36-patch1-cli\\n'
"""


class LivesyncUpdate(unittest.TestCase):
    def run_script(self, *args, mem_kb=8_000_000, env_extra=None):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            tools = home / "tools"
            tools.mkdir()
            (tools / "git").write_text(GIT)
            (tools / "git").chmod(0o755)
            meminfo = home / "meminfo"
            meminfo.write_text(f"MemTotal:       {mem_kb} kB\n")
            env = {"HOME": str(home), "PATH": f"{tools}:/usr/bin:/bin",
                   "LIVESYNC_MEMINFO": str(meminfo), **(env_extra or {})}
            return subprocess.run(["bash", str(SCRIPT), *args], env=env,
                                  capture_output=True, text=True, check=False)

    def test_parses(self):
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)

    def test_check_picks_latest_stable_cli_tag(self):
        r = self.run_script("--check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("installed: none, latest: 1.0.53-cli", r.stdout)

    def test_low_ram_is_skipped(self):  # Pi Zero 2 W: 512 MiB
        r = self.run_script(mem_kb=500_000)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("skipped", r.stdout)
        self.assertNotIn("latest:", r.stdout)

    def test_receiver_never_builds(self):
        r = self.run_script(env_extra={"LIVESYNC_BUILD": "0"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("receiver host", r.stdout)
        self.assertNotIn("building", r.stdout)

    def test_unknown_option(self):
        self.assertNotEqual(self.run_script("--bogus").returncode, 0)

    def test_build_like_upstream_without_service(self):
        self.assertIn("npm install --omit=dev", TEXT)
        self.assertIn('node "$STAGE/dist/index.cjs" --help', TEXT)
        self.assertNotIn("systemctl", TEXT)

    def test_push_is_low_priority_and_smoke_tested(self):
        self.assertIn("--bwlimit=4000", TEXT)
        self.assertIn("ionice -c3 nice -n19 rsync", TEXT)
        self.assertIn('node "$L.push/dist/index.cjs" --help', TEXT)


class Wiring(unittest.TestCase):
    def test_agents_update_installs_and_runs_both_hooks(self):
        self.assertIn("for hook in obsidian-update livesync-update; do", UPDATE)
        self.assertIn('post+="ExecStopPost=-/usr/local/bin/${hook}"', UPDATE)

    def test_agent_host_setup_step_9(self):
        self.assertIn("# --- 9. Self-hosted LiveSync CLI", HOST)
        self.assertIn('"$HOME/.local/bin/livesync-update"', HOST)

    def test_linux_only(self):
        self.assertIn(".local/bin/livesync-update", IGNORE)


if __name__ == "__main__":
    unittest.main()
