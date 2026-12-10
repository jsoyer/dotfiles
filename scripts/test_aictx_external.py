#!/usr/bin/env python3
"""Tests for Sprint 4: dot_aictx extraction to jsoyer/aictx external.

Covers:
1. dot_aictx/ is absent from the repository (git ls-files and working tree).
2. .chezmoi.toml.tmpl defaults install_aictx to false everywhere, while
   preserving an explicit install_aictx = true on opt-in non-Windows hosts.
3. .chezmoiexternal.toml.tmpl emits [".aictx"] ONLY when non-Windows and
   install_aictx = true, with pinned v1.0.0 tarball, sha256, stripComponents=1,
   refreshPeriod="168h", and NO exact=true.
4. .chezmoiignore.tmpl ignores .aictx when install_aictx is false/unset or on
   Windows, and un-ignores it when install_aictx = true on non-Windows.
5. aictx lifecycle scripts (backup, build, sync) gate on install_aictx, and the
   one-time pre-external backup moves/copies non-marker ~/.aictx safely
   without deleting user data.

Python 3.9 compatible, stdlib only.
"""

import hashlib
import http.server
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import threading
import unittest
from pathlib import Path

try:
    import tomllib  # Python >= 3.11
except ImportError:  # pragma: no cover
    tomllib = None

ROOT = Path(__file__).resolve().parents[1]
CHEZMOI = shutil.which("chezmoi")

EXPECTED_URL = "https://github.com/jsoyer/aictx/archive/refs/tags/v1.0.0.tar.gz"
EXPECTED_SHA256 = "836121c6a0938e1a6bff6433b5aa7036c5742da5803c81140cc9cf55e48de27c"
CI_AGE_RECIPIENT = "age1xzmhl7dngfl8erf5xudsc9e03y49a7r4wwhgxyy5864v3x7sqdzq96qet9"


def _need_chezmoi(testcase):
    if not CHEZMOI:
        testcase.skipTest("chezmoi binary not available")


class DotAictxRemoved(unittest.TestCase):
    def test_no_dot_aictx_tracked_in_git(self):
        proc = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "dot_aictx"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        tracked = [line for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual(tracked, [], f"dot_aictx files still tracked: {tracked[:5]}")

    def test_no_dot_aictx_directory_on_disk(self):
        self.assertFalse(
            (ROOT / "dot_aictx").exists(),
            "dot_aictx/ still exists in working tree",
        )


class ChezmoiTemplateRenderTests(unittest.TestCase):
    def setUp(self):
        _need_chezmoi(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def _render(self, tmpl_rel, data=None, os_name="linux"):
        cfg = self.tmp / "chezmoi.toml"
        cfg.write_text("[data]\n", encoding="utf-8")
        lines = []
        if os_name != "linux":
            lines.append(f'{{{{ $_ := set .chezmoi "os" "{os_name}" }}}}')
        for k, v in (data or {}).items():
            if isinstance(v, bool):
                val = "true" if v else "false"
            else:
                val = f'"{v}"'
            lines.append(f'{{{{ $_ := set . "{k}" {val} }}}}')
        text = (ROOT / tmpl_rel).read_text(encoding="utf-8")
        proc = subprocess.run(
            [
                CHEZMOI,
                "--config",
                str(cfg),
                "--source",
                str(ROOT),
                "execute-template",
            ],
            input="".join(lines) + text,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout

    def test_external_omitted_when_install_aictx_unset(self):
        out = self._render(
            ".chezmoiexternal.toml.tmpl",
            data={"machine_profile": "ubuntu-server", "package_profile": "personal"},
        )
        self.assertNotIn('[".aictx"]', out)

    def test_external_omitted_when_install_aictx_false(self):
        out = self._render(
            ".chezmoiexternal.toml.tmpl",
            data={
                "machine_profile": "mac-personal",
                "package_profile": "personal",
                "install_aictx": False,
            },
            os_name="darwin",
        )
        self.assertNotIn('[".aictx"]', out)

    def test_external_omitted_on_windows_even_when_install_aictx_true(self):
        out = self._render(
            ".chezmoiexternal.toml.tmpl",
            data={
                "machine_profile": "windows",
                "package_profile": "personal",
                "install_aictx": True,
            },
            os_name="windows",
        )
        self.assertNotIn('[".aictx"]', out)

    def test_external_emitted_when_install_aictx_true_non_windows(self):
        for os_name, mp in (("linux", "ubuntu-server"), ("darwin", "mac-personal")):
            with self.subTest(os_name=os_name):
                out = self._render(
                    ".chezmoiexternal.toml.tmpl",
                    data={
                        "machine_profile": mp,
                        "package_profile": "personal",
                        "install_aictx": True,
                    },
                    os_name=os_name,
                )
                self.assertIn('[".aictx"]', out)
                self.assertIn('type = "archive"', out)
                self.assertIn(f'url = "{EXPECTED_URL}"', out)
                self.assertIn("stripComponents = 1", out)
                self.assertIn('refreshPeriod = "168h"', out)
                self.assertIn('[".aictx".checksum]', out)
                self.assertIn(f'sha256 = "{EXPECTED_SHA256}"', out)
                self.assertNotRegex(out, r'(?m)^\s*exact\s*=')
                if tomllib is not None:
                    parsed = tomllib.loads(out)
                    self.assertIn(".aictx", parsed)
                    entry = parsed[".aictx"]
                    self.assertEqual(entry["type"], "archive")
                    self.assertEqual(entry["url"], EXPECTED_URL)
                    self.assertEqual(entry["stripComponents"], 1)
                    self.assertEqual(entry["refreshPeriod"], "168h")
                    self.assertEqual(entry["checksum"]["sha256"], EXPECTED_SHA256)
                    self.assertNotIn("exact", entry)

    def test_chezmoiignore_ignores_aictx_unless_enabled_non_windows(self):
        off = self._render(
            ".chezmoiignore.tmpl",
            data={"machine_profile": "ubuntu-server", "install_aictx": False},
        )
        self.assertIn("\n.aictx\n", off)

        unset = self._render(
            ".chezmoiignore.tmpl",
            data={"machine_profile": "ubuntu-server"},
        )
        self.assertIn("\n.aictx\n", unset)

        win = self._render(
            ".chezmoiignore.tmpl",
            data={"machine_profile": "windows", "install_aictx": True},
            os_name="windows",
        )
        self.assertIn("\n.aictx\n", win)

        on = self._render(
            ".chezmoiignore.tmpl",
            data={"machine_profile": "ubuntu-server", "install_aictx": True},
        )
        self.assertNotIn("\n.aictx\n", on)
        self.assertNotIn("\n.aictx/**\n", on)

    def test_aictx_scripts_gated_on_install_aictx(self):
        scripts = (
            ".chezmoiscripts/03-configure/run_once_before_backup-aictx.sh.tmpl",
            ".chezmoiscripts/03-configure/run_onchange_build-aictx.sh.tmpl",
            ".chezmoiscripts/03-configure/run_after_sync-aictx.sh.tmpl",
        )
        for rel in scripts:
            with self.subTest(script=rel):
                off = self._render(
                    rel,
                    data={"package_profile": "personal", "install_aictx": False},
                )
                self.assertEqual(off.strip(), "", f"{rel} should render empty when off")
                win = self._render(
                    rel,
                    data={"package_profile": "personal", "install_aictx": True},
                    os_name="windows",
                )
                self.assertEqual(win.strip(), "", f"{rel} should render empty on Windows")
                on = self._render(
                    rel,
                    data={"package_profile": "personal", "install_aictx": True},
                )
                self.assertIn("#!/usr/bin/env bash", on)

    def test_build_aictx_also_skips_base_profile(self):
        out = self._render(
            ".chezmoiscripts/03-configure/run_onchange_build-aictx.sh.tmpl",
            data={"package_profile": "base", "install_aictx": True},
        )
        self.assertEqual(out.strip(), "")


class ChezmoiConfigDefaultsTests(unittest.TestCase):
    def setUp(self):
        _need_chezmoi(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def _init_config(self, env_extra=None, existing_config=None):
        cfg = self.tmp / "chezmoi.toml"
        if existing_config is not None:
            cfg.write_text(existing_config, encoding="utf-8")
        dst = self.tmp / "home"
        dst.mkdir(exist_ok=True)
        state = self.tmp / "state.boltdb"
        env = dict(os.environ)
        env.pop("CI", None)
        env.pop("DOTFILES_PACKAGE_PROFILE", None)
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run(
            [
                CHEZMOI,
                "--config",
                str(cfg),
                "--source",
                str(ROOT),
                "--destination",
                str(dst),
                "--persistent-state",
                str(state),
                "init",
                "--no-tty",
                "--promptDefaults",
                "--promptString",
                f"age public key (age1...)={CI_AGE_RECIPIENT}",
            ],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return cfg.read_text(encoding="utf-8")

    def test_install_aictx_defaults_to_false_in_ci_and_base(self):
        rendered = self._init_config(
            env_extra={
                "CI": "1",
                "DOTFILES_PACKAGE_PROFILE": "base",
                "DOTFILES_REUSE_HOST_PACKAGES": "1",
            }
        )
        self.assertRegex(rendered, r"(?m)^\s*install_aictx\s*=\s*false\s*$")

    def test_install_aictx_defaults_to_false_on_personal_prompt_defaults(self):
        rendered = self._init_config(
            env_extra={"DOTFILES_PACKAGE_PROFILE": "personal"},
            existing_config='[data]\n  machine_profile = "ubuntu-desktop"\n  package_profile = "personal"\n',
        )
        self.assertRegex(rendered, r"(?m)^\s*install_aictx\s*=\s*false\s*$")

    def test_install_aictx_preserves_explicit_opt_in(self):
        rendered = self._init_config(
            env_extra={"DOTFILES_PACKAGE_PROFILE": "personal"},
            existing_config=(
                '[data]\n  machine_profile = "ubuntu-desktop"\n'
                '  package_profile = "personal"\n  install_aictx = true\n'
            ),
        )
        self.assertRegex(rendered, r"(?m)^\s*install_aictx\s*=\s*true\s*$")


class PreExternalBackupMigrationTests(unittest.TestCase):
    def setUp(self):
        _need_chezmoi(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)

    def test_existing_aictx_preserved_when_false_and_backed_up_when_enabled(self):
        src = self.tmp / "src"
        dst = self.tmp / "dst"
        cfg = self.tmp / "chezmoi.toml"
        state = self.tmp / "state.boltdb"
        src.mkdir()
        dst.mkdir()

        # Copy template guard and real templates under test
        (src / ".chezmoitemplates").mkdir()
        shutil.copy2(
            ROOT / ".chezmoitemplates/script-guard.sh",
            src / ".chezmoitemplates/script-guard.sh",
        )
        shutil.copy2(
            ROOT / ".chezmoitemplates/machine-profile",
            src / ".chezmoitemplates/machine-profile",
        )
        (src / "dot_private").mkdir()
        shutil.copy2(
            ROOT / "dot_private/package-layers.json",
            src / "dot_private/package-layers.json",
        )
        # Step 1: Simulate existing host BEFORE this PR (dot_aictx applied, no .aictx ignore)
        (src / "dot_aictx" / "skills" / "legacy-skill").mkdir(parents=True)
        (src / "dot_aictx" / "skills" / "legacy-skill" / "SKILL.md").write_text(
            "# legacy\n", encoding="utf-8"
        )
        cfg.write_text(
            '[data]\n  machine_profile = "ubuntu-server"\n  install_aictx = false\n',
            encoding="utf-8",
        )
        env = dict(os.environ, HOME=str(dst))
        r0 = subprocess.run(
            [
                CHEZMOI,
                "--config",
                str(cfg),
                "--source",
                str(src),
                "--destination",
                str(dst),
                "--persistent-state",
                str(state),
                "apply",
                "--no-tty",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(r0.returncode, 0, r0.stderr)
        (dst / ".aictx" / "settings.json").write_text('{"custom": true}\n', encoding="utf-8")

        # Step 2: Apply this PR's .chezmoiignore.tmpl + remove dot_aictx; install_aictx stays false -> existing ~/.aictx kept
        shutil.copy2(ROOT / ".chezmoiignore.tmpl", src / ".chezmoiignore.tmpl")
        shutil.rmtree(src / "dot_aictx")
        r1 = subprocess.run(
            [
                CHEZMOI,
                "--config",
                str(cfg),
                "--source",
                str(src),
                "--destination",
                str(dst),
                "--persistent-state",
                str(state),
                "apply",
                "--no-tty",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertTrue((dst / ".aictx/skills/legacy-skill/SKILL.md").exists())
        self.assertTrue((dst / ".aictx/settings.json").exists())

        # Step 3: Serve local tarball and enable install_aictx = true with real backup script
        pkg = self.tmp / "srv" / "aictx-1.0.0"
        (pkg / "skills" / "pinned-skill").mkdir(parents=True)
        (pkg / "skills" / "pinned-skill" / "SKILL.md").write_text(
            "# pinned v1.0.0\n", encoding="utf-8"
        )
        tb = self.tmp / "srv" / "v1.0.0.tar.gz"
        with tarfile.open(tb, "w:gz") as tf:
            tf.add(pkg, arcname="aictx-1.0.0")
        tar_bytes = tb.read_bytes()
        sha = hashlib.sha256(tar_bytes).hexdigest()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Type", "application/gzip")
                self.send_header("Content-Length", str(len(tar_bytes)))
                self.end_headers()
                self.wfile.write(tar_bytes)

            def log_message(self, *args):
                pass

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        ext_text = (ROOT / ".chezmoiexternal.toml.tmpl").read_text(encoding="utf-8")
        # Isolate the .aictx block so this test runs offline without cloning oh-my-zsh/tpm
        aictx_block = ext_text[ext_text.index('{{- if and (ne .chezmoi.os "windows") (index . "install_aictx"') :]
        aictx_block = aictx_block.replace(
            EXPECTED_URL, f"http://127.0.0.1:{srv.server_address[1]}/v1.0.0.tar.gz"
        ).replace(EXPECTED_SHA256, sha)
        (src / ".chezmoiexternal.toml.tmpl").write_text(aictx_block, encoding="utf-8")

        (src / ".chezmoiscripts" / "03-configure").mkdir(parents=True)
        shutil.copy2(
            ROOT / ".chezmoiscripts/03-configure/run_once_before_backup-aictx.sh.tmpl",
            src / ".chezmoiscripts/03-configure/run_once_before_backup-aictx.sh.tmpl",
        )

        cfg.write_text(
            '[data]\n  machine_profile = "ubuntu-server"\n  install_aictx = true\n',
            encoding="utf-8",
        )
        r2 = subprocess.run(
            [
                CHEZMOI,
                "--config",
                str(cfg),
                "--source",
                str(src),
                "--destination",
                str(dst),
                "--persistent-state",
                str(state),
                "apply",
                "--no-tty",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)

        backups = list(dst.glob(".aictx.pre-external.*"))
        self.assertEqual(len(backups), 1, f"expected 1 backup dir, got {backups}")
        self.assertTrue((backups[0] / "skills/legacy-skill/SKILL.md").exists())
        self.assertTrue((backups[0] / "settings.json").exists())
        self.assertTrue((dst / ".aictx/skills/pinned-skill/SKILL.md").exists())
        self.assertTrue((dst / ".aictx/settings.json").exists())
        self.assertTrue((dst / ".aictx/.external-migrated").exists())

        # Step 4: Re-apply with --refresh-externals does not delete settings.json or create duplicate backup
        r3 = subprocess.run(
            [
                CHEZMOI,
                "--config",
                str(cfg),
                "--source",
                str(src),
                "--destination",
                str(dst),
                "--persistent-state",
                str(state),
                "apply",
                "--no-tty",
                "--refresh-externals",
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertTrue((dst / ".aictx/settings.json").exists())
        self.assertEqual(len(list(dst.glob(".aictx.pre-external.*"))), 1)


if __name__ == "__main__":
    unittest.main()
