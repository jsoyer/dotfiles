#!/usr/bin/env python3
"""Secret-consuming chezmoi scripts: retry marker and ordering (stdlib, Python 3.9).

Bug 1: run_onchange scripts that exit 0 after a failed secret read were never
retried once a Connect token appeared. They now embed a fingerprint of token
PRESENCE (never content) so chezmoi reruns them.
Bug 2: they ran before ~/.config/secret-read/config was written. They now use
the run_onchange_after_ prefix so the config file exists first.
"""
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / ".chezmoiscripts/03-configure"
CONSUMERS = {
    "generate-secrets": "run_after_generate-secrets.sh.tmpl",
    "install-fleet-agent": "run_after_install-fleet-agent.sh.tmpl",
}
SECRET_TOKEN = "ops_SUPERSECRETTOKENVALUE123"
MARKER_RE = re.compile(r"^# .*secret backend state: ([0-9a-f]{64})$", re.M)


class ScriptOrdering(unittest.TestCase):
    def test_consumers_run_after_files(self):
        for name, fname in CONSUMERS.items():
            self.assertTrue((SCRIPTS / fname).is_file(), name)
            # run_after_ runs after the targets; run_always_after_ is a plain
            # run_ script (no always_ attribute) and runs before them.
            self.assertTrue(fname.startswith("run_after_"), name)
            self.assertFalse((SCRIPTS / f"run_always_after_{name}.sh.tmpl").exists(), name)
            self.assertFalse((SCRIPTS / f"run_onchange_{name}.sh.tmpl").exists(), name)

    def test_no_stale_references_to_old_names(self):
        out = subprocess.run(
            ["git", "grep", "-nE", r"run_(onchange|always_after)_(generate-secrets|install-fleet-agent)|run_onchange_after_install-fleet-agent",
             "--", ".", ":!docs/tasks", ":!docs/archive", ":!scripts/test_secret_backend_state.py"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(out.stdout, "")

    def test_config_is_a_file_not_a_script(self):
        # The config is written in the files phase, which precedes every "after" script.
        self.assertTrue((ROOT / "dot_config/secret-read/private_config.tmpl").is_file())


@unittest.skipUnless(shutil.which("chezmoi"), "chezmoi needed to render templates")
class RetryMarker(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        (self.home / ".config/secret-read").mkdir(parents=True)
        self.cfg = Path(tmp.name) / "chezmoi.toml"

    def render(self, tmpl, host=""):
        self.cfg.write_text('[data]\nop_connect_host = "%s"\nop_backend = "auto"\n' % host)
        env = dict(os.environ, HOME=str(self.home), CHEZMOI_ASSUME_SUDO="1")
        res = subprocess.run(
            ["chezmoi", "execute-template", "--config", str(self.cfg), "--source", str(ROOT)],
            input=tmpl, env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        return res.stdout

    def partial(self, host=""):
        return self.render('{{ includeTemplate "secret-backend-state" . }}', host)

    def test_marker_changes_when_connect_token_appears(self):
        before = self.partial()
        token = self.home / ".config/secret-read/connect-token"
        token.write_text(SECRET_TOKEN)
        after = self.partial()
        self.assertRegex(before, r"^[0-9a-f]{64}$")
        self.assertNotEqual(before, after)

    def test_marker_changes_when_service_account_token_appears(self):
        before = self.partial()
        (self.home / ".config/secret-read/service-account-token").write_text(SECRET_TOKEN)
        self.assertNotEqual(before, self.partial())

    def test_marker_depends_on_presence_not_content(self):
        token = self.home / ".config/secret-read/connect-token"
        token.write_text(SECRET_TOKEN)
        first = self.partial()
        token.write_text("ops_ANOTHERVALUE")
        self.assertEqual(first, self.partial())

    def test_marker_changes_with_connect_host(self):
        self.assertNotEqual(self.partial(""), self.partial("https://connect.example.invalid"))

    def test_scripts_embed_marker_and_never_the_token(self):
        for name, fname in CONSUMERS.items():
            src = (SCRIPTS / fname).read_text()
            self.assertIn('includeTemplate "secret-backend-state"', src, name)
            for present in (False, True):
                token = self.home / ".config/secret-read/connect-token"
                if present:
                    token.write_text(SECRET_TOKEN)
                elif token.exists():
                    token.unlink()
                out = self.render(src, host="https://connect.example.invalid")
                self.assertIn("secret backend state", out, name)
                self.assertNotIn(SECRET_TOKEN, out, name)

    def test_script_marker_differs_with_token_presence(self):
        for name, fname in CONSUMERS.items():
            src = (SCRIPTS / fname).read_text()
            token = self.home / ".config/secret-read/connect-token"
            if token.exists():
                token.unlink()
            absent = MARKER_RE.search(self.render(src, host="h"))
            token.write_text(SECRET_TOKEN)
            present = MARKER_RE.search(self.render(src, host="h"))
            self.assertTrue(absent and present, name)
            self.assertNotEqual(absent.group(1), present.group(1), name)


if __name__ == "__main__":
    unittest.main()
