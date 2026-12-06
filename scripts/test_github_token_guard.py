#!/usr/bin/env python3
"""GITHUB_TOKEN must never override the gh keyring login (shell guard, mise, health)."""

import os
import re
from pathlib import Path
import shutil
import stat
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
RC_FILES = {"bash": ROOT / "dot_bashrc.tmpl", "zsh": ROOT / "dot_zshrc.tmpl"}
MISE = ROOT / ".chezmoiscripts/03-configure/run_onchange_after_install-mise-tools.sh.tmpl"
CMHEALTH = ROOT / "dot_local/bin/executable_cmhealth"
MCP_HEALTH = ROOT / "dot_local/bin/executable_mcp-health"
PAT = "synthetic-pat"
OTHER = "synthetic-other"


def guard_snippet(rc):
    text = rc.read_text()
    start = text.index("# BEGIN github-token-guard")
    end = text.index("# END github-token-guard")
    return text[start:end]


def run_guard(shell, rc, env_vars):
    script = guard_snippet(rc) + (
        'printf "G=%s H=%s\\n" "${GITHUB_TOKEN-unset}" "${GH_TOKEN-unset}"\n'
    )
    env = {k: v for k, v in os.environ.items() if not k.endswith("_TOKEN")}
    env.update(env_vars)
    out = subprocess.run(
        [shell, "-c", script], env=env, capture_output=True, text=True, check=True
    ).stdout
    return out.strip()


class GuardTests(unittest.TestCase):
    def check(self, env_vars, expected):
        for name, rc in RC_FILES.items():
            shell = shutil.which(name)
            if shell is None:
                continue
            with self.subTest(shell=name):
                self.assertEqual(run_guard(shell, rc, env_vars), expected)

    def test_equal_to_homebrew_token_is_unset(self):
        self.check(
            {"HOMEBREW_GITHUB_API_TOKEN": PAT, "GITHUB_TOKEN": PAT, "GH_TOKEN": PAT},
            "G=unset H=unset",
        )

    def test_different_value_is_kept(self):
        self.check(
            {"HOMEBREW_GITHUB_API_TOKEN": PAT, "GITHUB_TOKEN": OTHER, "GH_TOKEN": OTHER},
            "G=%s H=%s" % (OTHER, OTHER),
        )

    def test_each_variable_is_judged_alone(self):
        self.check(
            {"HOMEBREW_GITHUB_API_TOKEN": PAT, "GITHUB_TOKEN": PAT, "GH_TOKEN": OTHER},
            "G=unset H=%s" % OTHER,
        )

    def test_homebrew_token_unset_keeps_tokens(self):
        self.check({"GITHUB_TOKEN": PAT, "GH_TOKEN": PAT}, "G=%s H=%s" % (PAT, PAT))

    def test_empty_homebrew_token_keeps_empty_tokens(self):
        self.check(
            {"HOMEBREW_GITHUB_API_TOKEN": "", "GITHUB_TOKEN": "", "GH_TOKEN": ""},
            "G= H=",
        )


class MiseTests(unittest.TestCase):
    def test_mise_uses_mise_github_token_only(self):
        lines = MISE.read_text().splitlines()
        text = "\n".join(x for x in lines if not x.lstrip().startswith("#"))
        self.assertIn("MISE_GITHUB_TOKEN", text)
        self.assertEqual(re.findall(r"(?<![A-Z_])GITHUB_TOKEN", text), [])


class HealthTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name)
        gh = self.bin / "gh"
        # Fake gh: a keyring login exists only when no token env overrides it.
        gh.write_text(
            '#!/bin/sh\n[ "$FAKE_KEYRING" = 1 ] && [ -z "$GITHUB_TOKEN$GH_TOKEN" ] '
            "&& { echo fake-keyring-secret; exit 0; }\nexit 1\n"
        )
        gh.chmod(gh.stat().st_mode | stat.S_IXUSR)

    def run_script(self, script, keyring, extra=None):
        env = {k: v for k, v in os.environ.items() if not k.endswith("_TOKEN")}
        env["PATH"] = "%s:%s" % (self.bin, env["PATH"])
        env["FAKE_KEYRING"] = "1" if keyring else "0"
        env.update(extra or {})
        return subprocess.run(
            ["bash", str(script)], env=env, capture_output=True, text=True
        )

    def host(self):
        out = subprocess.run(["hostname", "-s"], capture_output=True, text=True)
        return out.stdout.strip() if out.returncode == 0 else subprocess.check_output(
            ["hostname"], text=True
        ).strip()

    def test_mcp_health_warns_without_keyring_login(self):
        res = self.run_script(MCP_HEALTH, keyring=False)
        out = res.stdout + res.stderr
        self.assertIn("gh: no keyring login on %s. Next: gh auth login" % self.host(), out)
        self.assertNotIn("fake-keyring-secret", out)

    def test_mcp_health_ok_with_keyring_login(self):
        out = self.run_script(MCP_HEALTH, keyring=True).stdout
        self.assertNotIn("no keyring login", out)
        self.assertIn("github (gh auth)", out)
        self.assertNotIn("fake-keyring-secret", out)

    def test_mcp_health_warns_when_token_overrides_keyring(self):
        out = self.run_script(MCP_HEALTH, keyring=True, extra={"GH_TOKEN": OTHER}).stdout
        self.assertIn("overrides the gh keyring login", out)
        self.assertNotIn(OTHER, out)

    def test_cmhealth_warning_text(self):
        res = self.run_script(CMHEALTH, keyring=False)
        out = res.stdout + res.stderr
        self.assertIn(
            "cmhealth: gh: no keyring login on %s. Next: gh auth login" % self.host(), out
        )

    def test_cmhealth_token_override_warning_and_ok_path(self):
        out = self.run_script(CMHEALTH, keyring=True, extra={"GITHUB_TOKEN": OTHER}).stdout
        self.assertIn("overrides the gh keyring login", out)
        self.assertIn("GitHub keyring login available", out)
        self.assertNotIn(OTHER, out)


if __name__ == "__main__":
    unittest.main()
