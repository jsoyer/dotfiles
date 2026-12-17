#!/usr/bin/env python3
"""package-plan report (read-only) and migrate --register, with fake managers."""

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "dot_local/bin"))
import package_layers as layers  # noqa: E402

CATALOG = json.loads(
    (ROOT / "dot_private/package-layers.json").read_text(encoding="utf-8")
)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "source"
        shutil.copytree(ROOT / "dot_private", self.source / "dot_private")
        self.private = self.source / "dot_private"
        env = patch.dict(
            os.environ,
            {"PACKAGE_CONTEXT_FILE": str(self.root / "absent-context.json")},
        )
        env.start()
        self.addCleanup(env.stop)
        # Never query the real package managers of the machine running the tests.
        for name, value in (("installed_entries", {}),):
            patcher = patch.object(layers, name, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        which = patch.object(layers.shutil, "which", return_value=None)
        which.start()
        self.addCleanup(which.stop)

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = layers.main([str(a) for a in argv])
            except SystemExit as exit_:
                code = exit_.code
        return code, out.getvalue(), err.getvalue()

    def report(self, *extra, host="foo", machine="debian", profile="legacy"):
        code, out, err = self.run_main(
            "--source",
            self.source,
            "--hostname",
            host,
            "--machine-profile",
            machine,
            "--profile",
            profile,
            "report",
            "--json",
            *extra,
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out.count("\n"), 1)
        return json.loads(out)

    def fingerprint(self):
        digest = hashlib.sha256()
        for path in sorted(self.source.rglob("*")):
            if path.is_file():
                digest.update(str(path.relative_to(self.source)).encode())
                digest.update(path.read_bytes())
        return digest.hexdigest()


class Report(Fixture):
    def test_legacy_machine_reads_legacy_files_and_host_file(self):
        (self.private / "Aptfile_foo").write_text("htop\n", encoding="utf-8")
        data = self.report()
        self.assertEqual(data["schema"], "package-report/1")
        self.assertTrue(data["legacy"])
        self.assertFalse(data["registered"])
        self.assertEqual(data["package_profile"], "legacy")
        self.assertEqual(data["machine_profile"], "debian")
        self.assertEqual(data["os"], CATALOG["profiles"]["debian"]["os"])
        apt = data["managers"]["apt"]
        legacy = CATALOG["profiles"]["debian"]["managers"]["apt"]["legacy"]
        self.assertEqual(apt["files"], legacy + ["Aptfile_foo"])
        self.assertEqual(apt["layers"]["base"], legacy)
        self.assertEqual(apt["layers"]["machine"], "Aptfile_foo")
        self.assertTrue(apt["host_file_exists"])
        self.assertEqual(apt["host_file"], "Aptfile_foo")
        self.assertFalse(apt["exclude_file_exists"])
        self.assertEqual(
            set(data["managers"]), set(CATALOG["profiles"]["debian"]["managers"])
        )

    def test_missing_host_file_gives_null_machine_layer(self):
        apt = self.report()["managers"]["apt"]
        self.assertIsNone(apt["layers"]["machine"])
        self.assertFalse(apt["host_file_exists"])

    def test_registered_host_is_not_legacy(self):
        code, out, err = self.run_main(
            "--source",
            self.source,
            "--hostname",
            "Jerome-Soyers-MacMini-M6",
            "report",
            "--json",
        )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertTrue(data["registered"])
        self.assertFalse(data["legacy"])
        self.assertEqual(data["package_profile"], "personal")
        brew = data["managers"]["brew"]
        expected = CATALOG["profiles"]["mac-personal"]["managers"]["brew"]
        self.assertEqual(brew["layers"]["base"], expected["base"])
        self.assertEqual(brew["layers"]["usage"], ["Brewfile_usage_personal"])
        self.assertEqual(data["target_kind"], "host")

    def test_fqdn_input_is_reduced_to_short_name(self):
        data = self.report(host="foo.example.invalid")
        self.assertEqual(data["hostname"], "foo")
        self.assertNotIn("example", json.dumps(data))

    def test_no_installed_key_by_default_and_sorted_when_asked(self):
        data = self.report()
        for manager in data["managers"].values():
            self.assertNotIn("installed", manager)
        fake = {"zsh": "zsh", "bash": "bash", "htop": "htop"}
        with patch.object(layers, "installed_entries", return_value=fake):
            data = self.report("--installed")
        apt = data["managers"]["apt"]
        self.assertEqual(apt["installed"], ["bash", "htop", "zsh"])
        self.assertEqual(apt["installed_count"], 3)

    def test_failing_manager_gives_null_count_and_short_error(self):
        def boom(context, manager):
            raise subprocess.CalledProcessError(1, ["apt-mark", "SECRET-OUTPUT"])

        with patch.object(layers, "installed_entries", side_effect=boom):
            code, out, err = self.run_main(
                "--source",
                self.source,
                "--hostname",
                "foo",
                "--machine-profile",
                "debian",
                "--profile",
                "legacy",
                "report",
                "--json",
            )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertIsNone(data["managers"]["apt"]["installed_count"])
        self.assertIn({"manager": "apt", "error": "CalledProcessError"}, data["errors"])
        self.assertNotIn("SECRET-OUTPUT", out)

    def test_brew_counts_leaves_and_casks_only_as_numbers(self):
        def fake_run(args, **kwargs):
            if args[0] == "git":
                return subprocess.CompletedProcess(args, 128, stdout="", stderr="")
            lines = {"leaves": "git\njq\n", "list": "ghostty\n"}[args[1]]
            return subprocess.CompletedProcess(args, 0, stdout=lines, stderr="")

        with patch.object(layers.subprocess, "run", side_effect=fake_run), patch.object(
            layers.shutil, "which", return_value="/usr/bin/brew"
        ):
            code, out, err = self.run_main(
                "--source",
                self.source,
                "--hostname",
                "mac1",
                "--machine-profile",
                "mac-personal",
                "--profile",
                "base",
                "report",
                "--json",
            )
        self.assertEqual(code, 0, err)
        data = json.loads(out)
        self.assertEqual(data["managers"]["brew"]["installed_count"], 3)
        self.assertNotIn("installed", data["managers"]["brew"])

    def test_missing_brew_binary_is_an_error_entry(self):
        with patch.object(layers.shutil, "which", return_value=None):
            code, out, _ = self.run_main(
                "--source",
                self.source,
                "--hostname",
                "mac1",
                "--machine-profile",
                "mac-personal",
                "--profile",
                "base",
                "report",
                "--json",
            )
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertIsNone(data["managers"]["brew"]["installed_count"])
        self.assertEqual(data["errors"][0]["manager"], "brew")

    def test_report_writes_nothing_into_the_source(self):
        (self.private / "Aptfile_foo").write_text("htop\n", encoding="utf-8")
        before = self.fingerprint()
        self.report()
        with patch.object(layers, "installed_entries", return_value={"a": "a"}):
            self.report("--installed")
        self.assertEqual(before, self.fingerprint())

    def test_unreadable_context_exits_2_with_empty_stdout(self):
        (self.private / "package-layers.json").write_text("{not json", encoding="utf-8")
        code, out, err = self.run_main(
            "--source",
            self.source,
            "--hostname",
            "foo",
            "--machine-profile",
            "debian",
            "--profile",
            "legacy",
            "report",
            "--json",
        )
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertTrue(err.strip())

    def test_unknown_machine_profile_exits_2(self):
        code, out, _ = self.run_main(
            "--source",
            self.source,
            "--hostname",
            "foo",
            "--machine-profile",
            "no-such",
            "--profile",
            "legacy",
            "report",
            "--json",
        )
        self.assertEqual((code, out), (2, ""))


class Register(Fixture):
    def setUp(self):
        super().setUp()
        self.config = self.root / "cfg" / "chezmoi.toml"
        self.config.parent.mkdir()
        self.config.write_text('[data]\nmachine_profile = "debian"\n', encoding="utf-8")

    def migrate(self, *flags, machine="debian", host="newhost"):
        return self.run_main(
            "--source",
            self.source,
            "--hostname",
            host,
            "--machine-profile",
            machine,
            "--profile",
            "legacy",
            "migrate",
            "--to",
            "server",
            "--config",
            self.config,
            *flags,
        )

    def registry(self):
        return json.loads((self.private / "package-machines.json").read_text("utf-8"))

    def demote_registered_host(self, profile):
        """The shipped registry already has this host at its final profile."""
        path = self.private / "package-machines.json"
        data = self.registry()
        data["machines"]["Jerome-Soyers-MacMini-M6"]["package_profile"] = profile
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    def test_register_adds_entry_and_backup(self):
        code, out, err = self.migrate("--write", "--register")
        self.assertEqual(code, 0, err)
        entry = self.registry()["machines"]["newhost"]
        self.assertEqual(
            entry,
            {
                "machine_profile": "debian",
                "package_profile": "server",
                "target_kind": "host",
            },
        )
        self.assertIn("Jerome-Soyers-MacMini-M6", self.registry()["machines"])
        text = (self.private / "package-machines.json").read_text("utf-8")
        self.assertTrue(text.endswith("\n"))
        self.assertIn('\n      "machine_profile"', text)
        self.assertLess(
            text.index('"machine_profile"'), text.index('"package_profile"')
        )
        backup = Path(json.loads(out)["backup"])
        self.assertTrue((backup / "package-machines.json").is_file())
        migration = json.loads((backup / "migration.json").read_text("utf-8"))
        self.assertIn(
            str((self.private / "package-machines.json").resolve()),
            migration["restore"],
        )
        self.assertIn('package_profile = "server"', self.config.read_text("utf-8"))

    def test_register_without_write_is_refused_and_writes_nothing(self):
        before = self.fingerprint()
        config_before = self.config.read_text("utf-8")
        code, out, err = self.migrate("--register")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("--write", err)
        self.assertEqual(before, self.fingerprint())
        self.assertEqual(config_before, self.config.read_text("utf-8"))
        self.assertFalse((self.config.parent / "package-layer-backups").exists())

    def test_without_register_registry_is_untouched(self):
        before = (self.private / "package-machines.json").read_text("utf-8")
        code, _, err = self.migrate("--write")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            before, (self.private / "package-machines.json").read_text("utf-8")
        )

    def test_alias_is_registered_in_canonical_form(self):
        code, _, err = self.migrate("--write", "--register", machine="rpi/debian")
        self.assertEqual(code, 0, err)
        self.assertEqual(
            self.registry()["machines"]["newhost"]["machine_profile"], "rpi"
        )

    def test_already_registered_host_only_updates_package_profile(self):
        self.demote_registered_host("base")
        before = list(self.registry()["machines"])
        expected = self.registry()["machines"]
        expected["Jerome-Soyers-MacMini-M6"]["package_profile"] = "personal"
        code, _, err = self.run_main(
            "--source",
            self.source,
            "--hostname",
            "Jerome-Soyers-MacMini-M6",
            "migrate",
            "--to",
            "personal",
            "--config",
            self.config,
            "--write",
            "--register",
        )
        self.assertEqual(code, 0, err)
        machines = self.registry()["machines"]
        self.assertEqual(list(machines), before)
        self.assertEqual(machines, expected)

    def test_register_without_registry_file_creates_it_and_records_deletion(self):
        (self.private / "package-machines.json").unlink()
        code, out, err = self.migrate("--write", "--register")
        self.assertEqual(code, 0, err)
        path = self.private / "package-machines.json"
        self.assertEqual(list(self.registry()["machines"]), ["newhost"])
        backup = Path(json.loads(out)["backup"])
        self.assertFalse((backup / "package-machines.json").exists())
        migration = json.loads((backup / "migration.json").read_text("utf-8"))
        # restore convention: null means "delete the file this migration created"
        self.assertIsNone(migration["restore"][str(path.resolve())])
        self.assertTrue(
            any(v == "chezmoi.toml" for v in migration["restore"].values())
        )

    def test_register_lookup_is_case_insensitive_like_the_report(self):
        self.demote_registered_host("base")
        before = list(self.registry()["machines"])
        expected = self.registry()["machines"]
        expected["Jerome-Soyers-MacMini-M6"]["package_profile"] = "server"
        code, _, err = self.migrate("--write", "--register", host="jerome-soyers-macmini-m6")
        self.assertEqual(code, 0, err)
        machines = self.registry()["machines"]
        self.assertEqual(list(machines), before)
        self.assertEqual(machines, expected)
        for variant in ("jerome-soyers-macmini-m6", "JEROME-SOYERS-MACMINI-M6", "Jerome-Soyers-MacMini-M6"):
            self.assertTrue(layers._is_registered(self.source, variant), variant)

    def test_subprocess_calls_that_capture_output_have_a_timeout(self):
        import ast

        tree = ast.parse(Path(layers.__file__).read_text(encoding="utf-8"))
        missing = []
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "run"
                and getattr(node.func.value, "id", "") == "subprocess"
            ):
                keywords = {k.arg for k in node.keywords}
                if "capture_output" in keywords and "timeout" not in keywords:
                    missing.append(node.lineno)
        self.assertEqual(missing, [])


class DocsNoLeak(unittest.TestCase):
    def test_docs_no_leak(self):
        text = (ROOT / "docs/PACKAGE_LAYERS.md").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"[\w-]+\.ts\.net", text))
        self.assertIsNone(re.search(r"\b100\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", text))
        self.assertIsNone(re.search(r"[0-9]{6,}:[A-Za-z0-9_-]{30,}", text))
        self.assertIsNone(re.search(r"-100[0-9]{6,}", text))


if __name__ == "__main__":
    unittest.main()
