#!/usr/bin/env python3
"""telegram_egress_check: per-host reachability of api.telegram.org over SSH.

The ssh runner is injected: no ssh, no network, no 1Password. Python 3.9-compatible, stdlib only.
"""

import importlib.util
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/telegram_egress_check.py"
FLEET_YML = ROOT / "dot_local/share/fleet/fleet.example.yml"

_spec = importlib.util.spec_from_file_location("telegram_egress_check", SCRIPT)
egress = importlib.util.module_from_spec(_spec)
sys.modules["telegram_egress_check"] = egress
_spec.loader.exec_module(egress)

INVENTORY = """\
hosts:
  linux1:
    tailnet_name: linux1-ts
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: jerome
  mac1:
    tailnet_name: mac1-ts
    site: dijon
    kind: chezmoi-macos
    critical: false
    ssh_user: jerome
  win1:
    tailnet_name: win1-ts
    site: dijon
    kind: windows
    critical: false
    ssh_user: jerome
  fw:
    tailnet_name: fw-ts
    site: nice
    kind: opnsense
    critical: true
    ssh_user: root
  ha:
    tailnet_name: ha-ts
    site: nice
    kind: homeassistant
    critical: false
    ssh_user: root
  nouser:
    tailnet_name: nouser-ts
    site: nice
    kind: omv
    critical: false
"""


class Recorder:
    """Fake ssh runner: maps a target ('user@name') to (returncode, stdout)."""

    def __init__(self, table):
        self.table = table
        self.calls = []

    def __call__(self, argv):
        self.calls.append(list(argv))
        target = next(a for a in argv if "@" in a)
        return self.table.get(target, (0, "302"))


def run(argv, runner, inventory=INVENTORY, tmp=None):
    out, err = io.StringIO(), io.StringIO()
    path = Path(tmp) / "fleet.yml"
    path.write_text(inventory)
    code = egress.main(
        argv + ["--inventory", str(path)], runner=runner, out=out, err=err
    )
    return code, out.getvalue(), err.getvalue()


class EgressCheck(unittest.TestCase):
    def setUp(self):
        import tempfile

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = self._tmp.name

    def go(self, argv, runner, **kw):
        return run(argv, runner, tmp=self.tmp, **kw)

    def test_only_agent_kinds_with_an_ssh_user_are_probed(self):
        rec = Recorder({})
        code, out, _ = self.go([], rec)
        self.assertEqual(code, 0)
        targets = sorted(next(a for a in c if "@" in a) for c in rec.calls)
        self.assertEqual(
            targets, ["jerome@linux1-ts", "jerome@mac1-ts", "jerome@win1-ts"]
        )
        for alias in ("linux1", "mac1", "win1"):
            self.assertRegex(out, r"%s\s+ok\s+302" % alias)
        for skipped in ("fw", "ha", "nouser"):
            self.assertNotIn(skipped, out)

    def test_ok_for_200_and_302_fail_for_000_unreachable_for_255(self):
        rec = Recorder(
            {
                "jerome@linux1-ts": (0, "200"),
                "jerome@mac1-ts": (0, "000"),
                "jerome@win1-ts": (255, ""),
            }
        )
        code, out, _ = self.go([], rec)
        self.assertRegex(out, r"linux1\s+ok\s+200")
        self.assertRegex(out, r"mac1\s+fail\s+000")
        self.assertRegex(out, r"win1\s+unreachable\s+-")
        self.assertEqual(code, 1)  # one host failed

    def test_unreachable_alone_does_not_fail_the_run(self):
        rec = Recorder({"jerome@win1-ts": (255, "")})
        code, out, _ = self.go([], rec)
        self.assertEqual(code, 0)
        self.assertIn("unreachable", out)

    def test_nonzero_remote_status_or_garbage_output_is_a_fail(self):
        rec = Recorder(
            {
                "jerome@linux1-ts": (6, ""),
                "jerome@mac1-ts": (0, "<html>"),
                "jerome@win1-ts": (127, ""),
            }
        )
        code, out, _ = self.go([], rec)
        for alias in ("linux1", "mac1", "win1"):
            self.assertRegex(out, r"%s\s+fail" % alias)
        self.assertEqual(code, 1)

    def test_host_option_restricts_and_unknown_host_is_usage_error(self):
        rec = Recorder({})
        code, out, _ = self.go(["--host", "mac1"], rec)
        self.assertEqual(code, 0)
        self.assertEqual(len(rec.calls), 1)
        rec = Recorder({})
        code, _, err = self.go(["--host", "bogus"], rec)
        self.assertEqual(code, 2)
        self.assertEqual(rec.calls, [])
        self.assertIn("bogus", err)

    def test_dry_run_executes_nothing_and_prints_the_commands(self):
        rec = Recorder({})
        code, out, _ = self.go(["--dry-run"], rec)
        self.assertEqual(code, 0)
        self.assertEqual(rec.calls, [])
        self.assertIn("jerome@linux1-ts", out)
        self.assertIn("api.telegram.org", out)

    def test_command_uses_operator_ssh_config_and_carries_no_secret(self):
        rec = Recorder({})
        self.go([], rec)
        for argv in rec.calls:
            self.assertEqual(argv[0], "ssh")
            self.assertEqual(
                argv[1:5], ["-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
            )
            for forbidden in ("-i", "-F", "-J"):
                self.assertNotIn(
                    forbidden, argv
                )  # operator's own ssh config, not fleet key
            joined = " ".join(argv)
            self.assertNotIn("op://", joined)
            self.assertNotRegex(joined, r"[0-9]{6,}:[A-Za-z0-9_-]{30,}")
            self.assertNotRegex(joined, r"\bop\b read")
            self.assertIn("https://api.telegram.org/", joined)
        by_target = {next(a for a in c if "@" in a): c[-1] for c in rec.calls}
        self.assertIn("curl.exe", by_target["jerome@win1-ts"])
        self.assertIn("curl -s", by_target["jerome@linux1-ts"])
        self.assertNotIn("curl.exe", by_target["jerome@linux1-ts"])

    def test_runner_exceptions_are_contained_as_unreachable(self):
        def boom(argv):
            raise OSError("ssh missing")

        code, out, _ = self.go([], boom)
        self.assertEqual(code, 0)
        self.assertIn("unreachable", out)

    def test_ssh_missing_is_a_usage_error(self):
        from unittest import mock

        with mock.patch.object(egress.shutil, "which", return_value=None):
            code, out, err = self.go([], None)
        self.assertEqual(code, 2)
        self.assertIn("ssh", err)
        self.assertEqual(out, "")

    def test_requested_host_that_is_filtered_out_is_an_error_with_reason(self):
        rec = Recorder({})
        code, _, err = self.go(["--host", "fw"], rec)
        self.assertEqual(code, 2)
        self.assertIn("not an agent kind", err)
        code, _, err = self.go(["--host", "nouser"], rec)
        self.assertEqual(code, 2)
        self.assertIn("no ssh_user", err)
        self.assertEqual(rec.calls, [])

    def test_missing_tailnet_name_is_a_clear_error(self):
        inv = INVENTORY.replace("    tailnet_name: linux1-ts\n", "")
        rec = Recorder({})
        code, _, err = self.go([], rec, inventory=inv)
        self.assertEqual(code, 2)
        self.assertIn("linux1", err)
        self.assertIn("tailnet_name", err)

    def test_dry_run_quotes_the_probe_with_shlex(self):
        import shlex

        _, out, _ = self.go(["--dry-run", "--host", "linux1"], Recorder({}))
        cmd = out.split("\t", 1)[1].strip()
        self.assertEqual(shlex.split(cmd), egress.ssh_argv(egress.select_hosts(
            egress.load_inventory(str(Path(self.tmp) / "fleet.yml")), ["linux1"])[0]))

    def test_default_runner_truncates_huge_stdout(self):
        rc, out = egress.default_runner(
            ["sh", "-c", "head -c 5000000 /dev/zero | tr '\\0' 'A'"]
        )
        self.assertEqual(rc, 0)
        self.assertEqual(len(out), egress.OUTPUT_CAP)

    def test_default_runner_timeout_kills_child_and_is_unreachable(self):
        from unittest import mock

        with mock.patch.object(egress, "TIMEOUT", 0.3):
            with self.assertRaises(egress.subprocess.TimeoutExpired):
                egress.default_runner(["sh", "-c", "sleep 5"])
            host = egress.Host("h", "u", "t", "chezmoi-linux")
            self.assertEqual(
                egress.check_host(host, lambda argv: egress.default_runner(["sh", "-c", "sleep 5"])),
                ("unreachable", "-"),
            )

    def test_shipped_inventory_selects_agent_hosts_only(self):
        hosts = egress.select_hosts(egress.load_inventory(str(FLEET_YML)))
        self.assertTrue(hosts)
        for host in hosts:
            self.assertIn(host.kind, egress.AGENT_KINDS)
            self.assertTrue(host.ssh_user)
        kinds = {h.kind for h in hosts}
        self.assertNotIn("opnsense", kinds)
        self.assertNotIn("homeassistant", kinds)


if __name__ == "__main__":
    unittest.main()
