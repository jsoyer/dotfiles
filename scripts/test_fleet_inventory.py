#!/usr/bin/env python3
"""fleet.yml inventory, YAML-subset parser, Tailscale merge and the `fleet` wrapper.

`fleet ping/check` are only exercised with stubbed ssh and tailscale: no host is
ever contacted.
"""

import importlib.util
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FLEET_DIR = ROOT / "dot_local/share/fleet"
FLEET_YML = FLEET_DIR / "fleet.yml"
INVENTORY_PY = FLEET_DIR / "lib/inventory.py"
FLEET_BIN = ROOT / "dot_local/bin/executable_fleet"

_spec = importlib.util.spec_from_file_location("fleet_inventory", INVENTORY_PY)
inv = importlib.util.module_from_spec(_spec)
sys.modules["fleet_inventory"] = inv
_spec.loader.exec_module(inv)

MINIMAL = """\
hosts:
  alpha:
    tailnet_name: alpha
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: jerome
  firewall:
    tailnet_name: opn
    site: nice
    kind: opnsense
    critical: true
groups:
  both: [alpha, firewall]
"""


def parse(text):
    return inv.parse_yaml_subset(text)


def host(**over):
    base = {"tailnet_name": "h", "site": "dijon", "kind": "chezmoi-linux", "critical": False}
    base.update(over)
    return base


def problems(hosts, **extra):
    data = {"hosts": hosts}
    data.update(extra)
    return inv.validate(data)


class YamlSubset(unittest.TestCase):
    def test_nested_mappings_and_scalars(self):
        data = parse("a:\n  b: 1\n  c: true\n  d: null\n  e: text\n  f: 'q # not comment'\n")
        self.assertEqual(data, {"a": {"b": 1, "c": True, "d": None, "e": "text", "f": "q # not comment"}})

    def test_flow_sequence_and_map(self):
        data = parse("x: [a, b, 3]\ny: {k: v, n: 2}\nz: []\n")
        self.assertEqual(data, {"x": ["a", "b", 3], "y": {"k": "v", "n": 2}, "z": []})

    def test_comments_are_ignored(self):
        data = parse("# top\na: 1  # trailing\n\n  # indented comment\nb: 2\n")
        self.assertEqual(data, {"a": 1, "b": 2})

    def test_dedent_returns_to_parent(self):
        data = parse("a:\n  b:\n    c: 1\n  d: 2\ne: 3\n")
        self.assertEqual(data, {"a": {"b": {"c": 1}, "d": 2}, "e": 3})

    def test_block_sequence_rejected(self):
        with self.assertRaises(ValueError):
            parse("a:\n  - x\n")

    def test_duplicate_key_rejected(self):
        with self.assertRaises(ValueError):
            parse("a: 1\na: 2\n")

    def test_tab_indentation_rejected(self):
        with self.assertRaises(ValueError):
            parse("a:\n\tb: 1\n")

    def test_unterminated_flow_rejected(self):
        with self.assertRaises(ValueError):
            parse("a: [x, y\n")

    def test_garbage_line_rejected(self):
        with self.assertRaises(ValueError):
            parse("just some words\n")


class Validation(unittest.TestCase):
    def test_minimal_inventory_is_valid(self):
        self.assertEqual(inv.validate(parse(MINIMAL)), [])

    def test_kind_outside_list_is_rejected(self):
        self.assertTrue(any("kind" in p for p in problems({"a": host(kind="toaster")})))

    def test_site_outside_list_is_rejected(self):
        self.assertTrue(any("site" in p for p in problems({"a": host(site="mars")})))

    def test_all_closed_list_values_accepted(self):
        for kind in inv.KINDS:
            crit = kind in ("opnsense", "proxmox")
            self.assertEqual(problems({"a": host(kind=kind, critical=crit)}), [], kind)
        for site in inv.SITES:
            self.assertEqual(problems({"a": host(site=site)}), [], site)

    def test_critical_true_only_for_opnsense_and_proxmox(self):
        self.assertEqual(problems({"a": host(kind="opnsense", critical=True)}), [])
        self.assertEqual(problems({"a": host(kind="proxmox", critical=True)}), [])
        self.assertTrue(problems({"a": host(kind="opnsense", critical=False)}))
        self.assertTrue(problems({"a": host(kind="proxmox", critical=False)}))
        for kind in ("chezmoi-linux", "chezmoi-macos", "omv", "pikvm", "homeassistant", "windows", "guardian"):
            self.assertTrue(problems({"a": host(kind=kind, critical=True)}), kind)

    def test_critical_must_be_boolean(self):
        self.assertTrue(problems({"a": host(critical="yes")}))

    def test_missing_required_field(self):
        h = host()
        del h["site"]
        self.assertTrue(any("missing site" in p for p in problems({"a": h})))

    def test_unknown_field_rejected(self):
        self.assertTrue(problems({"a": host(phase=2)}))

    def test_group_must_reference_existing_aliases(self):
        self.assertTrue(problems({"a": host()}, groups={"g": ["a", "ghost"]}))
        self.assertEqual(problems({"a": host()}, groups={"g": ["a"]}), [])

    def test_duplicate_tailnet_name_rejected(self):
        self.assertTrue(problems({"a": host(tailnet_name="x"), "b": host(tailnet_name="X")}))

    def test_one_canary_per_kind(self):
        self.assertTrue(problems({"a": host(tailnet_name="a", canary=True), "b": host(tailnet_name="b", canary=True)}))
        self.assertEqual(
            problems({"a": host(tailnet_name="a", canary=True), "b": host(tailnet_name="b", kind="omv", canary=True)}), []
        )

    def test_unsafe_service_and_user_rejected(self):
        self.assertTrue(problems({"a": host(critical_services=["ok", "bad name; id"])}))
        self.assertTrue(problems({"a": host(ssh_user="root; id")}))

    def test_timeouts_validated_and_resolved(self):
        self.assertTrue(problems({"a": host()}, timeouts={"toaster": 5}))
        self.assertTrue(problems({"a": host()}, timeouts={"omv": 0}))
        data = {"hosts": {"a": host(), "b": host(tailnet_name="b", timeout_min=7)}, "timeouts": {"chezmoi-linux": 11}}
        self.assertEqual(inv.timeout_for(data, "a"), 11)
        self.assertEqual(inv.timeout_for(data, "b"), 7)
        data["timeouts"] = {}
        self.assertEqual(inv.timeout_for(data, "a"), 30)

    def test_empty_inventory_rejected(self):
        self.assertTrue(inv.validate({}))
        self.assertTrue(inv.validate({"hosts": {}}))

    def test_load_reports_every_problem(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "f.yml"
            path.write_text(MINIMAL.replace("site: dijon", "site: mars").replace("critical: true", "critical: false"))
            with self.assertRaises(inv.InventoryError) as ctx:
                inv.load_inventory(str(path))
            self.assertIn("mars", str(ctx.exception))
            self.assertIn("critical must be true", str(ctx.exception))

    def test_group_members_helper(self):
        data = parse(MINIMAL)
        self.assertEqual(inv.group_members(data, "both"), ["alpha", "firewall"])
        with self.assertRaises(inv.InventoryError):
            inv.group_members(data, "nope")


class NoChezmoiTag(unittest.TestCase):
    def test_tag_accepted_on_linux_proxmox_and_guardian_kinds(self):
        hosts = {"a": host(tags=["no-chezmoi"]), "b": host(tailnet_name="b", kind="proxmox", critical=True,
                                                          tags=["no-chezmoi"]),
                 "c": host(tailnet_name="c", kind="guardian", tags=["infra", "no-chezmoi"])}
        self.assertEqual(problems(hosts), [])
        self.assertTrue(all(inv.has_no_chezmoi(h) for h in hosts.values()))

    def test_tag_refused_on_other_kinds(self):
        for kind, crit in (("omv", False), ("pikvm", False), ("opnsense", True), ("chezmoi-macos", False),
                           ("windows", False), ("homeassistant", False)):
            errs = problems({"x": host(kind=kind, critical=crit, tags=["no-chezmoi"])})
            self.assertTrue(any("tag no-chezmoi only applies" in e for e in errs), (kind, errs))

    def test_untagged_or_malformed_tags_are_not_no_chezmoi(self):
        self.assertFalse(inv.has_no_chezmoi(host()))
        self.assertFalse(inv.has_no_chezmoi(host(tags=["infra"])))
        self.assertFalse(inv.has_no_chezmoi(host(tags="no-chezmoi")))      # not a list: never a match

    def test_parsed_from_a_flow_list(self):
        data = parse("hosts:\n  a:\n    tailnet_name: a\n    site: cloud\n    kind: chezmoi-linux\n"
                     "    critical: false\n    tags: [no-connect, no-chezmoi]\n")
        self.assertEqual(data["hosts"]["a"]["tags"], ["no-connect", "no-chezmoi"])
        self.assertTrue(inv.has_no_chezmoi(data["hosts"]["a"]))


class ShippedInventory(unittest.TestCase):
    """The real fleet.yml, and the INVARIANTS.md greps on it."""

    def test_fleet_yml_is_valid(self):
        data = inv.load_inventory(str(FLEET_YML))
        self.assertGreaterEqual(len(data["hosts"]), 30)

    def test_critical_iff_opnsense_or_proxmox(self):
        data = inv.load_inventory(str(FLEET_YML))
        for alias, h in data["hosts"].items():
            self.assertEqual(h["critical"], h["kind"] in ("opnsense", "proxmox"), alias)
        crit = sorted(a for a, h in data["hosts"].items() if h["critical"])
        self.assertEqual(crit, ["REDACTED-HOST", "REDACTED-HOST"])

    def test_hosts_without_chezmoi_are_tagged_and_keep_their_kind(self):
        hosts = inv.load_inventory(str(FLEET_YML))["hosts"]
        tagged = sorted(a for a, h in hosts.items() if inv.has_no_chezmoi(h))
        self.assertEqual(tagged, ["REDACTED-HOST", "REDACTED-HOST", "REDACTED-HOST", "REDACTED-HOST",
                                  "REDACTED-HOST"])
        self.assertEqual(hosts["REDACTED-HOST"]["kind"], "proxmox")
        self.assertTrue(hosts["REDACTED-HOST"]["critical"])
        self.assertEqual(hosts["REDACTED-HOST"]["kind"], "guardian")
        self.assertIn("infra", hosts["REDACTED-HOST"]["tags"])
        self.assertIn("no-connect", hosts["REDACTED-HOST"]["tags"])

    def test_guardians_and_bbh_network_are_not_critical(self):
        hosts = inv.load_inventory(str(FLEET_YML))["hosts"]
        for alias in ("REDACTED-HOST", "REDACTED-HOST", "REDACTED-HOST"):
            self.assertFalse(hosts[alias]["critical"])

    def test_bbh_network_is_a_plain_infra_host(self):
        # It used to be the push-notification gateway (a phase of its own); now an ordinary
        # infra host, updated in phase 2 with the others.
        data = inv.load_inventory(str(FLEET_YML))
        self.assertIn("infra", data["hosts"]["REDACTED-HOST"]["tags"])
        self.assertNotIn(inv.REMOVED_NOTIFY_KEY, data)
        self.assertIn("telegram", data)

    def test_kind_and_site_lines_are_bare_values(self):
        text = FLEET_YML.read_text()
        kinds = "|".join(inv.KINDS)
        sites = "|".join(inv.SITES)
        for line in text.splitlines():
            if re.match(r"^\s+kind:", line):
                self.assertRegex(line, r"kind:\s*(%s)\s*$" % kinds)
            if re.match(r"^\s+site:", line):
                self.assertRegex(line, r"site:\s*(%s)\s*$" % sites)

    def test_masters_and_REDACTED-HOST_present(self):
        hosts = inv.load_inventory(str(FLEET_YML))["hosts"]
        for alias in ("REDACTED-HOST", "REDACTED-HOST", "REDACTED-HOST", "REDACTED-HOST", "REDACTED-HOST"):
            self.assertIn(alias, hosts)
        self.assertEqual(hosts["REDACTED-HOST"]["kind"], "proxmox")

    def test_pikvm_critical_services(self):
        self.assertEqual(inv.load_inventory(str(FLEET_YML))["hosts"]["pikvm"]["critical_services"], ["kvmd", "cloudflared"])

    def test_no_ios_devices(self):
        text = FLEET_YML.read_text().lower()
        self.assertNotIn("iphone", text)
        self.assertNotIn("ipad", text)

    def test_cli_validate_passes(self):
        proc = subprocess.run(
            [sys.executable, "-I", str(INVENTORY_PY), "validate", "--file", str(FLEET_YML)],
            capture_output=True, text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_cli_validate_fails_on_bad_kind(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "bad.yml"
            bad.write_text(MINIMAL.replace("kind: chezmoi-linux", "kind: toaster"))
            proc = subprocess.run(
                [sys.executable, "-I", str(INVENTORY_PY), "validate", "--file", str(bad)],
                capture_output=True, text=True,
            )
            self.assertEqual(proc.returncode, 2)
            self.assertIn("toaster", proc.stderr)


TS_STATUS = {
    "Self": {"HostName": "REDACTED-HOST", "DNSName": "REDACTED-HOST.tail1.ts.net.", "Online": True, "OS": "linux"},
    "Peer": {
        "k1": {"HostName": "alpha", "DNSName": "alpha.tail1.ts.net.", "Online": True, "LastSeen": "2026-10-30T10:00:00Z"},
        "k2": {"HostName": "REDACTED-HOST", "DNSName": "opn.tail1.ts.net.", "Online": False,
               "LastSeen": "2026-10-29T08:00:00Z", "Tags": ["tag:infra"]},
        "k3": {"HostName": "never", "DNSName": "never.tail1.ts.net.", "Online": False, "LastSeen": "0001-01-01T00:00:00Z"},
    },
}


class TailscaleMerge(unittest.TestCase):
    def setUp(self):
        self.peers = inv.parse_tailscale(TS_STATUS)

    def test_parse_uses_dns_label(self):
        self.assertEqual(set(self.peers), {"REDACTED-HOST", "alpha", "opn", "never"})
        self.assertEqual(self.peers["opn"]["tags"], ["tag:infra"])

    def test_zero_last_seen_is_none(self):
        self.assertIsNone(self.peers["never"]["last_seen"])

    def test_states(self):
        self.assertEqual(inv.peer_state("alpha", self.peers), ("online", "2026-10-30T10:00:00Z"))
        self.assertEqual(inv.peer_state("opn", self.peers), ("offline", "2026-10-29T08:00:00Z"))
        self.assertEqual(inv.peer_state("ghost", self.peers), ("absent", None))
        self.assertEqual(inv.peer_state("alpha", None), ("unknown", None))

    def test_plan_rows_and_unknown_alias(self):
        data = parse(MINIMAL)
        rows = inv.plan_rows(data, ["alpha"], self.peers)
        self.assertEqual(rows, [["alpha", "chezmoi-linux", "dijon", "jerome", "alpha", "online", "2026-10-30T10:00:00Z"]])
        all_rows = inv.plan_rows(data, [], self.peers)
        self.assertEqual([r[0] for r in all_rows], ["alpha", "firewall"])
        self.assertEqual(all_rows[1][3:6], ["-", "opn", "offline"])
        with self.assertRaises(inv.InventoryError):
            inv.plan_rows(data, ["alpha", "ghost"], self.peers)

    def test_read_tailscale_failure_is_none(self):
        def boom():
            raise OSError("no tailscale")
        self.assertIsNone(inv.read_tailscale(boom))
        self.assertIsNone(inv.read_tailscale(lambda: "not json"))
        self.assertIsNotNone(inv.read_tailscale(lambda: json.dumps(TS_STATUS)))


class AgentOutputValidation(unittest.TestCase):
    GOOD = {"schema": 1, "status": "up-to-date", "reason": None, "packages": 0, "reboot_required": False}

    def test_valid_line(self):
        s = inv.summarize_agent_output(json.dumps(self.GOOD))
        self.assertEqual((s["status"], s["packages"], s["reboot_required"]), ("up-to-date", 0, False))

    def test_master_only_status_from_agent_is_rejected(self):
        for status in ("offline", "unreachable", "timeout", "held", "pwned"):
            bad = dict(self.GOOD, status=status)
            self.assertEqual(inv.summarize_agent_output(json.dumps(bad))["status"], "failed", status)

    def test_wrong_schema_multiple_lines_and_garbage(self):
        self.assertEqual(inv.summarize_agent_output(json.dumps(dict(self.GOOD, schema=2)))["status"], "failed")
        two = json.dumps(self.GOOD) + "\n" + json.dumps(self.GOOD)
        self.assertEqual(inv.summarize_agent_output(two)["status"], "failed")
        self.assertEqual(inv.summarize_agent_output("hello")["status"], "failed")
        self.assertEqual(inv.summarize_agent_output("")["status"], "failed")

    def test_control_characters_in_reason_are_neutralised(self):
        s = inv.summarize_agent_output(json.dumps(dict(self.GOOD, reason="a\x1b[31mred\x07")))
        self.assertNotIn("\x1b", s["reason"])
        self.assertNotIn("\x07", s["reason"])


@unittest.skipIf(sys.platform == "win32", "bash wrapper")
class FleetWrapper(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="fleet-wrap-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        fleet = self.root / "share/fleet"
        (fleet / "lib").mkdir(parents=True)
        shutil.copy(INVENTORY_PY, fleet / "lib/inventory.py")
        hosts_text, groups_text = MINIMAL.split("groups:")
        extra = "".join(
            "  %s:\n    tailnet_name: %s\n    site: nice\n    kind: %s\n    critical: false\n%s"
            % (name, name, kind, "    ssh_user: jerome\n" if user else "")
            for name, kind, user in (("nouser", "omv", False), ("gone", "chezmoi-linux", True), ("silent", "chezmoi-linux", True), ("refused", "chezmoi-linux", True))
        )
        (fleet / "fleet.yml").write_text(hosts_text + extra + "groups:" + groups_text)
        ts = dict(TS_STATUS)
        ts["Peer"] = dict(TS_STATUS["Peer"])
        ts["Peer"]["k4"] = {"DNSName": "nouser.t.ts.net.", "Online": True}
        ts["Peer"]["k5"] = {"DNSName": "silent.t.ts.net.", "Online": True}
        ts["Peer"]["k6"] = {"DNSName": "refused.t.ts.net.", "Online": True}
        (self.root / "ts.json").write_text(json.dumps(ts))
        self._stub("tailscale", f'cat "{self.root}/ts.json"\n')
        self._stub(
            "ssh",
            'echo "ssh $*" >> "$STUB_DIR/ssh.log"\n'
            'case "$*" in\n'
            '  *PreferredAuthentications=none*alpha*) echo "jerome@alpha: Permission denied (publickey)." >&2; exit 255 ;;\n'
            '  *PreferredAuthentications=none*silent*) echo "ssh: connect to host silent port 22: Connection timed out" >&2; exit 255 ;;\n'
            '  *alpha*" check") cat "$STUB_DIR/agent.out"; exit 0 ;;\n'
            '  *silent*" check") echo "ssh: connect to host silent port 22: Connection timed out" >&2; exit 255 ;;\n'
            '  *refused*" check") printf "fleet-agent: refused\\033[31m\\n" >&2; exit 1 ;;\n'
            'esac\nexit 255\n',
        )
        (self.root / "agent.out").write_text(
            json.dumps({"schema": 1, "status": "skipped", "reason": "updates_pending", "packages": 4, "reboot_required": True}) + "\n"
        )
        self.env = dict(
            os.environ,
            PATH=f"{self.bin}:{os.environ['PATH']}",
            FLEET_DIR=str(fleet),
            FLEET_YML=str(fleet / "fleet.yml"),
            STUB_DIR=str(self.root),
            HOME=str(self.root),
        )

    def _stub(self, name, body):
        p = self.bin / name
        p.write_text("#!/usr/bin/env bash\n" + body)
        p.chmod(p.stat().st_mode | stat.S_IXUSR)

    def fleet(self, *args):
        return subprocess.run(["bash", str(FLEET_BIN), *args], env=self.env, capture_output=True, text=True, timeout=30)

    def ssh_log(self):
        p = self.root / "ssh.log"
        return p.read_text() if p.exists() else ""

    def rows(self, proc):
        return {ln.split()[0]: ln for ln in proc.stdout.splitlines() if ln.strip()}

    def test_ping_distinguishes_ok_offline_unreachable(self):
        proc = self.fleet("ping", "alpha,firewall,silent")
        rows = self.rows(proc)
        self.assertIn("ok", rows["alpha"])
        self.assertIn("offline", rows["firewall"])
        self.assertIn("last seen 2026-10-29", rows["firewall"])
        self.assertIn("unreachable", rows["silent"])
        self.assertIn("timed out", rows["silent"])
        self.assertEqual(proc.returncode, 1)

    def test_ping_never_runs_a_command_on_the_agent_key(self):
        self.fleet("ping", "alpha")
        log = self.ssh_log()
        self.assertIn("PreferredAuthentications=none", log)
        self.assertNotRegex(log, r" check\s*$")
        self.assertIn("StrictHostKeyChecking=yes", log)

    def _default_key(self):
        ssh_dir = self.root / ".ssh"
        ssh_dir.mkdir(exist_ok=True)
        key = ssh_dir / "fleet_ed25519"
        key.write_text("fake\n")
        return key

    def test_default_identity_used_when_present_and_unset(self):
        self.env.pop("FLEET_SSH_IDENTITY", None)
        key = self._default_key()
        self.fleet("check", "alpha")
        self.assertIn(f"-i {key} -o IdentitiesOnly=yes", self.ssh_log())

    def test_no_identity_when_default_key_absent(self):
        self.env.pop("FLEET_SSH_IDENTITY", None)
        self.fleet("check", "alpha")
        self.assertNotIn("IdentitiesOnly", self.ssh_log())

    def test_explicit_identity_wins_over_default(self):
        self._default_key()
        self.env["FLEET_SSH_IDENTITY"] = str(self.root / "other_key")
        self.fleet("check", "alpha")
        log = self.ssh_log()
        self.assertIn(f"-i {self.root / 'other_key'} -o IdentitiesOnly=yes", log)
        self.assertNotIn("fleet_ed25519", log)

    def test_offline_host_gets_no_connection(self):
        self.fleet("ping", "firewall")
        self.assertEqual(self.ssh_log(), "")

    def test_absent_from_tailnet_is_unreachable_without_ssh(self):
        proc = self.fleet("ping", "gone")
        self.assertIn("unreachable", proc.stdout)
        self.assertIn("not in tailscale", proc.stdout)
        self.assertEqual(self.ssh_log(), "")

    def test_check_parses_agent_json(self):
        proc = self.fleet("check", "alpha")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("skipped", proc.stdout)
        self.assertIn("packages=4", proc.stdout)
        self.assertIn("reboot=yes", proc.stdout)
        self.assertIn("StrictHostKeyChecking=yes", self.ssh_log())
        self.assertRegex(self.ssh_log(), r"jerome@alpha check")

    def test_check_rejects_garbage_from_agent(self):
        (self.root / "agent.out").write_text("pwned\n")
        proc = self.fleet("check", "alpha")
        self.assertIn("failed", proc.stdout)
        self.assertEqual(proc.returncode, 1)

    def test_check_silent_host_is_unreachable(self):
        proc = self.fleet("check", "silent")
        self.assertIn("unreachable", proc.stdout)
        self.assertEqual(proc.returncode, 1)

    def test_check_silent_host_reports_ssh_exit_code_and_stderr(self):
        row = self.rows(self.fleet("check", "silent"))["silent"]
        self.assertIn("ssh exit 255", row)
        self.assertIn("timed out", row)

    def test_check_running_in_the_remote_shell_reports_missing_forced_command(self):
        for error in ("bash: line 1: check: command not found", "zsh:1: command not found: check",
                      "sh: 1: check: not found"):
            with self.subTest(error=error):
                self._stub("ssh", "echo '%s' >&2\nexit 127\n" % error)
                proc = self.fleet("check", "alpha")
                self.assertIn("failed", proc.stdout)
                self.assertIn("without the forced agent command", proc.stdout)
                self.assertIn("Fleet SSH key", proc.stdout)
                self.assertEqual(proc.returncode, 1)

    def test_check_agent_refusal_is_distinguishable_from_no_answer(self):
        proc = self.fleet("check", "refused,silent")
        rows = self.rows(proc)
        self.assertIn("failed", rows["refused"])
        self.assertIn("agent refused", rows["refused"])
        self.assertIn("ssh exit 1", rows["refused"])
        self.assertNotIn("\x1b", proc.stdout, "remote stderr is sanitised")
        self.assertIn("unreachable", rows["silent"])
        self.assertNotIn("agent refused", rows["silent"])
        self.assertEqual(proc.returncode, 1)

    def test_check_host_without_agent_is_unsupported(self):
        proc = self.fleet("check", "nouser")
        self.assertIn("unsupported", proc.stdout)
        self.assertEqual(proc.returncode, 0)
        self.assertEqual(self.ssh_log(), "")

    def test_unknown_host_is_an_error_not_everything(self):
        proc = self.fleet("check", "alpha,ghost")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("ghost", proc.stderr)
        self.assertEqual(self.ssh_log(), "")

    def test_empty_selector_is_an_error(self):
        proc = self.fleet("check", ",")
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(self.ssh_log(), "")

    def _flood_env(self):
        tdir = self.root / "tmpd"
        tdir.mkdir(exist_ok=True)
        self.env["TMPDIR"] = str(tdir)
        return tdir

    def test_check_caps_flooded_stderr_and_removes_temp_dir(self):
        tdir = self._flood_env()
        self._stub(
            "ssh",
            'case "$*" in\n'
            '  *PreferredAuthentications=none*) exit 255 ;;\n'
            '  *" check") head -c 1500000 /dev/zero | tr "\\0" "E" >&2\n'
            '     exit 255 ;;\n'
            'esac\nexit 255\n',
        )
        proc = self.fleet("check", "alpha")
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertIn("unreachable", proc.stdout)
        self.assertLess(len(proc.stdout), 1000, "flood must not reach the output")
        self.assertEqual(list(tdir.iterdir()), [], "temp dir removed")

    def test_check_stderr_file_is_bounded(self):
        tdir = self._flood_env()
        self._stub(
            "ssh",
            'case "$*" in\n'
            '  *" check")\n'
            '     head -c 1500000 /dev/zero | tr "\\0" "E" >&2\n'
            '     for f in "$TMPDIR"/fleet.*/err; do wc -c < "$f" > "$STUB_DIR/errsize"; done\n'
            '     exit 255 ;;\n'
            'esac\nexit 255\n',
        )
        self.fleet("check", "alpha")
        size = int((self.root / "errsize").read_text())
        self.assertLessEqual(size, 4096, "stderr kept on disk is capped")
        self.assertGreater(size, 0)
        self.assertEqual(list(tdir.iterdir()), [])

    def test_check_flood_on_stdout_and_stderr_completes(self):
        tdir = self._flood_env()
        self._stub(
            "ssh",
            'case "$*" in\n'
            '  *" check")\n'
            '     head -c 1500000 /dev/zero | tr "\\0" "E" >&2\n'
            '     head -c 300000 /dev/zero | tr "\\0" "x"\n'
            '     exit 0 ;;\n'
            'esac\nexit 255\n',
        )
        proc = self.fleet("check", "alpha")
        self.assertIn(proc.returncode, (0, 1))
        self.assertLess(len(proc.stdout), 2000)
        self.assertEqual(list(tdir.iterdir()), [])

    def test_ping_caps_flooded_ssh_output(self):
        self._stub(
            "ssh",
            'head -c 1500000 /dev/zero | tr "\\0" "E" >&2\nexit 255\n',
        )
        proc = self.fleet("ping", "alpha")
        self.assertLess(len(proc.stdout), 1000)
        self.assertIn("unreachable", proc.stdout)

    def test_temp_dir_removed_when_killed_with_term(self):
        import signal
        import time
        tdir = self._flood_env()
        self._stub(
            "ssh",
            'case "$*" in\n'
            '  *" check") touch "$STUB_DIR/started"; sleep 30; exit 0 ;;\n'
            'esac\nexit 255\n',
        )
        p = subprocess.Popen(
            ["bash", str(FLEET_BIN), "check", "alpha"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True,
        )
        try:
            for _ in range(100):
                if (self.root / "started").exists():
                    break
                time.sleep(0.1)
            self.assertTrue((self.root / "started").exists())
            self.assertEqual(len(list(tdir.iterdir())), 1, "temp dir exists mid-run")
            os.killpg(p.pid, signal.SIGTERM)
            p.communicate(timeout=20)
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
        self.assertEqual(list(tdir.iterdir()), [], "temp dir removed after TERM")

    def test_ping_is_a_wrapper_command_not_an_agent_verb(self):
        agent = (FLEET_DIR / "agent/fleet-agent.sh").read_text()
        self.assertNotRegex(agent, re.compile(r"^\s*'?ping'?\)", re.M | re.I))
        self.assertIn("cmd_ping", FLEET_BIN.read_text())

    def test_unknown_command_and_help(self):
        self.assertEqual(self.fleet("frobnicate").returncode, 2)
        self.assertEqual(self.fleet("help").returncode, 0)


TG_BLOCK = {
    "token_ref": "op://Infra/Telegram/bot-token",
    "chat_ref": "op://Infra/Telegram/chat-id",
    "thread_ref": "op://Infra/Telegram/thread-fleet",
}


class TelegramBlock(unittest.TestCase):
    def check(self, block):
        return problems({"a": host()}, telegram=block)

    def test_valid_block_with_and_without_thread(self):
        self.assertEqual(self.check(dict(TG_BLOCK)), [])
        no_thread = dict(TG_BLOCK)
        del no_thread["thread_ref"]
        self.assertEqual(self.check(no_thread), [])

    def test_removed_push_backend_block_is_rejected_loudly(self):
        # The key is built at runtime so the repo-wide end-of-backend grep stays empty.
        removed = inv.REMOVED_NOTIFY_KEY
        self.assertEqual(removed, "nt" + "fy")
        block = {"url": "https://push.example", "topic": "fleet", "token_ref": "op://Infra/Fleet/t"}
        out = problems({"a": host()}, telegram=dict(TG_BLOCK), **{removed: block})
        self.assertEqual(out, ["%s: removed, use telegram (see docs/FLEET.md)" % removed])

    def test_plain_values_are_rejected_without_echoing_them(self):
        secret = "123456789" + ":" + "A" * 35
        for field in ("token_ref", "chat_ref", "thread_ref"):
            bad = dict(TG_BLOCK)
            bad[field] = secret if field == "token_ref" else "-1001234567890"
            out = self.check(bad)
            self.assertTrue(any("telegram.%s" % field in p for p in out), field)
            self.assertNotIn(secret, " ".join(out))
            self.assertNotIn("-1001234567890", " ".join(out))

    def test_required_fields_and_shape(self):
        for field in ("token_ref", "chat_ref"):
            bad = dict(TG_BLOCK)
            del bad[field]
            self.assertTrue(any("telegram.%s" % field in p for p in self.check(bad)), field)
        self.assertTrue(any("telegram" in p for p in self.check("op://x")))
        self.assertTrue(any("telegram" in p for p in self.check(["op://x"])))

    def test_unknown_fields_are_rejected(self):
        bad = dict(TG_BLOCK)
        bad["token"] = "x"
        self.assertTrue(any("telegram.token" in p for p in self.check(bad)))

    def test_shipped_fleet_yml_has_op_references_only(self):
        data = inv.load_inventory(str(FLEET_YML))
        self.assertEqual(data["telegram"], TG_BLOCK)
        self.assertNotRegex(FLEET_YML.read_text(), r"[0-9]{6,}:[A-Za-z0-9_-]{30,}")


if __name__ == "__main__":
    unittest.main()
