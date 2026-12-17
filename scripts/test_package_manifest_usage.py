#!/usr/bin/env python3
"""CI guard: every manifest of dot_private/ is read by a registered machine.

Classification comes from package_rollout.classify_manifests (readers = the hosts
of dot_private/package-machines.json). A manifest that is an orphan, or that only
legacy keys name, must be in dot_private/package-manifest-allowlist.json with a
dated reason.
"""

import ipaddress
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import package_rollout as rollout  # noqa: E402

ALLOWLIST = "dot_private/package-manifest-allowlist.json"
REGISTRY = "dot_private/package-machines.json"
LEAK_FILES = (
    "docs/PACKAGE_ROLLOUT.md",
    "docs/PACKAGE_LAYERS.md",
    "docs/PACKAGE_MANIFEST_INVENTORY.md",
    "docs/FLEET.md",
    ALLOWLIST,
)
PRD_ROLLOUT_GLOB = "docs/tasks/infra/feature/*package-layer-rollout/rollout/*.tsv"
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TS_NET = re.compile(r"[A-Za-z0-9._-]+\.ts\.net", re.IGNORECASE)
IPV4 = re.compile(r"(?<![0-9.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![0-9])")
TELEGRAM_TOKEN = re.compile(r"[0-9]{6,}:[A-Za-z0-9_-]{30,}")
CHAT_ID = re.compile(r"-100[0-9]{6,}")
CGNAT = ipaddress.ip_network("100.64.0.0/10")


def read_allowlist(source):
    path = Path(source) / ALLOWLIST
    if not path.is_file():
        return {}, []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as error:
        return {}, ["%s: invalid JSON (%s)" % (ALLOWLIST, error)]
    files = data.get("files") if isinstance(data, dict) else None
    if data.get("version") != 1 or not isinstance(files, dict):
        return {}, ["%s: expected {\"version\": 1, \"files\": {...}}" % ALLOWLIST]
    return files, []


def allowlist_problems(source, files):
    problems = []
    for name, entry in sorted(files.items()):
        reason = entry.get("reason") if isinstance(entry, dict) else None
        decided = entry.get("decided") if isinstance(entry, dict) else None
        if not isinstance(reason, str) or not 10 <= len(reason.strip()) <= 200:
            problems.append("allowlist %s: reason must be 10-200 characters" % name)
        elif re.search(r"https?://|@|\.ts\.net", reason, re.IGNORECASE):
            problems.append("allowlist %s: reason holds a URL, '@' or tailnet name" % name)
        if not isinstance(decided, str) or not DATE.match(decided):
            problems.append("allowlist %s: decided must be YYYY-MM-DD" % name)
        if not (Path(source) / "dot_private" / name).is_file():
            problems.append("allowlist %s: file does not exist (stale entry)" % name)
    return problems


def usage_problems(source):
    """Every way the manifests of `source` break the contract, as readable lines."""
    source = Path(source)
    files, problems = read_allowlist(source)
    problems = list(problems)
    problems += allowlist_problems(source, files)
    registry = rollout.read_registry(source)
    for host, entry in sorted(registry.items()):
        if isinstance(entry, dict) and entry.get("package_profile") == "legacy":
            problems.append("registry %s: package_profile is legacy" % host)
    known = {h.casefold() for h in registry}
    for row in rollout.classify_manifests(source, []):
        name, klass = row["file"], row["class"]
        if klass in ("orphan", "legacy") and name not in files:
            problems.append("%s: %s manifest not in the allowlist" % (name, klass))
        if klass == "machine":
            for reader in row["read_by"]:
                if reader.casefold() not in known:
                    problems.append("%s: read by unregistered host %s" % (name, reader))
    return problems


def leak_problems(text, label):
    problems = []
    for match in TS_NET.findall(text):
        if match.lower() != "example-tailnet.ts.net":
            problems.append("%s: tailnet name %s" % (label, match))
    for match in IPV4.finditer(text):
        octets = [int(g) for g in match.groups()]
        if match.group(1) == "100" and all(o <= 255 for o in octets):
            if ipaddress.ip_address(match.group(0)) not in CGNAT:
                problems.append("%s: 100.x address outside 100.64.0.0/10" % label)
    if TELEGRAM_TOKEN.search(text):
        problems.append("%s: Telegram token pattern" % label)
    if CHAT_ID.search(text):
        problems.append("%s: chat id pattern" % label)
    return problems


def leak_scan(root):
    root = Path(root)
    paths = [root / name for name in LEAK_FILES] + sorted(root.glob(PRD_ROLLOUT_GLOB))
    problems = []
    for path in paths:
        if path.is_file():
            label = str(path.relative_to(root))
            problems += leak_problems(path.read_text(encoding="utf-8"), label)
    return problems


class TemporarySource(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name)
        self.private = self.source / "dot_private"
        self.private.mkdir()
        shutil.copy(ROOT / "dot_private/package-layers.json", self.private)
        self.registry({"RegMac": "base"})
        self.manifest("Brewfile_macos", 'brew "a"\n')
        self.manifest("Brewfile_package_tools", 'brew "c"\n')

    def registry(self, hosts):
        machines = {
            host: {
                "machine_profile": "mac-personal",
                "package_profile": profile,
                "target_kind": "host",
            }
            for host, profile in hosts.items()
        }
        (self.private / "package-machines.json").write_text(
            json.dumps({"version": 1, "machines": machines}), encoding="utf-8"
        )

    def manifest(self, name, text="x\n"):
        (self.private / name).write_text(text, encoding="utf-8")

    def allow(self, entries):
        (self.private / "package-manifest-allowlist.json").write_text(
            json.dumps({"version": 1, "files": entries}), encoding="utf-8"
        )


class UsageGuardTests(TemporarySource):
    def test_clean_source_passes(self):
        self.assertEqual(usage_problems(self.source), [])

    def test_unknown_orphan_fails(self):
        self.manifest("Brewfile_inconnu")
        problems = usage_problems(self.source)
        self.assertEqual(len(problems), 1)
        self.assertIn("Brewfile_inconnu", problems[0])

    def test_dated_allowlist_entry_accepts_orphan(self):
        self.manifest("Brewfile_inconnu")
        self.allow({"Brewfile_inconnu": {"reason": "kept for a later cleanup", "decided": "2026-12-17"}})
        self.assertEqual(usage_problems(self.source), [])

    def test_legacy_manifest_needs_allowlist(self):
        self.manifest("Brewfile_personal")
        self.assertTrue(any("Brewfile_personal" in p for p in usage_problems(self.source)))
        self.allow({"Brewfile_personal": {"reason": "legacy mode still in code", "decided": "2026-12-17"}})
        self.assertEqual(usage_problems(self.source), [])

    def test_control_files_never_flagged(self):
        self.manifest("Brewfile_blacklist", "not a brewfile line\n")
        self.manifest("PackageExcludes_X.json", "{}")
        self.manifest("Brewfile.tmpl", "{{ x }}")
        self.assertEqual(usage_problems(self.source), [])

    def test_machine_overlay_of_registered_host_passes(self):
        self.manifest("Brewfile_RegMac")
        self.assertEqual(usage_problems(self.source), [])

    def test_bad_allowlist_entries_fail(self):
        self.manifest("Brewfile_inconnu")
        cases = {
            "empty reason": {"reason": "", "decided": "2026-12-17"},
            "short reason": {"reason": "short", "decided": "2026-12-17"},
            "long reason": {"reason": "x" * 201, "decided": "2026-12-17"},
            "url": {"reason": "see https://example.org/page", "decided": "2026-12-17"},
            "at sign": {"reason": "ask someone@example.org later", "decided": "2026-12-17"},
            "tailnet": {"reason": "lives on box.tail1234.ts.net", "decided": "2026-12-17"},
            "bad date": {"reason": "kept for a later cleanup", "decided": "17/12/2026"},
            "no date": {"reason": "kept for a later cleanup"},
        }
        for label, entry in cases.items():
            with self.subTest(label):
                self.allow({"Brewfile_inconnu": entry})
                self.assertTrue(
                    any("allowlist Brewfile_inconnu" in p for p in usage_problems(self.source))
                )

    def test_stale_allowlist_entry_fails(self):
        self.allow({"Brewfile_gone": {"reason": "kept for a later cleanup", "decided": "2026-12-17"}})
        self.assertTrue(any("stale" in p for p in usage_problems(self.source)))

    def test_legacy_profile_host_fails(self):
        self.registry({"RegMac": "legacy"})
        self.assertTrue(any("RegMac" in p and "legacy" in p for p in usage_problems(self.source)))


class LeakTests(unittest.TestCase):
    def test_allowed_values_pass(self):
        text = "example-tailnet.ts.net 100.64.0.0/10 100.100.100.100 100.127.255.254"
        self.assertEqual(leak_problems(text, "f"), [])

    def test_tailnet_name_fails(self):
        self.assertTrue(leak_problems("host.tail1234.ts.net", "f"))

    def test_foreign_100_address_fails(self):
        self.assertTrue(leak_problems("ip 100.10.20.30 here", "f"))
        self.assertTrue(leak_problems("ip 100.128.0.1 here", "f"))

    def test_telegram_token_fails(self):
        self.assertTrue(leak_problems("123456789:" + "A" * 35, "f"))

    def test_chat_id_fails(self):
        self.assertTrue(leak_problems("chat -1001234567890", "f"))


class RealRepositoryTests(unittest.TestCase):
    def test_every_manifest_is_read_or_allowlisted(self):
        self.assertEqual(usage_problems(ROOT), [])

    def test_no_leak_in_published_files(self):
        self.assertEqual(leak_scan(ROOT), [])


if __name__ == "__main__":
    unittest.main()
