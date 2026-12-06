#!/usr/bin/env python3
"""`fleet pin-keys`: trust-on-first-use pinning of SSH host keys over Tailscale.

Nothing here contacts a host: tailscale and ssh-keyscan are injected fakes, ssh-keygen is the
real one (known_hosts lookups) working on a temporary known_hosts file. Python 3.9 stdlib only.
"""

import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / "dot_local/share/fleet/lib"
sys.path.insert(0, str(LIB))

import pin_keys  # noqa: E402

HAVE_KEYGEN = shutil.which("ssh-keygen") is not None
TAILNET = "example-tailnet.ts.net"
IPS = {"alpha": "100.64.0.11", "beta": "100.64.0.12", "gamma": "100.64.0.13", "delta": "100.64.0.14",
       "outside": "203.0.113.9"}
YML = """masters: [alpha, beta]
hosts:
  alpha:
    tailnet_name: alpha
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: j
  beta:
    tailnet_name: beta
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: j
  gamma:
    tailnet_name: gamma
    site: nice
    kind: omv
    critical: false
    ssh_user: j
  delta:
    tailnet_name: delta
    site: nice
    kind: chezmoi-linux
    critical: false
    ssh_user: j
  noagent:
    tailnet_name: noagent
    site: nice
    kind: chezmoi-linux
    critical: false
  fw:
    tailnet_name: fw
    site: nice
    kind: opnsense
    critical: true
"""


def peer(label, online=True, ip=None, dns=None):
    return {"DNSName": "%s.%s." % (dns or label, TAILNET), "HostName": label, "Online": online,
            "TailscaleIPs": [ip or IPS.get(label, "100.64.0.99"), "fd7a:115c:a1e0::1"]}


def status(*peers):
    out = {"Peer": dict(("k%d" % i, p) for i, p in enumerate(peers)), "Self": peer("alpha"),
           "CurrentTailnet": {"MagicDNSSuffix": TAILNET}}
    return out


def keygen_blob(tmp, name):
    path = Path(tmp) / name
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)], check=True)
    return Path(str(path) + ".pub").read_text().split()[1]


@unittest.skipUnless(HAVE_KEYGEN, "ssh-keygen not available")
class PinKeysTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="pin-keys-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.kh = self.tmp / "known_hosts"
        self.yml = self.tmp / "fleet.yml"
        self.yml.write_text(YML)
        self.blob1 = keygen_blob(self.tmp, "k1")
        self.blob2 = keygen_blob(self.tmp, "k2")
        self.scanned = {}            # ip -> blob the fake ssh-keyscan returns
        self.scans = []              # ips actually scanned
        self.scan_ports = []         # -p value of each scan (None = default)
        self.ssh_g = {}              # alias name -> `ssh -G` stdout (default: port 22); None = failure
        self.ts = status(peer("alpha"), peer("beta"), peer("gamma"), peer("delta"))
        self.env = {"FLEET_YML": str(self.yml), "FLEET_KNOWN_HOSTS": str(self.kh), "FLEET_HOSTNAME": "alpha",
                    "FLEET_SSH_KEYSCAN": "FAKE-keyscan", "FLEET_SSH": "FAKE-ssh", "FLEET_TAILSCALE": "FAKE-tailscale",
                    "HOME": str(self.tmp), "PATH": os.environ["PATH"]}

    def run_fake(self, argv, timeout):
        if argv[0] == "FAKE-tailscale":
            if self.ts is None:
                return 1, "", "not running"
            return 0, json.dumps(self.ts), ""
        if argv[0] == "FAKE-ssh":
            name = argv[-1].split("@")[-1]
            out = self.ssh_g.get(name, "port 22\n")
            return (0, out, "") if out is not None else (255, "", "bad config")
        if argv[0] == "FAKE-keyscan":
            ip = argv[-1]
            self.scan_ports.append(argv[argv.index("-p") + 1] if "-p" in argv else None)
            self.scans.append(ip)
            blob = self.scanned.get(ip)
            return (0, "%s ssh-ed25519 %s\n" % (ip, blob), "") if blob else (1, "", "timeout")
        p = subprocess.run(argv, capture_output=True, text=True)
        return p.returncode, p.stdout, p.stderr

    def go(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        rc = pin_keys.main(list(argv), env=self.env, run=self.run_fake, out=out, err=err)
        return rc, out.getvalue(), err.getvalue()

    def pinned_line(self, name, blob):
        return "%s ssh-ed25519 %s\n" % (name, blob)

    def test_tailscale_status_larger_than_the_agent_output_cap_is_parsed(self):
        # real run_capped path (no injected run): a 66 KB `tailscale status --json` must not be truncated
        peers = [peer("gamma", online=False)] + [peer("p%d" % i, ip="100.64.1.%d" % (i % 250)) for i in range(600)]
        raw = json.dumps(status(*peers))
        self.assertGreater(len(raw), pin_keys.orchestrate.OUT_CAP)
        fake = self.tmp / "tailscale"
        fake.write_text("#!/bin/sh\ncat %s\n" % (self.tmp / "status.json"))
        (self.tmp / "status.json").write_text(raw)
        fake.chmod(0o755)
        self.env["FLEET_TAILSCALE"] = str(fake)
        out, err = io.StringIO(), io.StringIO()
        rc = pin_keys.main(["gamma"], env=self.env, out=out, err=err)
        self.assertNotIn("unavailable", err.getvalue())
        self.assertEqual(rc, 0)
        self.assertIn("offline", out.getvalue())

    def test_unknown_host_is_pinned_under_the_ssh_target_name(self):
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertIn("gamma", out.split()[0])
        self.assertIn("pinned", out)
        self.assertEqual(self.kh.read_text(), self.pinned_line("gamma", self.blob1))
        self.assertEqual(stat.S_IMODE(self.kh.stat().st_mode), 0o600)
        # the scan went to the tailnet address, never to the name
        self.assertEqual(self.scans, [IPS["gamma"]])
        ssh = subprocess.run(["ssh-keygen", "-F", "gamma", "-f", str(self.kh)], capture_output=True, text=True)
        self.assertEqual(ssh.returncode, 0)

    def test_custom_port_scans_that_port_and_pins_bracketed_name(self):
        self.ssh_g["gamma"] = "user j\nhostname gamma\nport 42719\n"
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertIn("pinned", out)
        self.assertEqual(self.scan_ports, ["42719"])
        self.assertEqual(self.kh.read_text(), self.pinned_line("[gamma]:42719", self.blob1))
        self.assertNotIn(IPS["gamma"], out)

    def test_custom_port_already_known_is_known(self):
        self.ssh_g["gamma"] = "port 42719\n"
        self.kh.write_text(self.pinned_line("[gamma]:42719", self.blob1))
        before = self.kh.read_text()
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertEqual((rc, out.split()[1]), (0, "known"))
        self.assertEqual(self.scan_ports, ["42719"])
        self.assertEqual(self.kh.read_text(), before)

    def test_custom_port_mismatch_is_reported(self):
        self.ssh_g["gamma"] = "port 42719\n"
        self.kh.write_text(self.pinned_line("[gamma]:42719", self.blob1))
        self.scanned[IPS["gamma"]] = self.blob2
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 1)
        self.assertIn("mismatch", out)

    def test_port_22_scans_without_p_and_pins_plain_name(self):
        self.scanned[IPS["gamma"]] = self.blob1
        self.go("gamma")
        self.assertEqual(self.scan_ports, [None])
        self.assertEqual(self.kh.read_text(), self.pinned_line("gamma", self.blob1))

    def test_ssh_g_failure_falls_back_to_port_22(self):
        self.ssh_g["gamma"] = None
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertEqual(self.scan_ports, [None])
        self.assertEqual(self.kh.read_text(), self.pinned_line("gamma", self.blob1))

    def test_host_key_alias_is_honoured(self):
        self.ssh_g["gamma"] = "port 2222\nhostkeyalias gamma-alias\n"
        self.scanned[IPS["gamma"]] = self.blob1
        self.go("gamma")
        self.assertEqual(self.kh.read_text(), self.pinned_line("[gamma-alias]:2222", self.blob1))

    def test_known_key_leaves_the_file_byte_identical(self):
        content = "# mine\n" + self.pinned_line("gamma", self.blob1)
        self.kh.write_text(content)
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertIn("known", out)
        self.assertEqual(self.kh.read_text(), content)

    def test_known_non_ed25519_key_is_never_replaced_or_scanned(self):
        content = "gamma ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAABAQC7fakefakefake\n"
        self.kh.write_text(content)
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertIn("known", out)
        self.assertEqual(self.kh.read_text(), content)
        self.assertEqual(self.scans, [])

    def test_different_key_is_a_mismatch_and_nothing_is_written(self):
        content = self.pinned_line("gamma", self.blob1)
        self.kh.write_text(content)
        self.scanned[IPS["gamma"]] = self.blob2
        rc, out, _ = self.go("gamma")
        self.assertNotEqual(rc, 0)
        self.assertIn("mismatch", out)
        self.assertEqual(self.kh.read_text(), content)

    def test_offline_host_is_skipped_without_a_scan(self):
        self.ts = status(peer("alpha"), peer("gamma", online=False))
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertIn("offline", out)
        self.assertEqual(self.scans, [])
        self.assertFalse(self.kh.exists())

    def test_dns_name_mismatch_is_refused(self):
        # tailscale knows a machine whose HostName is "gamma" but whose MagicDNS name is gamma-1
        self.ts = status(peer("alpha"), peer("gamma", dns="gamma-1"))
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertIn("failed", out)
        self.assertEqual(self.scans, [])
        self.assertFalse(self.kh.exists())

    def test_shared_in_node_from_another_tailnet_is_never_pinned(self):
        other = peer("gamma")
        other["DNSName"] = "gamma.other-tailnet.ts.net."
        self.ts = status(peer("alpha"), other)
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertIn("failed", out)
        self.assertEqual(self.scans, [])
        self.assertFalse(self.kh.exists())

    def test_ambiguous_peer_is_refused(self):
        self.ts = status(peer("alpha"), peer("gamma"), peer("gamma", ip="100.64.0.77"))
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertIn("failed", out)
        self.assertIn("ambiguous", out)
        self.assertEqual(self.scans, [])
        self.assertFalse(self.kh.exists())

    def test_missing_magicdns_suffix_is_refused(self):
        del self.ts["CurrentTailnet"]
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertIn("failed", out)
        self.assertEqual(self.scans, [])

    def test_malformed_scan_line_is_bad_scan_without_traceback_or_lock_leak(self):
        orig = pin_keys.bootstrap.scan_host_key
        self.addCleanup(setattr, pin_keys.bootstrap, "scan_host_key", orig)
        pin_keys.bootstrap.scan_host_key = lambda *a, **k: "gamma ssh-ed25519"
        rc, out, err = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertIn("bad-scan", out)
        self.assertNotIn("Traceback", out + err)
        self.assertFalse(self.kh.exists())
        import fcntl
        fd = os.open(str(self.kh) + ".fleet-lock", os.O_RDWR | os.O_CREAT, 0o600) \
            if Path(str(self.kh) + ".fleet-lock").exists() else None
        if fd is not None:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # raises if leaked
            os.close(fd)

    def test_non_tailnet_address_is_never_scanned(self):
        self.ts = status(peer("alpha"), peer("gamma", ip=IPS["outside"]))
        self.ts["Peer"]["k1"]["TailscaleIPs"] = [IPS["outside"]]
        self.scanned[IPS["outside"]] = self.blob1
        rc, out, _ = self.go("gamma")
        self.assertIn("failed", out)
        self.assertEqual(self.scans, [])

    def test_scan_failure_is_reported_not_fatal(self):
        rc, out, _ = self.go("gamma")
        self.assertEqual(rc, 0)
        self.assertIn("failed", out)
        self.assertFalse(self.kh.exists())

    def test_output_never_shows_ips_or_tailnet_domain(self):
        self.scanned[IPS["gamma"]] = self.blob1
        self.scanned[IPS["delta"]] = self.blob2
        self.kh.write_text(self.pinned_line("delta", self.blob1))     # mismatch line too
        rc, out, err = self.go()
        text = out + err
        for secret in list(IPS.values()) + [TAILNET, "fd7a:"]:
            self.assertNotIn(secret, text)
        self.assertIn("mismatch", text)

    def test_default_selection_skips_hosts_fleet_does_not_ssh(self):
        for label in ("noagent", "fw"):
            self.ts["Peer"]["x" + label] = peer(label)
            self.scanned[IPS.get(label, "100.64.0.99")] = self.blob1
        rc, out, _ = self.go()
        self.assertNotIn("noagent", out)
        self.assertNotIn("fw", out.split())
        self.assertNotIn("100.64.0.99", self.scans)

    def test_tailscale_unavailable_is_a_hard_error(self):
        self.ts = None
        rc, out, err = self.go("gamma")
        self.assertEqual(rc, 2)
        self.assertIn("tailscale", err)

    def test_unknown_host_argument_is_an_error(self):
        rc, _, err = self.go("nope")
        self.assertEqual(rc, 2)
        self.assertEqual(self.scans, [])

    def test_if_master_is_a_no_op_off_the_masters(self):
        self.env["FLEET_HOSTNAME"] = "laptop"
        self.scanned[IPS["gamma"]] = self.blob1
        rc, out, err = self.go("--if-master")
        self.assertEqual((rc, out, err), (0, "", ""))
        self.assertEqual(self.scans, [])
        self.assertFalse(self.kh.exists())

    def test_if_master_runs_on_a_master_and_quiet_hides_known_lines(self):
        self.scanned[IPS["gamma"]] = self.blob1
        self.kh.write_text(self.pinned_line("beta", self.blob2))
        self.scanned[IPS["beta"]] = self.blob2
        rc, out, _ = self.go("--if-master", "--quiet")
        self.assertEqual(rc, 0)
        self.assertIn("pinned", out)
        self.assertNotIn("known", out)
        self.assertIn(self.pinned_line("gamma", self.blob1), self.kh.read_text())

    def test_if_master_exits_0_when_tailscale_keyscan_or_runner_fail(self):
        self.scanned[IPS["gamma"]] = self.blob1
        self.ts = None                                    # tailscale fails
        self.assertEqual(self.go("--if-master")[0], 0)
        self.ts = status(peer("alpha"), peer("gamma"))
        self.scanned.clear()                              # keyscan fails
        self.assertEqual(self.go("--if-master")[0], 0)
        self.kh.write_text(self.pinned_line("gamma", self.blob1))
        self.scanned[IPS["gamma"]] = self.blob2           # mismatch
        self.assertEqual(self.go("--if-master")[0], 0)

        def boom(argv, timeout):
            raise OSError("fleet exploded")
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(pin_keys.main(["--if-master"], env=self.env, run=boom, out=out, err=err), 0)
        self.assertIn("OSError", err.getvalue())

    def test_if_master_hang_is_bounded_by_the_deadline(self):
        import time
        self.env["FLEET_PINKEYS_DEADLINE"] = "0.2"
        seen = []

        def slow(argv, timeout):
            seen.append(timeout)
            if argv[0] == "FAKE-keyscan":
                time.sleep(0.3)
                return 1, "", ""
            return self.run_fake(argv, timeout)
        out, err = io.StringIO(), io.StringIO()
        t0 = time.monotonic()
        rc = pin_keys.main(["--if-master"], env=self.env, run=slow, out=out, err=err)
        self.assertEqual(rc, 0)
        self.assertLess(time.monotonic() - t0, 2)
        self.assertIn("deadline", out.getvalue())
        self.assertTrue(all(t <= 20 for t in seen))

    def test_second_run_is_idempotent(self):
        self.scanned[IPS["gamma"]] = self.blob1
        self.go("gamma")
        first = self.kh.read_text()
        rc, out, _ = self.go("gamma")
        self.assertIn("known", out)
        self.assertEqual(self.kh.read_text(), first)


class WiringTests(unittest.TestCase):
    def test_wrapper_dispatches_pin_keys_and_documents_it(self):
        wrapper = (ROOT / "dot_local/bin/executable_fleet").read_text()
        self.assertIn("pin-keys", wrapper.split("main() {")[1])
        self.assertIn("pin-keys", wrapper.split("usage() {")[1].split("EOF")[1])
        self.assertIn("pin-keys", (ROOT / "docs/FLEET.md").read_text())

    def test_wrapper_runs_pin_keys_noop_off_masters(self):
        with tempfile.TemporaryDirectory() as tmp:
            yml = Path(tmp) / "fleet.yml"
            yml.write_text(YML)
            env = dict(os.environ, FLEET_DIR=str(ROOT / "dot_local/share/fleet"), FLEET_YML=str(yml),
                       FLEET_HOSTNAME="laptop", FLEET_PYTHON=sys.executable, HOME=tmp)
            p = subprocess.run(["bash", str(ROOT / "dot_local/bin/executable_fleet"), "pin-keys", "--if-master"],
                               env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
            self.assertEqual((p.returncode, p.stdout, p.stderr), (0, "", ""))

    def test_autoupdate_hook_is_master_gated_and_never_aborts(self):
        text = (ROOT / "dot_local/bin/executable_chezmoi-autoupdate").read_text()
        line = [ln for ln in text.splitlines() if "pin-keys" in ln and not ln.lstrip().startswith("#")]
        self.assertEqual(len(line), 1, line)
        self.assertIn("--if-master", line[0])
        self.assertIn("||", line[0])
        self.assertNotIn("timeout", line[0])


if __name__ == "__main__":
    unittest.main()
