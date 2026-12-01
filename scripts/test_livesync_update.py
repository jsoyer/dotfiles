#!/usr/bin/env python3
"""livesync-update: hardware guard, receiver mode, tag choice, agents-update/agent-host-setup wiring."""

import os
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

    def test_push_is_low_priority_and_activated_by_the_receiver(self):
        self.assertIn("--bwlimit=4000", TEXT)
        self.assertIn("ionice -c3 nice -n19 rsync", TEXT)
        self.assertIn("--copy-dest=../livesync-cli/", TEXT)  # slow lines: delta only
        self.assertIn("--activate-pushed '${tag}'", TEXT)


STUB_NODE_OK = "#!/bin/sh\nexit 0\n"
STUB_NODE_KO = "#!/bin/sh\nexit 1\n"


class Activation(unittest.TestCase):
    """Receiver side of a push (--activate-pushed) and the symlink switch."""

    def setup_home(self, tmp, node):
        home = Path(tmp)
        tools = home / "tools"
        tools.mkdir()
        (tools / "node").write_text(node)
        (tools / "node").chmod(0o755)
        lib = home / ".local/lib"
        old = lib / "livesync-cli"  # pre-symlink layout: a real directory
        (old / "dist").mkdir(parents=True)
        (old / "dist/index.cjs").write_text("old")
        (old / ".version").write_text("1.0.52-cli\n")
        pushed = lib / "livesync-cli-1.0.53-cli.push"
        (pushed / "dist").mkdir(parents=True)
        (pushed / "dist/index.cjs").write_text("new")
        (pushed / ".version").write_text("1.0.53-cli\n")
        meminfo = home / "meminfo"
        meminfo.write_text("MemTotal: 8000000 kB\n")
        env = {"HOME": str(home), "PATH": f"{tools}:/usr/bin:/bin", "LIVESYNC_MEMINFO": str(meminfo)}
        return home, lib, env

    def test_pushed_bundle_activated_atomically(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, lib, env = self.setup_home(tmp, STUB_NODE_OK)
            r = subprocess.run(["bash", str(SCRIPT), "--activate-pushed", "1.0.53-cli"],
                               env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            link = lib / "livesync-cli"
            self.assertTrue(link.is_symlink())
            self.assertEqual(os.readlink(link), "livesync-cli-1.0.53-cli")
            self.assertEqual((link / "dist/index.cjs").read_text(), "new")
            self.assertEqual(sorted(p.name for p in lib.iterdir()), ["livesync-cli", "livesync-cli-1.0.53-cli"])
            self.assertIn("livesync-cli/dist/index.cjs", (home / ".local/bin/livesync-cli").read_text())

    def test_broken_push_keeps_the_active_bundle(self):  # interrupted/corrupt promotion
        with tempfile.TemporaryDirectory() as tmp:
            _, lib, env = self.setup_home(tmp, STUB_NODE_KO)
            r = subprocess.run(["bash", str(SCRIPT), "--activate-pushed", "1.0.53-cli"],
                               env=env, capture_output=True, text=True, check=False)
            self.assertNotEqual(r.returncode, 0)
            self.assertFalse((lib / "livesync-cli").is_symlink())
            self.assertEqual((lib / "livesync-cli/dist/index.cjs").read_text(), "old")
            self.assertFalse((lib / "livesync-cli-1.0.53-cli.push").exists())

    def test_up_to_date_receiver_gets_no_transfer(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, lib, env = self.setup_home(tmp, STUB_NODE_OK)
            tools = home / "tools"
            cur = lib / "livesync-cli-1.0.53-cli"
            (cur / "dist").mkdir(parents=True)
            (cur / ".version").write_text("1.0.53-cli\n")
            calls = home / "calls"
            for name, body in (("ssh", 'echo "ssh $*" >> "$CALLS"; echo 1.0.53-cli\n'),
                               ("rsync", 'echo "rsync $*" >> "$CALLS"\n'),
                               ("git", GIT.split("\n", 1)[1])):
                (tools / name).write_text("#!/bin/sh\n" + body)
                (tools / name).chmod(0o755)
            subprocess.run(["rm", "-rf", str(lib / "livesync-cli")], check=True)
            os.symlink("livesync-cli-1.0.53-cli", lib / "livesync-cli")
            (home / ".local/bin").mkdir(parents=True)
            (home / ".local/bin/livesync-cli").write_text("x")
            (home / ".local/bin/livesync-cli").chmod(0o755)
            env.update(CALLS=str(calls), LIVESYNC_PUSH_TO="looping")
            r = subprocess.run(["bash", str(SCRIPT)], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("looping already has 1.0.53-cli: no transfer", r.stdout)
            self.assertNotIn("rsync", calls.read_text())


class Wiring(unittest.TestCase):
    def test_agents_update_installs_and_runs_both_hooks(self):
        self.assertIn("for hook in obsidian-update livesync-update; do", UPDATE)
        self.assertIn('post+="ExecStopPost=-/usr/local/bin/${hook}"', UPDATE)

    def test_hooks_get_a_stop_timeout(self):  # ExecStopPost runs under TimeoutStopSec
        self.assertIn("TimeoutStopSec=30min", UPDATE)

    def test_obsidian_dropin_removed_only_when_replaced(self):
        self.assertIn('if [[ "$post" == *"/usr/local/bin/obsidian-update"* ]]; then', UPDATE)

    def test_agent_host_setup_step_9(self):
        self.assertIn("# --- 9. Self-hosted LiveSync CLI", HOST)
        self.assertIn('"$HOME/.local/bin/livesync-update"', HOST)

    def test_linux_only(self):
        self.assertIn(".local/bin/livesync-update", IGNORE)


if __name__ == "__main__":
    unittest.main()
