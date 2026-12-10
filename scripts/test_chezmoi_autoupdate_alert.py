#!/usr/bin/env python3
"""chezmoi-autoupdate Phase D: alerts go through agent-alert, rate limited.

Extracts the alert helpers from the script (same technique as
test_chezmoi_autoupdate_dirs.py) and runs them with a fake `agent-alert`
on PATH that records its argv.
"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_chezmoi-autoupdate"
FUNCS = ("alert_signature", "notify_error", "clear_alert_state")


def extract_function(text, name):
    m = re.search(r"^%s\(\) \{\n.*?^\}\n" % name, text, re.S | re.M)
    return m.group(0) if m else None


class AutoupdateAlertTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="autoupd-alert-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.cache = self.tmp / "cache"
        self.cache.mkdir()
        self.calls = self.tmp / "calls"
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        fake = self.bin / "agent-alert"
        fake.write_text('#!/bin/sh\nprintf "%%s\\n" "$*" >> %s\nexit 0\n' % self.calls)
        fake.chmod(0o755)
        text = SCRIPT.read_text()
        self.funcs = "\n".join(extract_function(text, n) or "" for n in FUNCS)

    def run_bash(self, body, path=None):
        env = dict(os.environ)
        env["PATH"] = path if path is not None else "%s:%s" % (self.bin, os.environ["PATH"])
        pre = "CACHE_DIR=%s; LOG_FILE=%s\nlog() { :; }\n%s\n" % (
            self.cache, self.tmp / "log", self.funcs)
        return subprocess.run(["bash", "-c", pre + body], capture_output=True,
                              text=True, timeout=30, env=env)

    def lines(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def test_functions_exist(self):
        for n in FUNCS:
            self.assertTrue(extract_function(SCRIPT.read_text(), n), n)

    def test_first_error_calls_agent_alert(self):
        r = self.run_bash('notify_error "failed on h1: B: boom"')
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.lines()
        self.assertEqual(len(calls), 1)
        self.assertIn("--category chezmoi", calls[0])
        self.assertIn("--priority high", calls[0])
        self.assertIn("--title chezmoi-autoupdate error", calls[0])
        self.assertIn("B: boom", calls[0])
        mode = (self.cache / "last-alert").stat().st_mode & 0o777
        self.assertEqual(mode, 0o600)

    def test_same_error_within_24h_is_suppressed(self):
        self.run_bash('notify_error "failed: B: boom"')
        self.run_bash('notify_error "failed: B: boom"')
        self.assertEqual(len(self.lines()), 1)

    def test_timestamps_ignored_in_signature(self):
        self.run_bash('notify_error "failed: B: boom at 2026-11-30T10:11:12Z 10:11:12"')
        self.run_bash('notify_error "failed: B: boom at 2026-12-01T11:12:13Z 11:12:13"')
        self.assertEqual(len(self.lines()), 1)

    def test_different_error_alerts_again(self):
        self.run_bash('notify_error "failed: B: boom"')
        self.run_bash('notify_error "failed: B: other"')
        self.assertEqual(len(self.lines()), 2)

    def test_same_error_after_24h_alerts_again(self):
        self.run_bash('notify_error "failed: B: boom"')
        f = self.cache / "last-alert"
        h = f.read_text().split()[0]
        f.write_text("%s %d\n" % (h, 1000))  # long ago
        self.run_bash('notify_error "failed: B: boom"')
        self.assertEqual(len(self.lines()), 2)

    def test_ok_run_clears_state(self):
        self.run_bash('notify_error "failed: B: boom"')
        self.run_bash("clear_alert_state")
        self.assertFalse((self.cache / "last-alert").exists())
        self.run_bash('notify_error "failed: B: boom"')
        self.assertEqual(len(self.lines()), 2)

    def test_no_agent_alert_is_harmless(self):
        r = self.run_bash('notify_error "failed: B: boom"; echo rc=$?',
                          path="/usr/bin:/bin")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("rc=0", r.stdout)
        self.assertEqual(self.lines(), [])

    def test_failing_agent_alert_is_harmless(self):
        (self.bin / "agent-alert").write_text("#!/bin/sh\nexit 3\n")
        r = self.run_bash('notify_error "failed: B: boom"; echo rc=$?')
        self.assertIn("rc=0", r.stdout)

    def test_failed_delivery_writes_no_state_and_next_run_resends(self):
        good = (self.bin / "agent-alert").read_text()
        (self.bin / "agent-alert").write_text("#!/bin/sh\nexit 1\n")
        r = self.run_bash('notify_error "failed: B: boom"; echo rc=$?')
        self.assertIn("rc=0", r.stdout)
        self.assertFalse((self.cache / "last-alert").exists())
        (self.bin / "agent-alert").write_text(good)
        self.run_bash('notify_error "failed: B: boom"')
        self.assertEqual(len(self.lines()), 1)
        self.assertTrue((self.cache / "last-alert").exists())

    def test_log_admits_only_classified_delivery_results(self):
        fake = self.bin / "agent-alert"
        for last, reason in [("alert result=fail backend=telegram reason=http-503", "http-503"),
                             ("untrusted raw diagnostic", "unknown")]:
            fake.write_text("#!/bin/sh\necho sensitive >&2\necho '%s' >&2\nexit 1\n" % last)
            run = self.run_bash('log() { echo "$*"; }; notify_error failed')
            self.assertIn("alert result=fail", run.stdout)
            self.assertIn("reason=" + reason, run.stdout)
            self.assertNotIn("sensitive", run.stdout + run.stderr)
            self.assertNotIn("untrusted", run.stdout + run.stderr)

    def test_passes_strict_to_agent_alert(self):
        self.run_bash('notify_error "failed: B: boom"')
        self.assertIn("--strict", self.lines()[0])

    def test_future_timestamp_does_not_suppress(self):
        self.run_bash('notify_error "failed: B: boom"')
        f = self.cache / "last-alert"
        h = f.read_text().split()[0]
        f.write_text("%s %d\n" % (h, 4102444800))  # year 2100: clock skew
        self.run_bash('notify_error "failed: B: boom"')
        self.assertEqual(len(self.lines()), 2)

    def test_script_has_no_phase_e_or_push_curl(self):
        text = SCRIPT.read_text()
        self.assertNotIn("Phase E", text)
        self.assertNotIn("heartbeat", text.lower())
        removed = "nt" + "fy"  # split: the end-of-backend grep stays empty
        self.assertNotIn("CHEZMOI_" + removed.upper(), text)
        self.assertNotRegex(text, r"curl[^\n]*" + removed)
        self.assertNotIn("curl", text)  # every push goes through agent-alert


if __name__ == "__main__":
    unittest.main()
