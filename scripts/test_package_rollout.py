#!/usr/bin/env python3
"""package_rollout: report x manifest matching, with temporary sources and fake hosts."""

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import package_rollout as rollout  # noqa: E402

FLEET = """version: 1
hosts:
  omv-test:
    tailnet_name: omv-test
    site: nice
    kind: omv
    critical: false
    ssh_user: tester
  laptop-a:
    tailnet_name: Laptop-A-Fake
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: tester
  mini-m6:
    tailnet_name: Fake-Mini-M6
    site: dijon
    kind: chezmoi-macos
    critical: false
    ssh_user: tester
  gone-host:
    tailnet_name: gone-host
    site: garage
    kind: chezmoi-linux
    critical: false
    ssh_user: tester
  ha-test:
    tailnet_name: ha-test
    site: garage
    kind: homeassistant
    critical: false
  vps-bare:
    tailnet_name: vps-bare
    site: cloud
    kind: chezmoi-linux
    critical: false
    ssh_user: tester
    tags: [no-chezmoi]
  bbh-guard:
    tailnet_name: bbh-guard
    site: nice
    kind: guardian
    critical: false
    ssh_user: dietpi
    tags: [infra, no-chezmoi]
  pve-bare:
    tailnet_name: pve-bare
    site: dijon
    kind: proxmox
    critical: true
    ssh_user: tester
    tags: [no-chezmoi]
  win-box:
    tailnet_name: win-box
    site: dijon
    kind: windows
    critical: false
    ssh_user: tester
"""


def make_report(
    hostname, files=None, machine=None, profile="mac-personal", current="base", **extra
):
    manager = {
        "files": list(files or []),
        "layers": {"base": [], "usage": [], "machine": machine},
        "host_file": "Brewfile_" + hostname,
        "host_file_exists": machine is not None,
        "exclude_file_exists": False,
        "installed_count": None,
    }
    report = {
        "schema": "package-report/1",
        "hostname": hostname,
        "registered": False,
        "machine_profile": profile,
        "package_profile": current,
        "legacy": current == "legacy",
        "target_kind": "host",
        "os": "darwin",
        "source_branch": None,
        "source_commit": None,
        "managers": {"brew": manager},
        "errors": [],
    }
    report.update(extra)
    return report


def write_report(directory, name, report):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (name + ".json")
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


def fingerprint(directory):
    digest = hashlib.sha256()
    for path in sorted(Path(directory).rglob("*")):
        digest.update(str(path.relative_to(directory)).encode())
        if path.is_file():
            digest.update(path.read_bytes())
    return digest.hexdigest()


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        self.private = self.source / "dot_private"
        self.private.mkdir(parents=True)
        shutil.copy(ROOT / "dot_private/package-layers.json", self.private)
        (self.private / "package-machines.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "machines": {
                        "RegMac": {
                            "machine_profile": "mac-personal",
                            "package_profile": "base",
                            "target_kind": "host",
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        self.fleet = self.root / "fleet.yml"
        self.fleet.write_text(FLEET, encoding="utf-8")
        self.tables = self.root / "tables"
        self.reports = self.root / "reports"
        self.manifest("Brewfile_macos", "brew \"a\"\nbrew \"b\"\n")
        self.manifest("Brewfile_package_tools", "brew \"c\"\n")
        self.manifest("Brewfile_usage_personal", "brew \"d\"\n")
        self.manifest("Brewfile_personal", "brew \"a\"\nbrew \"legacyonly\"\n")
        self.manifest("Brewfile_RegMac", "brew \"a\"\nbrew \"regonly\"\n")
        self.manifest("Brewfile_laptop-a", "brew \"a\"\nbrew \"laptoponly\"\n")
        self.manifest("Brewfile_stale-overlay", "brew \"a\"\nbrew \"stale1\"\nbrew \"stale2\"\n")
        self.manifest("Brewfile_gone-host-old", "brew \"gone\"\n")
        self.manifest("Brewfile_blacklist", "not a brewfile line\n")
        self.manifest("Brewfile_cu_skip_something", "whatever\n")
        self.manifest("Brewfile.tmpl", "{{ template }}\n")
        (self.private / "PackageExcludes_laptop-a.json").write_text(
            "{}", encoding="utf-8"
        )
        (self.private / "README.md").write_text("doc", encoding="utf-8")

    def manifest(self, name, text):
        (self.private / name).write_text(text, encoding="utf-8")

    def rows(self, reports=(), **kwargs):
        return {
            row["file"]: row
            for row in rollout.classify_manifests(self.source, list(reports), **kwargs)
        }

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = rollout.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def map(self, *extra):
        return self.run_cli(
            "map",
            "--reports",
            str(self.reports),
            "--table-dir",
            str(self.tables),
            "--source",
            str(self.source),
            "--fleet",
            str(self.fleet),
            *extra,
        )

    def check(self, *extra):
        return self.run_cli(
            "check",
            "--table-dir",
            str(self.tables),
            "--source",
            str(self.source),
            "--fleet",
            str(self.fleet),
            *extra,
        )

    def read_table(self, name):
        lines = (self.tables / name).read_text(encoding="utf-8").splitlines()
        header = lines[0].split("\t")
        return [dict(zip(header, line.split("\t"))) for line in lines[1:]]


class ClassifyTests(Fixture):
    def test_control_files_in_every_case(self):
        report = make_report(
            "laptop-a",
            ["Brewfile_blacklist", "Brewfile_cu_skip_something", "Brewfile_macos"],
        )
        for reports in ([], [report]):
            rows = self.rows(reports)
            for name in (
                "Brewfile_blacklist",
                "Brewfile_cu_skip_something",
                "PackageExcludes_laptop-a.json",
                "Brewfile.tmpl",
            ):
                self.assertEqual(rows[name]["class"], "control", name)
                self.assertEqual(rows[name]["proposed_action"], "keep", name)

    def test_non_manifests_are_not_listed(self):
        rows = self.rows()
        for name in (
            "README.md",
            "package-layers.json",
            "package-machines.json",
        ):
            self.assertNotIn(name, rows)

    def test_overlay_read_by_report_is_machine(self):
        report = make_report(
            "laptop-a",
            ["Brewfile_macos", "Brewfile_laptop-a"],
            machine="Brewfile_laptop-a",
        )
        rows = self.rows([report])
        self.assertEqual(rows["Brewfile_laptop-a"]["class"], "machine")
        self.assertEqual(rows["Brewfile_laptop-a"]["read_by"], ["laptop-a"])
        self.assertEqual(rows["Brewfile_laptop-a"]["proposed_action"], "keep")

    def test_unread_overlay_is_orphan_with_unique_entries(self):
        report = make_report(
            "laptop-a",
            ["Brewfile_macos", "Brewfile_laptop-a"],
            machine="Brewfile_laptop-a",
        )
        row = self.rows([report])["Brewfile_stale-overlay"]
        self.assertEqual(row["class"], "orphan")
        self.assertEqual(row["proposed_action"], "delete")
        self.assertEqual(row["read_by"], [])
        # brew a is in Brewfile_macos (read); stale1 and stale2 are unique.
        self.assertEqual(row["unique_entries"], 2)
        self.assertEqual(row["lines"], 3)

    def test_registry_alone_is_the_reader_without_reports(self):
        rows = self.rows([])
        self.assertEqual(rows["Brewfile_RegMac"]["class"], "machine")
        self.assertEqual(rows["Brewfile_RegMac"]["read_by"], ["RegMac"])
        self.assertEqual(rows["Brewfile_laptop-a"]["class"], "orphan")

    def test_registry_and_report_of_same_host_dedup_case_insensitively(self):
        report = make_report(
            "regmac", ["Brewfile_macos", "Brewfile_RegMac"], machine="Brewfile_RegMac"
        )
        row = self.rows([report])["Brewfile_RegMac"]
        self.assertEqual(row["read_by"], ["regmac"])

    def test_legacy_only_file(self):
        row = self.rows([])["Brewfile_personal"]
        self.assertEqual(row["class"], "legacy")
        self.assertEqual(row["proposed_action"], "allowlist")

    def test_layer_file_read_by_report_stays_layer_with_read_by(self):
        report = make_report("laptop-a", ["Brewfile_macos"])
        row = self.rows([report])["Brewfile_macos"]
        self.assertEqual(row["class"], "layer")
        self.assertEqual(row["read_by"], ["laptop-a", "RegMac"])
        self.assertEqual(row["proposed_action"], "keep")

    def test_legacy_file_read_by_report_stays_listed(self):
        report = make_report("laptop-a", ["Brewfile_personal"], current="legacy")
        row = self.rows([report])["Brewfile_personal"]
        self.assertEqual(row["class"], "legacy")
        self.assertEqual(row["read_by"], ["laptop-a"])

    def test_excluded_host_report_makes_no_machine_file(self):
        report = make_report(
            "laptop-a", ["Brewfile_laptop-a"], machine="Brewfile_laptop-a"
        )
        row = self.rows([report], excluded=["Laptop-A"])["Brewfile_laptop-a"]
        self.assertEqual(row["class"], "orphan")
        self.assertEqual(row["read_by"], [])

    def test_orphan_named_after_missing_report_host_is_kept(self):
        row = self.rows([], missing_hosts=["gone-host"])["Brewfile_gone-host-old"]
        self.assertEqual(row["class"], "orphan")
        self.assertEqual(row["proposed_action"], "keep")
        self.assertIn("gone-host", row["note"])
        other = self.rows([], missing_hosts=["gone-host"])["Brewfile_stale-overlay"]
        self.assertEqual(other["proposed_action"], "delete")

    def test_legacy_report_reading_host_overlay_is_machine_not_orphan(self):
        report = make_report(
            "laptop-a", ["Brewfile_macos", "Brewfile_laptop-a"], machine=None
        )
        row = self.rows([report])["Brewfile_laptop-a"]
        self.assertEqual(row["class"], "machine")
        self.assertEqual(row["proposed_action"], "keep")
        self.assertEqual(row["read_by"], ["laptop-a"])

    def test_read_file_is_never_proposed_for_deletion(self):
        report = make_report("laptop-a", ["Brewfile_stale-overlay"], machine=None)
        for row in rollout.classify_manifests(self.source, [report]):
            if row["read_by"]:
                self.assertNotEqual(row["proposed_action"], "delete", row["file"])

    def test_missing_host_matches_on_tailnet_name_and_hostname(self):
        self.manifest("Brewfile_fake-oldbox", "brew \"x\"\n")
        rows = self.rows([], missing_hosts=[("old-alias", "Fake-Oldbox.example")])
        self.assertEqual(rows["Brewfile_fake-oldbox"]["proposed_action"], "keep")
        self.assertIn("old-alias", rows["Brewfile_fake-oldbox"]["note"])

    def test_short_or_unbounded_candidate_names_do_not_match(self):
        self.manifest("Brewfile_xabcx", "brew \"x\"\n")
        cases = (
            ("go", "Brewfile_gone-host-old"),
            ("abc", "Brewfile_xabcx"),
            ("gone-ho", "Brewfile_gone-host-old"),
        )
        for candidate, name in cases:
            rows = self.rows([], missing_hosts=[candidate])
            self.assertEqual(rows[name]["proposed_action"], "delete", candidate)

    def test_unique_entries_of_a_read_file_ignores_itself(self):
        report = make_report(
            "laptop-a",
            ["Brewfile_macos", "Brewfile_laptop-a"],
            machine="Brewfile_laptop-a",
        )
        row = self.rows([report])["Brewfile_laptop-a"]
        self.assertEqual(row["unique_entries"], 1)  # laptoponly; a is in Brewfile_macos

    def test_classify_never_writes_dot_private(self):
        before = fingerprint(self.private)
        self.rows(
            [
                make_report(
                    "laptop-a", ["Brewfile_laptop-a"], machine="Brewfile_laptop-a"
                )
            ]
        )
        self.assertEqual(before, fingerprint(self.private))


class IngestTests(Fixture):
    def paste(self, text, name="paste.txt"):
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return self.run_cli("ingest", "--paste", str(path), "--out", str(self.reports))

    def test_extracts_first_object_from_terminal_noise(self):
        text = (
            "user@box ~ % package-plan report --json\n"
            + json.dumps(make_report("laptop-a"))
            + "\nuser@box ~ % \n"
        )
        code, out, err = self.paste(text)
        self.assertEqual(code, 0, err)
        target = self.reports / "laptop-a.json"
        self.assertTrue(target.is_file())
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(json.loads(target.read_text())["hostname"], "laptop-a")

    def test_unsafe_hostnames_are_refused(self):
        for bad in ("../x", "a/b", "", "x" * 64, "a b"):
            code, _, err = self.paste(json.dumps(make_report(bad)), "bad.txt")
            self.assertNotEqual(code, 0, bad)
        self.assertFalse(self.reports.exists() and any(self.reports.rglob("*")))
        self.assertFalse((self.root / "x.json").exists())

    def test_report_with_installed_is_refused(self):
        report = make_report("laptop-a")
        report["managers"]["brew"]["installed"] = ["brew:a"]
        code, _, err = self.paste(json.dumps(report))
        self.assertNotEqual(code, 0)
        self.assertIn("installed", err)
        self.assertFalse((self.reports / "laptop-a.json").exists())

    def test_no_json_object_or_wrong_schema_is_refused(self):
        self.assertNotEqual(self.paste("nothing here")[0], 0)
        self.assertNotEqual(self.paste('{"schema": "other/1", "hostname": "x"}')[0], 0)


    def test_leading_unrelated_json_object_is_skipped(self):
        text = '{"level": "info"}\n{"schema": "other/1"}\n' + json.dumps(
            make_report("laptop-a")
        )
        code, _, err = self.paste(text)
        self.assertEqual(code, 0, err)
        self.assertTrue((self.reports / "laptop-a.json").is_file())

    def test_package_report_wrapper_is_accepted(self):
        code, _, err = self.paste(json.dumps({"package_report": make_report("laptop-a")}))
        self.assertEqual(code, 0, err)

    def test_ingest_refuses_out_inside_dot_private(self):
        path = self.root / "p.txt"
        path.write_text(json.dumps(make_report("laptop-a")), encoding="utf-8")
        for sub in ("", "refused-sub"):
            target = rollout.ROOT / "dot_private" / sub
            code, _, err = self.run_cli(
                "ingest", "--paste", str(path), "--out", str(target)
            )
            self.assertEqual(code, 2, err)
            self.assertIn("dot_private", err)
        self.assertFalse((rollout.ROOT / "dot_private/refused-sub").exists())
        self.assertFalse((rollout.ROOT / "dot_private/laptop-a.json").exists())


class ValidateReportTests(unittest.TestCase):
    def test_validator_internals_still_exist(self):
        self.assertTrue(callable(rollout.schema._package_report))
        self.assertTrue(issubclass(rollout.schema._Invalid, Exception))

    def test_unexpected_validator_errors_become_rollout_errors(self):
        for error in (KeyError("k"), TypeError("t"), ValueError("v")):
            with mock.patch.object(
                rollout.schema, "_package_report", side_effect=error
            ):
                with self.assertRaises(rollout.RolloutError):
                    rollout.validate_report(make_report("laptop-a"))


class ReportsFixture(Fixture):
    def setUp(self):
        super().setUp()
        stamp = self.reports / "20260101T000000Z"
        write_report(
            stamp,
            "omv-test",
            make_report(
                "omv-test", ["Brewfile_brew_only"], profile="rpi", current="legacy"
            ),
        )
        write_report(
            stamp,
            "laptop-a",
            make_report(
                "laptop-a",
                ["Brewfile_macos", "Brewfile_laptop-a"],
                machine="Brewfile_laptop-a",
                profile="fedora-desktop",
            ),
        )

    def hosts(self):
        return {
            row["fleet_alias"] or row["hostname"]: row
            for row in self.read_table("hosts.tsv")
        }



class MapTests(ReportsFixture):
    def test_hosts_table_sources_and_proposals(self):
        code, _, err = self.map()
        self.assertEqual(code, 0, err)
        hosts = self.hosts()
        self.assertEqual(hosts["omv-test"]["source"], "fleet")
        self.assertEqual(hosts["omv-test"]["proposed_usage"], "server")
        self.assertEqual(hosts["omv-test"]["validated"], "no")
        self.assertEqual(hosts["omv-test"]["current_profile"], "legacy")
        self.assertEqual(hosts["laptop-a"]["proposed_usage"], "")
        self.assertIn("à décider", hosts["laptop-a"]["note"])
        self.assertEqual(hosts["gone-host"]["source"], "missing-report")
        self.assertEqual(hosts["ha-test"]["source"], "no-chezmoi")
        self.assertEqual(hosts["ha-test"]["proposed_usage"], "server")
        self.assertEqual(hosts["mini-m6"]["source"], "missing-report")
        for alias in ("vps-bare", "bbh-guard", "pve-bare"):     # tag no-chezmoi: never waited for
            self.assertEqual(hosts[alias]["source"], "no-chezmoi", alias)
            self.assertEqual(hosts[alias]["note"].count("fleet packages"), 0, alias)
        self.assertEqual(hosts["win-box"]["proposed_usage"], "personal")

    def test_usage_rules(self):
        cases = [
            ({"names": ["omv-x"]}, "server"),
            ({"names": ["ha-x"]}, "server"),
            ({"names": ["pikvm"]}, "server"),
            ({"names": ["bbh-x"]}, "server"),
            ({"names": ["opnsense-test"]}, "server"),
            ({"names": ["x"], "kind": "guardian"}, "server"),
            ({"names": ["x"], "kind": "proxmox"}, "server"),
            ({"names": ["x"], "machine_profile": "ubuntu-server"}, "server"),
            ({"names": ["x"], "machine_profile": "mac-personal"}, "personal"),
            ({"names": ["x"], "machine_profile": "mac-pro"}, "professional"),
            ({"names": ["x"], "machine_profile": "windows"}, "personal"),
            ({"names": ["x"], "kind": "windows"}, "personal"),
            ({"names": ["x"], "machine_profile": "rpi"}, "server"),
            ({"names": ["x"], "machine_profile": "fedora-desktop"}, ""),
        ]
        for kwargs, expected in cases:
            self.assertEqual(rollout.propose_usage(**kwargs), expected, kwargs)

    def test_manifest_table_has_every_manifest_once(self):
        self.map()
        files = [row["file"] for row in self.read_table("manifests.tsv")]
        self.assertEqual(files, sorted(files))
        self.assertEqual(len(files), len(set(files)))
        self.assertIn("Brewfile.tmpl", files)
        self.assertIn("PackageExcludes_laptop-a.json", files)
        rows = {row["file"]: row for row in self.read_table("manifests.tsv")}
        self.assertEqual(rows["Brewfile_laptop-a"]["class"], "machine")
        self.assertEqual(rows["Brewfile_gone-host-old"]["proposed_action"], "keep")
        self.assertEqual(rows["Brewfile_stale-overlay"]["proposed_action"], "delete")

    def test_most_recent_report_wins_with_suffix_and_stderr_path(self):
        write_report(
            self.reports / "20260102T000000Z",
            "laptop-a",
            make_report("laptop-a", ["Brewfile_macos"], current="personal"),
        )
        write_report(
            self.reports / "20260102T000000Z-2",
            "laptop-a",
            make_report("laptop-a", ["Brewfile_macos"], current="professional"),
        )
        write_report(
            self.reports / "20260101T235959Z",
            "laptop-a",
            make_report("laptop-a", ["Brewfile_macos"], current="legacy"),
        )
        code, _, err = self.map()
        self.assertEqual(code, 0, err)
        self.assertEqual(self.hosts()["laptop-a"]["current_profile"], "professional")
        self.assertIn("20260102T000000Z-2", err)

    def test_mtime_breaks_ties(self):
        # Directories without a UTC stamp tie on the timestamp key: mtime decides.
        old = write_report(
            self.reports / "pasted-1", "laptop-a", make_report("laptop-a", current="personal")
        )
        new = write_report(
            self.reports / "pasted-2", "laptop-a", make_report("laptop-a", current="professional")
        )
        os.utime(str(old), (9000, 9000))
        os.utime(str(new), (5000, 5000))
        shutil.rmtree(str(self.reports / "20260101T000000Z"))
        self.map()
        self.assertEqual(self.hosts()["laptop-a"]["current_profile"], "personal")
        os.utime(str(old), (1000, 1000))
        self.map()
        self.assertEqual(self.hosts()["laptop-a"]["current_profile"], "professional")


    def test_hostname_differing_from_alias_is_noted_and_matched(self):
        write_report(
            self.root / "pasted",
            "Laptop-A-Fake",
            make_report("Laptop-A-Fake", current="personal"),
        )
        shutil.rmtree(str(self.reports / "20260101T000000Z"))
        shutil.copytree(str(self.root / "pasted"), str(self.reports / "pasted"))
        self.map()
        row = self.hosts()["laptop-a"]
        self.assertEqual(row["source"], "manual")
        self.assertEqual(row["hostname"], "Laptop-A-Fake")
        self.assertIn("alias", row["note"])

    def test_pasted_alias_file_with_unrelated_hostname_is_noted(self):
        shutil.rmtree(str(self.reports / "20260101T000000Z"))
        write_report(self.reports / "pasted", "laptop-a", make_report("Somebody-Else"))
        self.map()
        row = self.hosts()["laptop-a"]
        self.assertEqual(row["hostname"], "Somebody-Else")
        self.assertEqual(row["source"], "manual")
        self.assertEqual(row["note"].count("stem != hostname"), 1)
        self.assertNotIn("!= alias", row["note"])

    def test_pasted_alias_file_with_tailnet_hostname_has_no_stem_note(self):
        shutil.rmtree(str(self.reports / "20260101T000000Z"))
        write_report(self.reports / "pasted", "laptop-a", make_report("Laptop-A-Fake"))
        self.map()
        self.assertNotIn("stem != hostname", self.hosts()["laptop-a"]["note"])

    def test_map_refuses_table_dir_inside_dot_private(self):
        for sub in ("", "refused-tables"):
            self.tables = self.private / sub if sub else self.private
            before = fingerprint(self.private)
            code, _, err = self.map()
            self.assertEqual(code, 2, err)
            self.assertIn("dot_private", err)
            self.assertEqual(before, fingerprint(self.private))

    def test_map_reports_dropped_rows_on_stderr(self):
        self.map()
        path = self.tables / "hosts.tsv"
        lines = path.read_text(encoding="utf-8").splitlines()
        out = []
        for line in lines:
            cells = line.split("\t")
            if cells[1] == "omv-test":
                cells[6] = "yes"
            out.append("\t".join(cells))
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        self.fleet.write_text(
            FLEET.replace("  omv-test:", "  omv-gone:"), encoding="utf-8"
        )
        shutil.rmtree(str(self.reports / "20260101T000000Z"))
        code, _, err = self.map()
        self.assertEqual(code, 0, err)
        self.assertIn("dropped", err)
        self.assertIn("omv-test", err)
        self.assertIn("validated=yes", err)

    def test_unmatched_report_is_manual_without_alias(self):
        write_report(
            self.reports / "pasted",
            "Stranger",
            make_report("Stranger", profile="mac-pro"),
        )
        self.map()
        row = [r for r in self.read_table("hosts.tsv") if r["hostname"] == "Stranger"][
            0
        ]
        self.assertEqual(row["source"], "manual")
        self.assertEqual(row["fleet_alias"], "")
        self.assertEqual(row["proposed_usage"], "professional")

    def test_same_host_fleet_and_manual_report_is_one_row(self):
        write_report(
            self.reports / "pasted",
            "laptop-a",
            make_report("laptop-a", current="personal"),
        )
        self.map()
        rows = [
            r for r in self.read_table("hosts.tsv") if r["fleet_alias"] == "laptop-a"
        ]
        self.assertEqual(len(rows), 1)

    def test_rerun_is_byte_identical_and_validated_survives(self):
        self.map()
        text = (self.tables / "hosts.tsv").read_text(encoding="utf-8")
        mtext = (self.tables / "manifests.tsv").read_text(encoding="utf-8")
        edited = []
        for line in text.splitlines():
            cols = line.split("\t")
            if cols[1] == "omv-test":
                cols[6] = "yes"
                cols[7] = "ok à moi"
            edited.append("\t".join(cols))
        (self.tables / "hosts.tsv").write_text(
            "\n".join(edited) + "\n", encoding="utf-8"
        )
        self.map()
        first = (self.tables / "hosts.tsv").read_bytes()
        self.map()
        self.assertEqual(first, (self.tables / "hosts.tsv").read_bytes())
        self.assertEqual(
            mtext, (self.tables / "manifests.tsv").read_text(encoding="utf-8")
        )
        row = self.hosts()["omv-test"]
        self.assertEqual((row["validated"], row["note"]), ("yes", "ok à moi"))

    def test_untouched_rerun_changes_no_byte(self):
        self.map()
        before = {
            n: (self.tables / n).read_bytes() for n in ("hosts.tsv", "manifests.tsv")
        }
        self.map()
        after = {
            n: (self.tables / n).read_bytes() for n in ("hosts.tsv", "manifests.tsv")
        }
        self.assertEqual(before, after)

    def test_validated_row_resets_when_computed_columns_change(self):
        self.map()
        path = self.tables / "manifests.tsv"
        lines = path.read_text(encoding="utf-8").splitlines()
        out = []
        for line in lines:
            cols = line.split("\t")
            if cols[0] == "Brewfile_laptop-a":
                cols[6] = "yes"
            out.append("\t".join(cols))
        path.write_text("\n".join(out) + "\n", encoding="utf-8")
        (self.reports / "20260101T000000Z" / "laptop-a.json").unlink()
        self.map()
        row = {r["file"]: r for r in self.read_table("manifests.tsv")}[
            "Brewfile_laptop-a"
        ]
        self.assertEqual(row["validated"], "no")
        self.assertIn("changé:", row["note"])
        self.assertIn("class", row["note"])

    def test_excluded_host_in_table_stops_machine_class(self):
        self.map()
        path = self.tables / "hosts.tsv"
        lines = []
        for line in path.read_text(encoding="utf-8").splitlines():
            cols = line.split("\t")
            if cols[1] == "laptop-a":
                cols[5] = "exclude"
            lines.append("\t".join(cols))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        self.map()
        row = {r["file"]: r for r in self.read_table("manifests.tsv")}[
            "Brewfile_laptop-a"
        ]
        self.assertEqual(row["class"], "orphan")

    def test_map_never_writes_dot_private(self):
        before = fingerprint(self.private)
        self.map()
        self.assertEqual(before, fingerprint(self.private))

    def test_invalid_report_file_is_reported_not_silent(self):
        (self.reports / "20260101T000000Z" / "broken.json").write_text(
            "{nope", encoding="utf-8"
        )
        code, _, err = self.map()
        self.assertIn("broken.json", err)


class CheckTests(ReportsFixture):
    def validate_all(self):
        for name in ("hosts.tsv", "manifests.tsv"):
            path = self.tables / name
            lines = path.read_text(encoding="utf-8").splitlines()
            out = [lines[0]]
            for line in lines[1:]:
                cols = line.split("\t")
                cols[6] = "yes"
                if name == "hosts.tsv" and not cols[5]:
                    cols[5] = "personal"
                out.append("\t".join(cols))
            path.write_text("\n".join(out) + "\n", encoding="utf-8")

    def rewrite(self, name, column, match, value, key=0):
        path = self.tables / name
        header = path.read_text(encoding="utf-8").splitlines()[0].split("\t")
        index = header.index(column)
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            cols = line.split("\t")
            if cols[key] == match:
                cols[index] = value
            out.append("\t".join(cols))
        path.write_text("\n".join(out) + "\n", encoding="utf-8")

    def test_fresh_tables_are_valid_but_not_validated(self):
        self.map()
        self.assertEqual(self.check()[0], 0)
        code, _, err = self.check("--require-validated")
        self.assertEqual(code, 1)
        self.assertIn("validated", err)

    def test_all_validated_passes_require_validated(self):
        self.map()
        self.validate_all()
        code, _, err = self.check("--require-validated")
        self.assertEqual(code, 0, err)

    def test_missing_or_duplicated_manifest_row_fails(self):
        self.map()
        path = self.tables / "manifests.tsv"
        lines = path.read_text(encoding="utf-8").splitlines()
        path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
        self.assertEqual(self.check()[0], 1)
        path.write_text("\n".join(lines + [lines[1]]) + "\n", encoding="utf-8")
        self.assertEqual(self.check()[0], 1)

    def test_bad_vocabularies_fail(self):
        self.map()
        self.rewrite("hosts.tsv", "source", "omv-test", "bogus", key=1)
        self.assertEqual(self.check()[0], 1)
        self.map()
        self.rewrite("hosts.tsv", "source", "omv-test", "fleet", key=1)
        self.rewrite("hosts.tsv", "proposed_usage", "omv-test", "kernel", key=1)
        self.assertEqual(self.check()[0], 1)

    def test_bad_header_fails(self):
        self.map()
        path = self.tables / "hosts.tsv"
        path.write_text(
            path.read_text(encoding="utf-8").replace("hostname", "host", 1),
            encoding="utf-8",
        )
        self.assertEqual(self.check()[0], 1)

    def test_base_for_fleet_host_with_ssh_user_needs_base_ok(self):
        self.map()
        self.rewrite("hosts.tsv", "proposed_usage", "omv-test", "base", key=1)
        code, _, err = self.check()
        self.assertEqual(code, 1)
        self.assertIn("base-ok", err)
        self.rewrite(
            "hosts.tsv", "note", "omv-test", "base-ok: minimal by choice", key=1
        )
        self.assertEqual(self.check()[0], 0)

    def test_base_for_unknown_host_is_fine(self):
        write_report(self.reports / "pasted", "Stranger", make_report("Stranger"))
        self.map()
        self.rewrite("hosts.tsv", "proposed_usage", "Stranger", "base")
        self.assertEqual(self.check()[0], 0)

    def test_sensitive_patterns_are_rejected(self):
        for secret in (
            "host.tail1234.ts.net",
            "100.64.1.2",
            "me@box",
            "123456789:" + "A" * 35,
            "-1001234567890",
        ):
            self.map()
            self.rewrite("hosts.tsv", "note", "omv-test", "leak " + secret, key=1)
            code, _, err = self.check()
            self.assertEqual(code, 1, secret)
            self.assertNotIn(secret, err)
            self.map()
            self.rewrite("hosts.tsv", "note", "omv-test", "", key=1)

    def test_trailing_blank_lines_are_tolerated(self):
        self.map()
        for name in ("hosts.tsv", "manifests.tsv"):
            path = self.tables / name
            path.write_text(path.read_text(encoding="utf-8") + "\n\n", encoding="utf-8")
        self.assertEqual(self.check()[0], 0)
        self.assertEqual(self.map()[0], 0)

    def test_ordinary_numbers_are_not_flagged(self):
        self.map()
        self.rewrite(
            "hosts.tsv", "note", "omv-test", "version 100.2 et 1000 lignes", key=1
        )
        self.assertEqual(self.check()[0], 0)


EXPECTED_LAPTOP = [
    "Brewfile_macos",
    "Brewfile_package_tools",
    "Brewfile_usage_personal",
    "Brewfile_laptop-a",
]


class VerifyFixture(Fixture):
    """hosts.tsv written by hand: laptop-a validated for `personal`, reports in a run dir."""

    def setUp(self):
        super().setUp()
        self.run_dir = self.reports / "20260101T000000Z"
        self.set_hosts([self.host_row()])
        self.good_report()

    def host_row(self, **override):
        row = {
            "hostname": "laptop-a",
            "fleet_alias": "laptop-a",
            "source": "fleet",
            "machine_profile": "mac-personal",
            "current_profile": "legacy",
            "proposed_usage": "personal",
            "validated": "yes",
            "note": "",
        }
        row.update(override)
        return row

    def set_hosts(self, rows):
        self.tables.mkdir(parents=True, exist_ok=True)
        (self.tables / "hosts.tsv").write_text(
            rollout.render_table(rollout.HOST_COLUMNS, rows), encoding="utf-8"
        )

    def good_report(self, name="laptop-a", **extra):
        fields = dict(
            registered=True,
            source_branch="main",
            current="personal",
            profile="mac-personal",
        )
        fields.update(extra)
        report = make_report(name, EXPECTED_LAPTOP, machine="Brewfile_laptop-a", **fields)
        return write_report(self.run_dir, name, report)

    def verify(self):
        return self.run_cli(
            "verify",
            "--reports",
            str(self.reports),
            "--table-dir",
            str(self.tables),
            "--source",
            str(self.source),
            "--fleet",
            str(self.fleet),
        )

    def expect(self, host="laptop-a"):
        return self.run_cli(
            "expect",
            "--host",
            host,
            "--table-dir",
            str(self.tables),
            "--source",
            str(self.source),
        )


class ExpectTests(VerifyFixture):
    def test_expected_files_use_the_validated_usage(self):
        code, out, _ = self.expect()
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), {"brew": EXPECTED_LAPTOP})
        self.assertEqual(out, json.dumps(json.loads(out), indent=2, sort_keys=True) + "\n")

    def test_usage_changes_the_expected_files(self):
        self.set_hosts([self.host_row(proposed_usage="base")])
        files = json.loads(self.expect()[1])["brew"]
        self.assertEqual(files, ["Brewfile_macos", "Brewfile_package_tools", "Brewfile_laptop-a"])

    def test_unknown_not_validated_or_excluded_host_is_refused(self):
        self.assertEqual(self.expect("nobody")[0], 1)
        self.set_hosts([self.host_row(validated="no")])
        code, out, err = self.expect()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("not validated", err)
        self.set_hosts([self.host_row(proposed_usage="exclude")])
        self.assertEqual(self.expect()[0], 1)
        self.set_hosts([self.host_row(proposed_usage="")])
        self.assertEqual(self.expect()[0], 1)

    def test_machine_profile_falls_back_to_registry(self):
        self.set_hosts(
            [self.host_row(hostname="RegMac", fleet_alias="", machine_profile="")]
        )
        files = json.loads(self.expect("RegMac")[1])["brew"]
        self.assertEqual(files[:3], EXPECTED_LAPTOP[:3])
        self.assertIn("Brewfile_RegMac", files)


class VerifyTests(VerifyFixture):
    def test_conforming_host_is_ok(self):
        code, out, _ = self.verify()
        self.assertEqual((code, out), (0, "OK laptop-a\n"))

    def test_legacy_host_fails(self):
        self.good_report(current="legacy")
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("FAIL laptop-a", out)
        self.assertIn("legacy", out)

    def test_unregistered_host_fails(self):
        self.good_report(registered=False)
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("unregistered-report", out)

    def test_wrong_branch_fails(self):
        for branch in ("pkg/rollout-wave-0", None):
            self.good_report(source_branch=branch)
            code, out, _ = self.verify()
            self.assertEqual(code, 1)
            self.assertIn("wrong-branch", out)

    def test_profile_mismatch_fails(self):
        self.good_report(current="base")
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("profile-mismatch", out)

    def test_files_read_differ_from_expected(self):
        write_report(
            self.run_dir,
            "laptop-a",
            make_report(
                "laptop-a",
                EXPECTED_LAPTOP[:-1],
                profile="mac-personal",
                current="personal",
                registered=True,
                source_branch="main",
            ),
        )
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("files-differ", out)

    def test_not_validated_row_fails(self):
        self.set_hosts([self.host_row(validated="no")])
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertEqual(out, "FAIL laptop-a not-validated\n")

    def test_missing_report_fails(self):
        self.set_hosts(
            [self.host_row(), self.host_row(hostname="mini-m6", fleet_alias="mini-m6")]
        )
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("OK laptop-a", out)
        self.assertIn("FAIL mini-m6 missing-report", out)

    def test_excluded_and_unreported_sources_are_skipped(self):
        self.set_hosts(
            [
                self.host_row(),
                self.host_row(hostname="win-box", fleet_alias="win-box", proposed_usage="exclude"),
                self.host_row(hostname="gone-host", fleet_alias="gone-host", source="missing-report"),
                self.host_row(hostname="ha-test", fleet_alias="ha-test", source="no-chezmoi"),
            ]
        )
        code, out, _ = self.verify()
        self.assertEqual((code, out), (0, "OK laptop-a\n"))

    def test_forced_no_report_waiver_is_explicit_and_lapses_with_a_report(self):
        forced = self.host_row(
            hostname="forced-mac",
            fleet_alias="forced-mac",
            source="missing-report",
            note="forced-no-report D31",
        )
        self.set_hosts([self.host_row(), forced])
        code, out, _ = self.verify()
        self.assertEqual(code, 0)
        self.assertIn("WAIVED forced-mac forced-no-report", out)
        # Without the explicit note a missing-report host stays silently skipped
        # (unchanged behaviour) and nothing is waived.
        self.set_hosts([self.host_row(), dict(forced, note="")])
        self.assertNotIn("WAIVED", self.verify()[1])
        # Once the host has a real report (source manual) the waiver no longer
        # applies: the normal gates (not-validated, files-differ...) run again.
        self.set_hosts([self.host_row(), dict(forced, source="manual", validated="no")])
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("FAIL forced-mac not-validated", out)

    def test_forced_waiver_is_refused_on_other_rows(self):
        for override in (
            {"source": "fleet"},
            {"source": "missing-report", "proposed_usage": "exclude"},
            {"source": "missing-report", "proposed_usage": ""},
        ):
            self.set_hosts(
                [
                    self.host_row(
                        hostname="forced-mac",
                        fleet_alias="forced-mac",
                        note="forced-no-report",
                        **override
                    )
                ]
            )
            code, _, err = self.check()
            self.assertEqual(code, 1, override)
            self.assertIn("forced-no-report needs", err)

    def test_unregistered_report_of_unlisted_host_fails(self):
        write_report(
            self.run_dir, "stranger", make_report("stranger", registered=False)
        )
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("FAIL stranger unregistered-report", out)

    def test_unregistered_report_of_excluded_host_is_tolerated(self):
        self.set_hosts(
            [
                self.host_row(),
                self.host_row(hostname="win-box", fleet_alias="win-box", proposed_usage="exclude"),
            ]
        )
        write_report(self.run_dir, "win-box", make_report("win-box", registered=False))
        code, out, _ = self.verify()
        self.assertEqual((code, out), (0, "OK laptop-a\n"))

    def test_one_line_per_host_and_exit_1_on_any_fail(self):
        self.set_hosts(
            [
                self.host_row(),
                self.host_row(hostname="mini-m6", fleet_alias="mini-m6", validated="no"),
            ]
        )
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertEqual(len(out.splitlines()), 2)

    def test_report_missing_keys_fails_without_traceback(self):
        row = self.host_row()
        for missing in (
            "legacy",
            "package_profile",
            "registered",
            "source_branch",
            "machine_profile",
            "managers",
        ):
            report = make_report("laptop-a", EXPECTED_LAPTOP, current="personal")
            del report[missing]
            candidate = {"report": report, "identity": "laptop-a"}
            reasons = rollout._verify_host(row, candidate, self.source, rollout.read_registry(self.source))
            self.assertTrue(reasons, missing)
        bare = {"report": {}, "identity": "laptop-a"}
        self.assertTrue(rollout._verify_host(row, bare, self.source, {}))

    def test_none_optional_fields_fail_cleanly(self):
        self.good_report(source_branch=None, machine_profile=None, package_profile=None)
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("FAIL laptop-a", out)

    def test_expect_failure_reason_is_a_fixed_token(self):
        self.set_hosts([self.host_row(machine_profile="")])
        self.good_report(machine_profile=None)
        code, out, err = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("expect-failed", out)
        self.assertNotIn("(", out)
        self.assertIn("unknown machine_profile", err)

    def test_hostname_case_difference_is_ok(self):
        write_report(
            self.run_dir,
            "laptop-a",
            dict(self.make_good(), hostname="LAPTOP-A"),
        )
        self.set_hosts([self.host_row(fleet_alias="LAPTOP-A")])
        code, out, _ = self.verify()
        self.assertEqual((code, out), (0, "OK LAPTOP-A\n"))

    def make_good(self):
        return make_report(
            "laptop-a",
            EXPECTED_LAPTOP,
            machine="Brewfile_laptop-a",
            registered=True,
            source_branch="main",
            current="personal",
        )

    def test_expect_and_verify_use_the_table_hostname(self):
        # the machine overlay file name comes from hosts.tsv for both commands
        write_report(
            self.run_dir, "laptop-a", dict(self.make_good(), hostname="Other-Name")
        )
        code, out, _ = self.verify()
        self.assertEqual((code, out), (0, "OK laptop-a\n"))
        self.assertEqual(json.loads(self.expect()[1])["brew"], EXPECTED_LAPTOP)

    def test_report_stem_is_the_alias_even_with_another_hostname(self):
        shutil.rmtree(str(self.run_dir))
        write_report(
            self.reports / "pasted",
            "laptop-a",
            dict(self.make_good(), hostname="Somebody-Else"),
        )
        code, out, _ = self.verify()
        self.assertEqual((code, out), (0, "OK laptop-a\n"))

    def test_duplicate_reports_latest_run_wins(self):
        write_report(
            self.reports / "20250101T000000Z", "laptop-a", make_report("laptop-a", current="legacy")
        )
        self.assertEqual(self.verify()[0], 0)
        write_report(
            self.reports / "20270101T000000Z", "laptop-a", make_report("laptop-a", current="legacy")
        )
        code, out, _ = self.verify()
        self.assertEqual(code, 1)
        self.assertIn("legacy", out)

    def test_missing_table_is_an_error(self):
        (self.tables / "hosts.tsv").unlink()
        code, out, err = self.verify()
        self.assertEqual((code, out), (1, ""))
        self.assertIn("hosts.tsv", err)


def installed_report(hostname="laptop-a", **managers):
    report = make_report(hostname)
    report["managers"] = {
        name: dict(report["managers"]["brew"], installed=list(items))
        for name, items in managers.items()
    }
    return report


class DiffInstalledTests(Fixture):
    def diff(self, before, after):
        paths = []
        for name, report in (("avant", before), ("apres", after)):
            path = self.root / (name + ".json")
            path.write_text(json.dumps(report), encoding="utf-8")
            paths.append(str(path))
        return self.run_cli("diff-installed", *paths)

    def test_loss_exits_1_and_names_each_identity(self):
        code, out, _ = self.diff(
            installed_report(brew=["a", "b", "c"]), installed_report(brew=["a"])
        )
        self.assertEqual(code, 1)
        self.assertEqual(out.splitlines(), ["brew: b", "brew: c"])

    def test_loss_names_the_manager(self):
        code, out, _ = self.diff(
            installed_report(brew=["a"], flatpak=["f1", "f2"]),
            installed_report(brew=["a"], flatpak=["f2"]),
        )
        self.assertEqual((code, out), (1, "flatpak: f1\n"))

    def test_additions_only_are_counted_not_listed(self):
        code, out, err = self.diff(
            installed_report(brew=["a"]), installed_report(brew=["a", "x", "y"])
        )
        self.assertEqual((code, out), (0, ""))
        self.assertIn("2", err)

    def test_identical_captures_pass(self):
        code, out, _ = self.diff(installed_report(brew=["a"]), installed_report(brew=["a"]))
        self.assertEqual((code, out), (0, ""))

    def test_reports_without_installed_exit_2(self):
        plain = make_report("laptop-a")
        for before, after in (
            (plain, plain),
            (plain, installed_report(brew=["a"])),
            (installed_report(brew=["a"]), plain),
        ):
            code, out, err = self.diff(before, after)
            self.assertEqual((code, out), (2, ""))
            self.assertIn("installed", err)

    def test_after_missing_a_manager_capture_exits_2(self):
        code, _, _ = self.diff(
            installed_report(brew=["a"], flatpak=["f"]), installed_report(brew=["a"])
        )
        self.assertEqual(code, 2)

    def test_other_host_or_unreadable_file_exits_2(self):
        code, _, _ = self.diff(
            installed_report("laptop-a", brew=["a"]), installed_report("mini-m6", brew=["a"])
        )
        self.assertEqual(code, 2)
        missing = str(self.root / "nope.json")
        self.assertEqual(self.run_cli("diff-installed", missing, missing)[0], 2)

    def test_short_and_fully_qualified_hostnames_are_the_same_host(self):
        code, out, _ = self.diff(
            installed_report("Laptop-A.example.org", brew=["a", "b"]),
            installed_report("laptop-a", brew=["a"]),
        )
        self.assertEqual((code, out), (1, "brew: b\n"))
        code, _, _ = self.diff(
            installed_report("laptop-a", brew=["a"]),
            installed_report("laptop-b.example.org", brew=["a"]),
        )
        self.assertEqual(code, 2)

    def test_non_object_json_exits_2_without_traceback(self):
        good = self.root / "good.json"
        good.write_text(json.dumps(installed_report(brew=["a"])), encoding="utf-8")
        for content in ('["a"]', '"text"', "3", "null"):
            bad = self.root / "bad.json"
            bad.write_text(content, encoding="utf-8")
            for args in ((str(bad), str(good)), (str(good), str(bad))):
                code, out, err = self.run_cli("diff-installed", *args)
                self.assertEqual((code, out), (2, ""))
                self.assertNotIn("Traceback", err)

    def test_package_report_wrapper_is_accepted(self):
        report = installed_report(brew=["a", "b"])
        code, out, _ = self.diff({"package_report": report}, installed_report(brew=["a"]))
        self.assertEqual((code, out), (1, "brew: b\n"))


class NoWriteTests(VerifyFixture):
    def test_new_subcommands_write_nothing(self):
        other = self.root / "other"
        other.mkdir()
        (other / "avant.json").write_text(
            json.dumps(installed_report(brew=["a", "b"])), encoding="utf-8"
        )
        (other / "apres.json").write_text(
            json.dumps(installed_report(brew=["a"])), encoding="utf-8"
        )
        watched = (self.source, self.tables, self.reports)
        before = [fingerprint(d) for d in watched]
        runs = (
            self.expect(),
            self.verify(),
            self.run_cli("diff-installed", str(other / "avant.json"), str(other / "apres.json")),
        )
        self.assertEqual([r[0] for r in runs], [0, 0, 1])
        self.assertEqual(before, [fingerprint(d) for d in watched])
        self.assertEqual(sorted(p.name for p in self.tables.iterdir()), ["hosts.tsv"])


RUNBOOK = ROOT / "docs/PACKAGE_ROLLOUT.md"


class RunbookTests(unittest.TestCase):
    def setUp(self):
        self.text = RUNBOOK.read_text(encoding="utf-8")

    def test_runbook_no_leak(self):
        for number, line in enumerate(self.text.splitlines(), 1):
            for what, pattern in rollout.SECRET_PATTERNS:
                self.assertIsNone(pattern.search(line), "%d: %s" % (number, what))

    def test_migrate_write_only_in_manual_host_steps(self):
        blocks = re.findall(r"```[a-z]*\n(.*?)```", self.text, re.S)
        for block in blocks:
            if "--write" in block:
                self.assertTrue(
                    block.lstrip().startswith("# manual on host"), block[:80]
                )

    def test_runbook_lists_every_verify_reason(self):
        source = (ROOT / "scripts/package_rollout.py").read_text(encoding="utf-8")
        start = source.index("def _verify_host")
        body = source[start : source.index("def cmd_verify")]
        reasons = set(re.findall(r'"([a-z]+(?:-[a-z]+)+)"', body))
        reasons |= {"unregistered-report"}
        self.assertTrue(reasons)
        for reason in reasons:
            self.assertIn("`%s`" % reason, self.text)
        self.assertNotIn("add dot_private/", self.text)

    def test_runbook_covers_the_required_sections(self):
        for needle in (
            "pkg/rollout-wave-0",
            "diff-installed",
            "verify",
            "losses.tsv",
            "migration.json",
            "jsoyer-macOS",
            "base-ok",
            "G3",
            "G4",
            "G5",
            "git -- pull --rebase",
            "switch main",
            "--register",
            "check --require-validated",
            "fetch origin",
            "pull --rebase origin pkg/rollout-wave-<N>",
            "--table-dir <outside-repo>",
        ):
            self.assertIn(needle, self.text)
        for placeholder in ("<host>", "<usage>", "<outside-repo>"):
            self.assertIn(placeholder, self.text)


if __name__ == "__main__":
    unittest.main()
