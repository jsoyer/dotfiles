#!/usr/bin/env python3
"""Secret-free probe for agent-less kinds (omv, homeassistant, pikvm, opnsense)."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dot_local/share/fleet/lib"))

import inventory as inv  # noqa: E402

NOTE = "no update info: agent-less kind"


def peers(online=True, ips=("100.64.0.7", "fd7a:115c:a1e0::7")):
    return {
        "box": {
            "online": online,
            "last_seen": "2026-12-01T10:00:00Z",
            "os": None,
            "tags": [],
            "ips": list(ips),
        }
    }


class Recorder:
    def __init__(self, ok=True):
        self.ok = ok
        self.calls = []

    def __call__(self, addr, port, timeout):
        self.calls.append((addr, port, timeout))
        return self.ok


class KindProbeTest(unittest.TestCase):
    def test_reachable_per_kind_port(self):
        for kind, port in (
            ("homeassistant", 8123),
            ("opnsense", 443),
            ("pikvm", 443),
            ("omv", 80),
            ("chezmoi-macos", 22),
            ("windows", 22),
        ):
            rec = Recorder(True)
            status, detail = inv.kind_probe(kind, "box", peers(), rec)
            self.assertEqual(status, "reachable")
            self.assertIn(NOTE, detail)
            self.assertEqual(rec.calls, [("100.64.0.7", port, 3)])

    def test_windows_falls_back_to_rdp_when_ssh_closed(self):
        tried = []

        def connect(addr, port, timeout):
            tried.append(port)
            return port == 3389

        status, detail = inv.kind_probe("windows", "box", peers(), connect)
        self.assertEqual(status, "reachable")
        self.assertIn("tcp 3389 open", detail)
        self.assertEqual(tried, [22, 3389])

    def test_unreachable(self):
        status, detail = inv.kind_probe("omv", "box", peers(), Recorder(False))
        self.assertEqual(status, "unreachable")
        self.assertIn(NOTE, detail)

    def test_offline_no_connect(self):
        rec = Recorder(True)
        status, detail = inv.kind_probe("pikvm", "box", peers(online=False), rec)
        self.assertEqual(status, "offline")
        self.assertIn("last seen 2026-12-01", detail)
        self.assertIn(NOTE, detail)
        self.assertEqual(rec.calls, [])

    def test_absent_is_unreachable_no_connect(self):
        rec = Recorder(True)
        status, _ = inv.kind_probe("pikvm", "other", peers(), rec)
        self.assertEqual(status, "unreachable")
        self.assertEqual(rec.calls, [])

    def test_unknown_kind_stays_unsupported(self):
        rec = Recorder(True)
        status, detail = inv.kind_probe("proxmox", "box", peers(), rec)
        self.assertEqual(status, "unsupported")
        self.assertEqual(detail, "no agent for kind proxmox yet")
        self.assertEqual(rec.calls, [])

    def test_no_ip_falls_back_to_name(self):
        rec = Recorder(True)
        inv.kind_probe("omv", "box", peers(ips=()), rec)
        self.assertEqual(rec.calls[0][0], "box")

    def test_agent_hosts_unchanged_in_plan_rows(self):
        data = {
            "hosts": {
                "a": {
                    "tailnet_name": "box",
                    "site": "dijon",
                    "kind": "omv",
                    "ssh_user": "root",
                }
            }
        }
        rows = inv.plan_rows(data, [], peers())
        self.assertEqual(rows[0][3], "root")
        self.assertEqual(rows[0][5], "online")

    def test_failing_connect_is_false(self):
        self.assertFalse(inv.tcp_connect("127.0.0.1", 1, 1))


if __name__ == "__main__":
    unittest.main()
