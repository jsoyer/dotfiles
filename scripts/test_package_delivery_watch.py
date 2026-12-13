#!/usr/bin/env python3
"""package_delivery_watch: notify once per report of a forced-migrated host (no network)."""

import contextlib
import io
import json
import os
import stat
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import package_delivery_watch as watch  # noqa: E402
import package_rollout as rollout  # noqa: E402
from test_package_rollout import Fixture, make_report, write_report  # noqa: E402

STUB = """#!/bin/sh
cat > "$0.stdin"
printf '%s\\n' "$@" > "$0.args"
echo run >> "$0.count"
exit ${STUB_EXIT:-0}
"""


class WatchTests(Fixture):
    def setUp(self):
        super().setUp()
        registry = self.private / "package-machines.json"
        data = json.loads(registry.read_text(encoding="utf-8"))
        data["machines"]["ForcedMac"] = {
            "machine_profile": "mac-personal",
            "package_profile": "personal",
            "target_kind": "host",
        }
        registry.write_text(json.dumps(data), encoding="utf-8")
        self.manifest("Brewfile_ForcedMac", 'brew "hostextra"\n')
        self.state = self.root / "state"
        self.captures = self.root / "captures"
        self.captures.mkdir()
        self.stub = self.root / "alert-stub"
        self.stub.write_text(STUB, encoding="utf-8")
        self.stub.chmod(self.stub.stat().st_mode | stat.S_IXUSR)
        self.set_hosts([self.row()])
        self.report_dir = self.reports / "taildrop"

    def row(self, **override):
        row = {
            "hostname": "ForcedMac",
            "fleet_alias": "",
            "source": "missing-report",
            "machine_profile": "mac-personal",
            "current_profile": "legacy",
            "proposed_usage": "personal",
            "validated": "no",
            "note": "forced-no-report D31",
        }
        row.update(override)
        return row

    def set_hosts(self, rows):
        self.tables.mkdir(parents=True, exist_ok=True)
        (self.tables / "hosts.tsv").write_text(
            rollout.render_table(rollout.HOST_COLUMNS, rows), encoding="utf-8"
        )

    def report(self, count=7, name="ForcedMac"):
        report = make_report(name, current="personal", registered=True)
        report["managers"]["brew"]["installed_count"] = count
        write_report(self.report_dir, name, report)

    def capture(self, installed, name="ForcedMac"):
        data = make_report(name, current="personal", registered=True)
        data["managers"]["brew"]["installed"] = installed
        (self.captures / (name + ".json")).write_text(
            json.dumps(data), encoding="utf-8"
        )

    def watch(self, *extra, stub_exit="0"):
        os.environ["STUB_EXIT"] = stub_exit
        self.addCleanup(os.environ.pop, "STUB_EXIT", None)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = watch.main(
                [
                    "--table-dir",
                    str(self.tables),
                    "--reports",
                    str(self.reports),
                    "--captures",
                    str(self.captures),
                    "--source",
                    str(self.source),
                    "--fleet",
                    str(self.fleet),
                    "--state-dir",
                    str(self.state),
                    "--alert-cmd",
                    str(self.stub),
                    *extra,
                ]
            )
        return code, out.getvalue(), err.getvalue()

    def sent(self):
        path = Path(str(self.stub) + ".count")
        return len(path.read_text().splitlines()) if path.exists() else 0

    def message(self):
        return Path(str(self.stub) + ".stdin").read_text()

    def test_no_report_means_waiting_and_no_alert(self):
        code, out, _ = self.watch()
        self.assertEqual((code, self.sent()), (0, 0))
        self.assertIn("WAITING ForcedMac", out)

    def test_host_without_waiver_is_not_watched(self):
        self.set_hosts([self.row(note="", source="manual")])
        self.report()
        self.assertEqual(self.watch()[0], 0)
        self.assertEqual(self.sent(), 0)

    def test_report_without_capture_sends_commands_and_counts_only(self):
        self.report(count=7)
        code, out, _ = self.watch()
        self.assertEqual((code, self.sent()), (0, 1))
        self.assertIn("NOTIFIED ForcedMac report", out)
        text = self.message()
        self.assertIn("brew=7", text)
        self.assertIn("package-plan report --json --installed", text)
        self.assertIn("package_delivery_watch.py", text)
        args = Path(str(self.stub) + ".args").read_text()
        self.assertIn("fleet", args)
        self.assertIn("--strict", args)

    def test_capture_lists_only_missing_names(self):
        self.report()
        self.capture(
            ["brew:a", "brew:hostextra", "brew:zzz-missing", "brew:yyy-missing"]
        )
        code, _, _ = self.watch()
        self.assertEqual(code, 0)
        text = self.message()
        self.assertIn("brew (2): brew:yyy-missing, brew:zzz-missing", text)
        self.assertNotIn("brew:hostextra", text)
        self.assertNotIn("brew:a,", text)
        self.assertIn("Brewfile_ForcedMac", text)
        self.assertIn("Nothing was edited", text)

    def test_idempotent_per_report_and_stage(self):
        self.report()
        self.watch()
        self.assertIn("SKIP", self.watch()[1])
        self.assertEqual(self.sent(), 1)
        self.capture(["brew:a", "brew:zzz"])  # same report, new stage: one more message
        self.watch()
        self.watch()
        self.assertEqual(self.sent(), 2)
        self.report(count=8)  # a new report: notified again
        self.watch()
        self.assertEqual(self.sent(), 3)

    def test_failed_send_is_retried_and_not_recorded(self):
        self.report()
        code, _, err = self.watch(stub_exit="1")
        self.assertEqual(code, 1)
        self.assertIn("alert failed", err)
        self.assertEqual(self.watch()[0], 0)
        self.assertEqual(self.sent(), 2)
        self.watch()
        self.assertEqual(self.sent(), 2)

    def test_dry_run_sends_nothing_and_records_nothing(self):
        self.report()
        code, out, _ = self.watch("--dry-run")
        self.assertEqual((code, self.sent()), (0, 0))
        self.assertIn("DRY-RUN", out)
        self.assertFalse((self.state / watch.STATE_FILE).exists())

    def test_state_file_is_private_and_holds_no_package_names(self):
        self.report()
        self.capture(["brew:zzz-missing"])
        self.watch()
        path = self.state / watch.STATE_FILE
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertNotIn("zzz-missing", path.read_text())

    def test_message_matching_a_secret_pattern_is_refused(self):
        self.report()
        self.capture(["brew:" + "1234567890:" + "A" * 35])
        code, _, err = self.watch()
        self.assertEqual((code, self.sent()), (2, 0))
        self.assertIn("secret pattern", err)

    def test_unregistered_host_with_capture_is_an_input_error(self):
        self.report(name="Ghost")
        self.set_hosts([self.row(hostname="Ghost")])
        self.capture(["brew:a"], name="Ghost")
        code, _, err = self.watch()
        self.assertEqual((code, self.sent()), (2, 0))
        self.assertIn("not in package-machines.json", err)


if __name__ == "__main__":
    unittest.main()
