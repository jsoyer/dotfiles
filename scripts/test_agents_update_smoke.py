#!/usr/bin/env python3
"""agents-update: smoke test retries and mise / Paseo independence.

Incident 2026-12-16 (Raspberry Pis): one CLI missed the 60 s probe right after
heavy installs, the whole mise set was rolled back and Paseo was never updated.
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


@unittest.skipIf(os.geteuid() == 0, "the script refuses root")
class SmokeRetry(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentssmoke-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for t in TOOLS:
            found = shutil.which(t)
            if found:
                os.symlink(found, str(self.bin / t))
        self.log = self.tmp / "calls.log"
        self.log.write_text("")
        self.upgraded = self.tmp / "upgraded"
        self.fails = self.tmp / "gemini.fails"
        self.ver = self.tmp / "paseo.version"
        self.ver.write_text("0.17.4\n")
        self.conf = self.tmp / "mise.toml"
        self.conf.write_text('[tools]\nnode = "22.1.0"\n')
        log_line = 'echo "${0##*/} $*" >> "%s"\n' % self.log
        # upgrade marks the set as upgraded and edits the config; install (the
        # rollback's follow-up) brings the previous versions back.
        stub(
            self.bin / "mise",
            log_line
            + (
                'case "$1" in\n'
                '  ls) echo \'{"node":[]}\' ;;\n'
                '  upgrade) : > "%s"; echo "# upgraded" >> "%s" ;;\n'
                '  install) rm -f "%s" ;;\n'
                "esac\nexit 0\n"
            )
            % (self.upgraded, self.conf, self.upgraded),
        )
        stub(self.bin / "sudo", log_line)
        stub(self.bin / "agent-alert", log_line)
        stub(
            self.bin / "jq",
            '%s -c "import json,sys;[print(k) for k in json.load(sys.stdin)]"\n'
            % sys.executable,
        )
        # GEMINI_MODE: flaky = fail twice (exit 5) then answer; hang = never
        # answers; exit3 = always exits 3; ok. GEMINI_WHEN=always probes the
        # misbehaviour before the upgrade too (default: only once upgraded).
        stub(
            self.bin / "gemini",
            '[ -f "%s" ] || [ "$GEMINI_WHEN" = always ] || { echo 1.0.0; exit 0; }\n'
            'case "$GEMINI_MODE" in\n'
            "  flaky) n=$(cat \"%s\" 2>/dev/null || echo 0)\n"
            '    if [ "$n" -lt 2 ]; then echo $((n + 1)) > "%s"; exit 5; fi\n'
            "    echo 1.1.0 ;;\n"
            "  hang) sleep 30 ;;\n"
            "  exit3) echo oops; exit 3 ;;\n"
            "  *) echo 1.1.0 ;;\n"
            "esac\n" % (self.upgraded, self.fails, self.fails),
        )
        stub(self.bin / "paseo", 'cat "%s"\n' % self.ver)
        stub(
            self.bin / "npm",
            log_line
            + (
                'case "$*" in\n'
                '  "ls -g --depth=0 @getpaseo/cli") exit 0 ;;\n'
                '  "install -g @getpaseo/cli@latest")\n'
                '    if [ -n "$NPM_FAIL" ]; then echo garbage > "%s"; exit 1; fi\n'
                '    echo 0.18.0 > "%s" ;;\n'
                "esac\nexit 0\n"
            )
            % (self.ver, self.ver),
        )
        self.env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "LANG": "C",
            "XDG_STATE_HOME": str(self.tmp / "state"),
            "MISE_GLOBAL_CONFIG_FILE": str(self.conf),
            "AGENTS_UPDATE_HOLD": "",
            "AGENTS_UPDATE_RESTART_ON": "paseo=paseo.service",
            "AGENTS_UPDATE_SMOKE_TIMEOUTS": "1 2 3",
            "AGENTS_UPDATE_SMOKE_PAUSE": "0",
        }

    def run_update(self, *args, **env):
        return subprocess.run(
            ["bash", str(UPDATE), *args],
            env=dict(self.env, **env),
            capture_output=True,
            text=True,
            timeout=120,
        )

    def calls(self):
        return self.log.read_text()

    def test_probe_failing_twice_then_ok_is_not_broken(self):
        r = self.run_update(GEMINI_MODE="flaky")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("# upgraded", self.conf.read_text())  # no rollback
        self.assertNotIn("rolled back", self.calls())
        self.assertNotIn("FAILED", r.stderr)

    def test_timeout_on_every_attempt_rolls_back_and_says_timeout(self):
        r = self.run_update(GEMINI_MODE="hang")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertNotIn("# upgraded", self.conf.read_text())  # restored
        alert = self.calls()
        self.assertIn("gemini", alert)
        self.assertIn("timeout", alert)
        self.assertIn("3 attempts", alert)
        self.assertIn("rolled back", alert.lower())

    def test_nonzero_exit_on_every_attempt_says_exit_code(self):
        r = self.run_update(GEMINI_MODE="exit3")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        alert = self.calls()
        self.assertIn("exit 3", alert)
        self.assertNotIn("timeout", alert)
        self.assertNotIn("# upgraded", self.conf.read_text())

    def test_mise_rollback_does_not_stop_the_paseo_update(self):
        r = self.run_update(GEMINI_MODE="exit3")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        c = self.calls()
        self.assertIn("npm install -g @getpaseo/cli@latest", c)
        self.assertEqual(self.ver.read_text().strip(), "0.18.0")
        self.assertIn("sudo -n systemctl restart paseo.service", c)

    def test_paseo_failure_does_not_roll_back_mise(self):
        r = self.run_update(NPM_FAIL="1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("# upgraded", self.conf.read_text())
        self.assertIn("Paseo update failed", self.calls())

    def test_slow_probe_before_the_update_is_not_reported_broken(self):
        r = self.run_update(GEMINI_MODE="flaky", GEMINI_WHEN="always")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("Already broken", r.stdout + r.stderr)

    def test_really_broken_before_the_update_is_still_reported(self):
        r = self.run_update(GEMINI_MODE="exit3", GEMINI_WHEN="always")
        self.assertIn("Already broken", r.stdout + r.stderr)
        self.assertIn("# upgraded", self.conf.read_text())


if __name__ == "__main__":
    unittest.main()
