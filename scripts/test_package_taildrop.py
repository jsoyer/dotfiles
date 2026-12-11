#!/usr/bin/env python3
"""package_taildrop.py: package reports over Taildrop (sender on every host, receiver on masters).

No real host is contacted: tailscale and package-plan are fake executables on PATH, HOME is a
temporary directory. Python 3.9 stdlib only.
"""

import io
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "dot_local/share/fleet/lib"
sys.path.insert(0, str(LIB))

import package_taildrop as td  # noqa: E402

YML = """version: 1
masters: [alpha, beta]
master_priority: {nice: beta}
hosts:
  alpha:
    tailnet_name: alpha
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: j
  beta:
    tailnet_name: beta
    site: nice
    kind: chezmoi-linux
    critical: false
    ssh_user: j
  laptop:
    tailnet_name: laptop
    site: nice
    kind: chezmoi-macos
    critical: false
"""

FAKE_TS = """#!/bin/sh
# fake tailscale: logs calls; behaviour from $FAKE_DIR/cp-mode and get-mode (ok|fail|hang)
echo "$@" >> "$FAKE_DIR/calls.log"
[ "$1" = file ] || exit 0
mode=ok
case "$2" in
  cp) [ -f "$FAKE_DIR/cp-mode" ] && mode=$(cat "$FAKE_DIR/cp-mode")
      [ -f "$FAKE_DIR/cp-fail-target" ] && [ "$4" = "$(cat "$FAKE_DIR/cp-fail-target")" ] && mode=fail ;;
  get) [ -f "$FAKE_DIR/get-mode" ] && mode=$(cat "$FAKE_DIR/get-mode") ;;
esac
[ "$mode" = hang ] && { sleep 30; exit 0; }
[ "$mode" = fail ] && exit 1
if [ "$2" = cp ]; then
  mkdir -p "$FAKE_DIR/sent"
  cp "$3" "$FAKE_DIR/sent/$(basename "$3")"
else
  for last; do :; done
  for f in "$FAKE_DIR/inbox"/*; do [ -f "$f" ] && mv "$f" "$last/"; done
fi
exit 0
"""

FAKE_PLAN = """#!/bin/sh
[ -f "$FAKE_DIR/plan-fail" ] && exit 2
cat "$FAKE_DIR/report.json"
"""


def report(hostname="laptop", commit="abc1234"):
    return {
        "schema": "package-report/1", "hostname": hostname, "registered": True,
        "machine_profile": "mac", "package_profile": "base", "legacy": False,
        "target_kind": "chezmoi-macos", "os": "darwin", "source_branch": "main",
        "source_commit": commit,
        "managers": {"brew": {"files": ["Brewfile"], "layers": {"base": ["Brewfile"], "usage": [], "machine": None},
                              "host_file": "Brewfile_laptop", "host_file_exists": False,
                              "exclude_file_exists": False, "installed_count": 3}},
        "errors": [],
    }


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(str(self.tmp), ignore_errors=True))
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.fake = self.tmp / "fake"
        (self.fake / "bin").mkdir(parents=True)
        self.script("bin/tailscale", FAKE_TS)
        self.script("bin/package-plan", FAKE_PLAN)
        (self.fake / "report.json").write_text(json.dumps(report()))
        (self.tmp / "fleet.yml").write_text(YML)
        self.hostname = "laptop"

    def script(self, rel, body):
        path = self.fake / rel
        path.write_text(body)
        path.chmod(0o755)

    def env(self, **extra):
        env = {
            "HOME": str(self.home), "PATH": "%s:/usr/bin:/bin" % (self.fake / "bin"),
            "FAKE_DIR": str(self.fake), "FLEET_YML": str(self.tmp / "fleet.yml"),
            "FLEET_HOSTNAME": self.hostname, "PACKAGE_PLAN": str(self.fake / "bin/package-plan"),
            "FLEET_TAILDROP_DEADLINE": "20",
        }
        env.update(extra)
        return env

    def run_cmd(self, verb, **extra):
        err = io.StringIO()
        old = os.environ.get("HOME")
        os.environ["HOME"] = str(self.home)  # Path.expanduser reads the process env
        try:
            rc = td.main([verb], env=self.env(**extra), err=err)
        finally:
            if old is not None:
                os.environ["HOME"] = old
        return rc, err.getvalue()

    def calls(self):
        path = self.fake / "calls.log"
        return path.read_text().splitlines() if path.exists() else []

    def sent(self):
        d = self.fake / "sent"
        return sorted(p.name for p in d.iterdir()) if d.exists() else []


class SendTests(Base):
    def test_sender_routes_without_private_inventory(self):
        fleet_dir = self.home / ".local/share/fleet"
        fleet_dir.mkdir(parents=True)
        (fleet_dir / "package-masters").write_text("beta\nalpha\n")
        (self.tmp / "fleet.yml").unlink()
        (self.fake / "cp-fail-target").write_text("beta:")
        self.assertEqual(self.run_cmd("send")[0], 0)
        self.assertEqual(
            [command.split()[-1] for command in self.calls() if command.startswith("file cp")],
            ["beta:", "alpha:"],
        )
        self.assertEqual(self.sent(), ["laptop.package-report.json"])

    def test_invalid_sender_route_never_sends(self):
        fleet_dir = self.home / ".local/share/fleet"
        fleet_dir.mkdir(parents=True)
        (fleet_dir / "package-masters").write_text("beta\n-invalid\n")
        rc, err = self.run_cmd("send")
        self.assertEqual(rc, 0)
        self.assertIn("invalid package-masters", err)
        self.assertEqual(self.calls(), [])

    def test_sends_once_then_only_on_change(self):
        self.assertEqual(self.run_cmd("send")[0], 0)
        self.assertEqual(self.sent(), ["laptop.package-report.json"])
        self.assertEqual(len([c for c in self.calls() if " cp " in " " + c]), 1)
        self.run_cmd("send")  # unchanged: no second send
        self.assertEqual(len([c for c in self.calls() if " cp " in " " + c]), 1)
        (self.fake / "report.json").write_text(json.dumps(report(commit="def5678")))
        self.run_cmd("send")
        self.assertEqual(len([c for c in self.calls() if " cp " in " " + c]), 2)

    def test_site_priority_first_master_then_fallback(self):
        (self.fake / "cp-fail-target").write_text("beta:")
        self.assertEqual(self.run_cmd("send")[0], 0)
        cps = [c for c in self.calls() if c.startswith("file cp")]
        self.assertTrue(cps[0].endswith(" beta:"))   # laptop is in site nice: beta first
        self.assertTrue(cps[1].endswith(" alpha:"))  # then the other master
        self.assertEqual(self.sent(), ["laptop.package-report.json"])

    def test_failure_is_retried_next_run(self):
        (self.fake / "cp-mode").write_text("fail")
        rc, log = self.run_cmd("send")
        self.assertEqual(rc, 0)
        self.assertEqual(self.sent(), [])
        self.assertFalse((self.home / ".local/state/package-report/last-sent.sha256").exists())
        (self.fake / "cp-mode").write_text("ok")
        self.run_cmd("send")
        self.assertEqual(self.sent(), ["laptop.package-report.json"])

    def test_hang_is_bounded_and_exits_zero(self):
        (self.fake / "cp-mode").write_text("hang")
        started = time.monotonic()
        rc, _ = self.run_cmd("send", FLEET_TAILDROP_DEADLINE="2")
        self.assertEqual(rc, 0)
        self.assertLess(time.monotonic() - started, 15)
        self.assertFalse((self.home / ".local/state/package-report/last-sent.sha256").exists())

    def test_skips_silently_without_tailscale(self):
        empty = self.tmp / "empty"
        empty.mkdir()
        rc, log = self.run_cmd("send", PATH=str(empty))
        self.assertEqual((rc, log), (0, ""))
        self.assertEqual(self.calls(), [])

    def test_skips_without_package_plan_or_when_it_fails(self):
        rc, _ = self.run_cmd("send", PACKAGE_PLAN=str(self.fake / "bin/missing"))
        self.assertEqual(rc, 0)
        (self.fake / "plan-fail").write_text("")
        self.assertEqual(self.run_cmd("send")[0], 0)
        self.assertEqual(self.sent(), [])

    def test_installed_list_is_never_sent(self):
        bad = report()
        bad["installed"] = ["x"]
        (self.fake / "report.json").write_text(json.dumps(bad))
        self.assertEqual(self.run_cmd("send")[0], 0)
        self.assertEqual(self.sent(), [])

    def test_noop_on_masters(self):
        self.hostname = "alpha"
        self.assertEqual(self.run_cmd("send")[0], 0)
        self.assertEqual(self.calls(), [])

    def test_missing_inventory_exits_zero(self):
        rc, log = self.run_cmd("send", FLEET_YML=str(self.tmp / "nope.yml"))
        self.assertEqual(rc, 0)
        self.assertEqual(self.calls(), [])


class ReceiveTests(Base):
    def setUp(self):
        super().setUp()
        self.hostname = "alpha"
        (self.fake / "inbox").mkdir()
        self.dest = self.home / ".local/state/fleet/packages/taildrop"

    def drop(self, name, content):
        data = content if isinstance(content, bytes) else (
            content if isinstance(content, str) else json.dumps(content)).encode()
        (self.fake / "inbox" / name).write_bytes(data)

    def test_accepts_valid_report(self):
        self.drop("laptop.package-report.json", report())
        self.assertEqual(self.run_cmd("receive")[0], 0)
        out = self.dest / "laptop.json"
        self.assertEqual(json.loads(out.read_text())["hostname"], "laptop")
        self.assertEqual(stat.S_IMODE(out.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o700)
        staging = self.home / ".local/state/fleet/taildrop-staging"
        self.assertEqual(stat.S_IMODE(staging.stat().st_mode), 0o700)
        self.assertEqual(list(staging.iterdir()), [])

    def test_latest_wins_and_hostname_match_is_casefold(self):
        self.drop("Laptop.package-report.json", report(hostname="laptop", commit="one"))
        self.run_cmd("receive")
        self.drop("laptop.package-report.json", report(hostname="LAPTOP", commit="two"))
        self.run_cmd("receive")
        self.assertEqual(json.loads((self.dest / "laptop.json").read_text())["source_commit"], "two")

    def test_rejects_mismatch_oversize_and_invalid(self):
        self.drop("other.package-report.json", report(hostname="laptop"))
        self.drop("big.package-report.json", b"{" + b" " * (td.MAX_REPORT_BYTES + 10) + b"}")
        self.drop("junk.package-report.json", "{not json")
        self.drop("wrong.package-report.json", {"schema": "package-report/9", "hostname": "wrong"})
        inst = report(hostname="inst")
        inst["installed"] = ["a"]
        self.drop("inst.package-report.json", inst)
        rc, log = self.run_cmd("receive")
        self.assertEqual(rc, 0)
        self.assertEqual(list(self.dest.iterdir()) if self.dest.exists() else [], [])
        self.assertEqual(len(list((self.home / "Downloads").iterdir())), 5)  # kept, never deleted
        self.assertEqual(log.count("invalid report"), 5)

    def test_other_files_go_to_downloads_without_overwrite(self):
        down = self.home / "Downloads"
        down.mkdir()
        (down / "photo.jpg").write_bytes(b"mine")
        self.drop("photo.jpg", b"theirs")
        self.drop("notes", b"n")
        self.run_cmd("receive")
        self.assertEqual((down / "photo.jpg").read_bytes(), b"mine")
        self.assertEqual((down / "photo-2.jpg").read_bytes(), b"theirs")
        self.assertEqual((down / "notes").read_bytes(), b"n")
        self.drop("photo.jpg", b"third")
        self.run_cmd("receive")
        self.assertEqual((down / "photo-3.jpg").read_bytes(), b"third")

    def test_invalid_report_is_kept_in_downloads_not_deleted(self):
        self.drop("junk.package-report.json", "{not json")
        self.run_cmd("receive")
        self.assertEqual((self.home / "Downloads/junk.package-report.json").read_bytes(), b"{not json")
        self.assertEqual(list((self.home / ".local/state/fleet/taildrop-staging").iterdir()), [])

    def test_stored_name_comes_from_the_validated_stem(self):
        self.drop("Laptop.package-report.json", report(hostname="LAPTOP"))
        self.run_cmd("receive")
        self.assertEqual(sorted(p.name for p in self.dest.iterdir()), ["laptop.json"])

    def test_failed_copy_removes_partial_and_keeps_source(self):
        import shutil as sh
        self.drop("big.bin", b"x" * 10)
        real = sh.copyfileobj

        def boom(fin, fout, *a):
            fout.write(b"part")
            raise OSError("disk full")
        td.shutil.copyfileobj = boom
        try:
            self.run_cmd("receive")
        finally:
            td.shutil.copyfileobj = real
        down = self.home / "Downloads"
        self.assertEqual(list(down.iterdir()), [])
        self.assertTrue((self.home / ".local/state/fleet/taildrop-staging/big.bin").exists())
        self.run_cmd("receive")      # retry succeeds, no -N copies
        self.assertEqual(sorted(p.name for p in down.iterdir()), ["big.bin"])

    def test_symlinks_are_refused(self):
        target = self.tmp / "secret.txt"
        target.write_text("secret")
        staging = self.home / ".local/state/fleet/taildrop-staging"
        staging.mkdir(parents=True)
        (staging / "evil.package-report.json").symlink_to(target)
        with self.assertRaises(OSError):
            td._open_regular(staging / "evil.package-report.json")
        self.run_cmd("receive")
        self.assertFalse((self.home / "Downloads").exists() and list((self.home / "Downloads").iterdir()))
        self.assertEqual(target.read_text(), "secret")

    def test_downloads_is_created(self):
        self.drop("a.txt", b"x")
        self.run_cmd("receive")
        self.assertEqual((self.home / "Downloads/a.txt").read_bytes(), b"x")

    def test_tailscale_failure_and_hang_exit_zero(self):
        (self.fake / "get-mode").write_text("fail")
        self.assertEqual(self.run_cmd("receive")[0], 0)
        (self.fake / "get-mode").write_text("hang")
        started = time.monotonic()
        self.assertEqual(self.run_cmd("receive", FLEET_TAILDROP_DEADLINE="2")[0], 0)
        self.assertLess(time.monotonic() - started, 15)

    def test_noop_on_non_masters(self):
        self.hostname = "laptop"
        self.drop("laptop.package-report.json", report())
        self.assertEqual(self.run_cmd("receive")[0], 0)
        self.assertEqual(self.calls(), [])
        self.assertFalse(self.dest.exists())

    def test_never_raises_on_garbage_argv(self):
        self.assertEqual(td.main(["bogus"], env=self.env(), err=io.StringIO()), 0)


class RolloutLayoutTests(Base):
    def test_taildrop_reports_are_ranked_by_mtime(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import package_rollout as pr
        d = self.tmp / "packages"
        (d / "taildrop").mkdir(parents=True)
        (d / "20200101T000000Z").mkdir()
        old = d / "20200101T000000Z/laptop.json"
        old.write_text(json.dumps(report(commit="old")))
        new = d / "taildrop/laptop.json"
        new.write_text(json.dumps(report(commit="new")))
        got = pr.collect_reports([d], {}, io.StringIO())
        self.assertEqual(got[0]["report"]["source_commit"], "new")


class WrapperScriptTests(unittest.TestCase):
    def test_sender_scripts_never_fail_the_apply(self):
        sh = (ROOT / ".chezmoiscripts/03-configure/run_after_send-package-report.sh.tmpl").read_text()
        ps = (ROOT / ".chezmoiscripts/03-configure/run_after_send-package-report.ps1.tmpl").read_text()
        self.assertNotIn("set -e", sh)
        self.assertIn("exit 0", sh)
        self.assertNotIn("timeout ", sh)  # no GNU timeout on stock macOS
        self.assertIn("WaitForExit", ps)
        self.assertIn("exit 0", ps)
        self.assertRegex(ps, r"(?s)try\s*\{.*\}\s*catch\s*\{")
        self.assertIn('trap', sh)  # the watchdog's sleep is killed with it
        self.assertNotRegex(ps, r"\$ErrorActionPreference\s*=\s*['\"]Stop")  # or caught by the try


if __name__ == "__main__":
    unittest.main()
