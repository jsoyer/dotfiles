#!/usr/bin/env python3
"""Scheduled PiKVM update: the user units and the fleet-pikvm-up wrapper.

No host, no Telegram, no real fleet: the wrapper is exercised with a fake `fleet` and a fake
`agent-alert` in a tmp dir. Python 3.9 compatible, stdlib only.
"""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT_DIR = ROOT / "dot_config/systemd/user"
WRAPPER = ROOT / "dot_local/bin/executable_fleet-pikvm-up"


class Units(unittest.TestCase):
    def setUp(self):
        self.svc = (UNIT_DIR / "fleet-pikvm-up.service").read_text()
        self.timer = (UNIT_DIR / "fleet-pikvm-up.timer").read_text()

    def test_timer_is_saturday_night_and_never_catches_up_in_the_daytime(self):
        self.assertIn("OnCalendar=Sat *-*-* 03:00:00", self.timer)
        self.assertIn("Persistent=false", self.timer)
        self.assertIn("RandomizedDelaySec=", self.timer)
        self.assertIn("Unit=fleet-pikvm-up.service", self.timer)

    def test_service_runs_the_wrapper_only_and_opens_no_ssh_itself(self):
        self.assertIn("ExecStart=%h/.local/bin/fleet-pikvm-up\n", self.svc)
        self.assertIn("Type=oneshot", self.svc)
        self.assertIn("ConditionPathExists=%h/.local/bin/fleet-pikvm-up", self.svc)
        self.assertNotRegex(self.svc, r"(?i)\bssh\b|systemctl")

    def test_no_secret_in_units(self):
        for text in (self.svc, self.timer):
            self.assertNotRegex(text, r"(?i)token=|password=|op://")

    def test_service_omits_private_tmp_for_user_unit_openssh_compat(self):
        self.assertNotIn("PrivateTmp=yes", self.svc)

    @unittest.skipUnless(
        shutil.which("systemd-analyze"), "systemd-analyze not available"
    )
    def test_units_verify(self):
        scratch = Path(tempfile.mkdtemp(prefix="fleet-pikvm-units-"))
        self.addCleanup(shutil.rmtree, str(scratch), True)
        unit_dir = scratch / ".config/systemd/user"
        unit_dir.mkdir(parents=True)
        for name in ("fleet-pikvm-up.service", "fleet-pikvm-up.timer"):
            shutil.copy(str(UNIT_DIR / name), str(unit_dir / name))
        env = dict(
            os.environ, HOME=str(scratch), XDG_CONFIG_HOME=str(scratch / ".config")
        )
        proc = subprocess.run(
            [
                "systemd-analyze",
                "--user",
                "verify",
                str(unit_dir / "fleet-pikvm-up.service"),
                str(unit_dir / "fleet-pikvm-up.timer"),
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        # the wrapper does not exist in the scratch HOME: only that warning is tolerated
        if "Failed to initialize manager" in proc.stderr:
            self.skipTest("no systemd user manager in this environment")
        bad = [ln for ln in proc.stderr.splitlines() if ln.strip() and ".local/bin/fleet-pikvm-up" not in ln]
        self.assertEqual(bad, [], proc.stderr)


class Wrapper(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="fleet-pikvm-up-test-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.log = self.tmp / "calls.log"

    def _script(self, path, body):
        path.write_text("#!/usr/bin/env bash\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR)

    def run_wrapper(self, fleet_rc, alert=True):
        fleet = self.tmp / "fleet"
        self._script(
            fleet,
            'echo "fleet $*" >> "%s"\n[ -t 0 ] && echo TTY >> "%s"\nexit %d\n'
            % (self.log, self.log, fleet_rc),
        )
        if alert:
            self._script(
                self.bin / "agent-alert", 'echo "alert $*" >> "%s"\n' % self.log
            )
        env = dict(os.environ, FLEET_BIN=str(fleet), PATH="%s:/usr/bin:/bin" % self.bin)
        return subprocess.run(
            ["bash", str(WRAPPER)],
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            stdin=subprocess.DEVNULL,
        )

    def calls(self):
        return self.log.read_text().splitlines() if self.log.exists() else []

    def test_runs_fleet_up_on_the_pikvm_kind_without_a_tty_and_stays_quiet_on_success(
        self,
    ):
        proc = self.run_wrapper(0)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.calls(), ["fleet up -l kind=pikvm"])

    def test_lock_busy_exit_3_alerts_with_the_reason_and_keeps_the_exit_code(self):
        proc = self.run_wrapper(3)
        self.assertEqual(proc.returncode, 3)
        alert = self.calls()[1]
        self.assertIn("--category fleet", alert)
        self.assertIn("another fleet run was in progress", alert)

    def test_failed_hosts_exit_1_alerts_and_points_to_the_report(self):
        proc = self.run_wrapper(1)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("fleet report --last", self.calls()[1])

    def test_empty_selector_exit_2_alerts(self):
        self.assertEqual(self.run_wrapper(2).returncode, 2)
        self.assertIn("no host matches kind=pikvm", self.calls()[1])

    def test_missing_agent_alert_does_not_hide_the_failure(self):
        proc = self.run_wrapper(3, alert=False)
        self.assertEqual(proc.returncode, 3)
        self.assertIn("agent-alert not found", proc.stderr)

    def test_arguments_are_refused(self):
        proc = subprocess.run(
            ["bash", str(WRAPPER), "x"], capture_output=True, text=True, timeout=30
        )
        self.assertEqual(proc.returncode, 2)

    def test_missing_fleet_is_reported(self):
        env = dict(os.environ, FLEET_BIN=str(self.tmp / "nope"))
        proc = subprocess.run(
            ["bash", str(WRAPPER)], env=env, capture_output=True, text=True, timeout=30
        )
        self.assertEqual(proc.returncode, 127)


if __name__ == "__main__":
    unittest.main()
