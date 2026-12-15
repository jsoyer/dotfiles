#!/usr/bin/env python3
"""Paseo is an `npm -g` install (DOT-1): the daemon UI updater requires it.

Covers agents-update (npm for Paseo, mise for the rest, previous version +
rollback command), agent-host-setup --paseo (migration off mise, idempotent),
the paseo.service ExecStart, and the mise template.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_agent_host_setup import Sandbox, TEMPLATE  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "dot_local/bin"
UPDATE = BIN / "executable_agents-update"
SETUP = (BIN / "executable_paseo-setup").read_text()
TOOLS = (
    "bash sh sed grep awk cat cut head tail tr dirname basename mkdir rm mv cp "
    "date id env printf ls sort join comm hostname readlink flock timeout sleep "
    "mktemp"
).split()
PASEO_LINE = (
    '"npm:@getpaseo/cli" = { version = "latest", npm_args = "--ignore-scripts=false" }'
)


def stub(path, body):
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(0o755)


class TemplateAndUnit(unittest.TestCase):
    def test_template_declares_no_paseo(self):
        code = [
            ln
            for ln in TEMPLATE.read_text().splitlines()
            if not ln.lstrip().startswith("#")
        ]
        self.assertFalse([ln for ln in code if "getpaseo" in ln])

    def test_unit_execstart_uses_the_npm_global_binary(self):
        unit = SETUP[
            SETUP.index("# --- 3. Daemon unit") : SETUP.index("# --- 4. Health")
        ]
        self.assertIn(
            "ExecStart=/usr/bin/env ${PASEO_BIN} daemon run --home ${SVC_HOME}/.paseo",
            unit,
        )
        self.assertNotIn("mise/shims/paseo", unit)
        self.assertIn("npm prefix -g", SETUP)
        self.assertIn("${SVC_HOME}/.npm-global/bin/paseo", SETUP)  # documented fallback
        self.assertNotIn("SHIM=", SETUP)


@unittest.skipIf(os.geteuid() == 0, "the script refuses root")
class AgentsUpdatePaseo(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="agentsupd-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.home.mkdir()
        self.bin.mkdir()
        for t in TOOLS:
            found = shutil.which(t)
            if found:
                os.symlink(found, str(self.bin / t))
        self.log = self.tmp / "calls.log"
        self.log.write_text("")
        self.ver = self.tmp / "paseo.version"
        self.ver.write_text("0.17.4\n")
        self.conf = self.tmp / "mise.toml"
        self.conf.write_text('[tools]\nnode = "22.1.0"\n')
        log_line = 'echo "${0##*/} $*" >> "%s"\n' % self.log
        stub(
            self.bin / "mise", log_line + 'case "$1" in ls) echo "{}" ;; esac\nexit 0\n'
        )
        stub(self.bin / "sudo", log_line)
        stub(self.bin / "agent-alert", log_line)
        # `jq -r 'keys[]'` only: the host's jq may be a mise shim.
        stub(
            self.bin / "jq",
            '%s -c "import json,sys;[print(k) for k in json.load(sys.stdin)]"\n'
            % sys.executable,
        )
        stub(self.bin / "paseo", 'cat "%s"\n' % self.ver)
        stub(
            self.bin / "npm",
            log_line
            + (
                'case "$*" in\n'
                '  "ls -g --depth=0 @getpaseo/cli") [ -f "%s/npm-missing" ] && exit 1; exit 0 ;;\n'
                '  "install -g @getpaseo/cli@latest")\n'
                '    if [ -n "$NPM_FAIL" ]; then echo garbage > "%s"; exit 1; fi\n'
                '    echo 0.18.0 > "%s" ;;\n'
                '  "install -g @getpaseo/cli@0.17.4") echo 0.17.4 > "%s" ;;\n'
                '  "view @getpaseo/cli version") echo 0.18.0 ;;\n'
                "esac\nexit 0\n"
            )
            % (self.tmp, self.ver, self.ver, self.ver),
        )
        self.env = {
            "HOME": str(self.home),
            "PATH": str(self.bin),
            "LANG": "C",
            "XDG_STATE_HOME": str(self.tmp / "state"),
            "MISE_GLOBAL_CONFIG_FILE": str(self.conf),
            "AGENTS_UPDATE_HOLD": "",
            "AGENTS_UPDATE_RESTART_ON": "paseo=paseo.service",
        }

    def run_update(self, *args, **env):
        e = dict(self.env, **env)
        return subprocess.run(
            ["bash", str(UPDATE), *args],
            env=e,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def calls(self):
        return self.log.read_text()

    def test_paseo_goes_through_npm_and_never_through_mise(self):
        r = self.run_update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.calls()
        self.assertIn("npm install -g @getpaseo/cli@latest", c)
        mise_calls = [ln for ln in c.splitlines() if ln.startswith("mise ")]
        self.assertFalse([ln for ln in mise_calls if "getpaseo" in ln])

    def test_rest_of_the_set_still_upgraded_by_mise(self):
        stub(
            self.bin / "mise",
            'echo "mise $*" >> "%s"\n'
            'case "$1" in ls) echo \'{"node":[],"npm:@openai/codex":[]}\' ;; esac\nexit 0\n'
            % self.log,
        )
        r = self.run_update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn(
            "mise upgrade --bump --pin --no-prune --yes node npm:@openai/codex",
            self.calls(),
        )

    def test_previous_version_recorded_before_upgrade_and_unit_restarted(self):
        r = self.run_update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prev = self.tmp / "state/agents-update/paseo-previous-version"
        self.assertEqual(prev.read_text().strip(), "0.17.4")
        self.assertEqual(self.ver.read_text().strip(), "0.18.0")
        self.assertIn("sudo -n systemctl restart paseo.service", self.calls())

    def test_no_restart_when_version_unchanged(self):
        self.run_update()
        self.log.write_text("")
        r = self.run_update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("systemctl restart", self.calls())

    def test_failure_prints_rollback_command_and_is_independent(self):
        r = self.run_update(NPM_FAIL="1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        out = r.stdout + r.stderr + self.calls()
        self.assertIn("npm install -g @getpaseo/cli@0.17.4", out)
        self.assertNotIn("sudo -n systemctl restart", self.calls())
        # The mise set was not rolled back: its config is untouched.
        self.assertEqual(self.conf.read_text(), '[tools]\nnode = "22.1.0"\n')

    def test_not_npm_managed_is_skipped_with_a_migration_hint(self):
        (self.tmp / "npm-missing").write_text("")
        self.conf.write_text("[tools]\n" + PASEO_LINE + "\n")
        r = self.run_update()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("install -g", self.calls())
        self.assertIn("agent-host-setup --paseo", r.stdout + r.stderr)

    def test_dry_run_reports_paseo_without_installing(self):
        r = self.run_update("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("install -g", self.calls())
        self.assertIn("0.18.0", r.stdout)


@unittest.skipIf(os.geteuid() == 0, "the script refuses root")
class PaseoMigration(unittest.TestCase):
    def sandbox(self, legacy=True):
        sb = Sandbox(self)
        sb.state = sb.tmp / "npm.installed"
        log_line = 'echo "${0##*/} $*" >> "%s"\n' % sb.log
        stub(
            sb.bin / "npm",
            log_line
            + (
                'case "$*" in\n'
                '  "ls -g --depth=0 @getpaseo/cli") [ -f "%s" ]; exit $? ;;\n'
                '  "install -g @getpaseo/cli@latest") [ -n "$NPM_FAIL" ] && exit 1; : > "%s" ;;\n'
                "esac\nexit 0\n"
            )
            % (sb.state, sb.state),
        )
        stub(sb.bin / "sudo", log_line)
        stub(sb.bin / "systemctl", log_line)
        # mise stub with state: the legacy copy is listed until uninstalled.
        sb.copy = sb.tmp / "mise.paseo-copy"
        if legacy:
            sb.copy.write_text("")
        stub(
            sb.bin / "mise",
            log_line
            + (
                'case "$1" in\n'
                '  ls) [ -f "%s" ] && echo "npm:@getpaseo/cli 0.17.4" ;;\n'
                '  uninstall) rm -f "%s" ;;\n'
                "esac\nexit 0\n"
            )
            % (sb.copy, sb.copy),
        )
        (sb.home / ".local/bin").mkdir(parents=True)
        stub(sb.home / ".local/bin/paseo-setup", "exit 0\n")
        sb.config.parent.mkdir(parents=True)
        sb.config.write_text(
            '[tools]\nnode = "22"\n'
            + (PASEO_LINE + "\n" if legacy else "")
            + "\n[settings]\nall_compile = false\n"
        )
        return sb

    def test_migration_removes_mise_entry_installs_npm_and_restarts(self):
        sb = self.sandbox()
        r = sb.run("--no-rtk", "--paseo")
        self.assertEqual(r.returncode, 0, r.stderr)
        c = sb.config.read_text()
        self.assertNotIn("getpaseo", c)
        self.assertIn('node = "22"', c)
        bak = Path(str(sb.config) + ".bak-agent-host-paseo")
        self.assertIn("getpaseo", bak.read_text())
        calls = sb.log.read_text()
        self.assertIn("npm install -g @getpaseo/cli@latest", calls)
        self.assertIn("mise uninstall --all npm:@getpaseo/cli", calls)
        self.assertLess(
            calls.index("npm install -g"),
            calls.index("mise uninstall --all npm:@getpaseo/cli"),
        )
        # The unit is rewritten (and the daemon restarted) by paseo-setup, as root.
        self.assertIn("sudo -n %s/.local/bin/paseo-setup --user agent" % sb.home, calls)

    def test_legacy_confd_paseo_toml_entry_is_dropped_too(self):
        sb = self.sandbox(legacy=False)
        legacy = sb.home / ".config/mise/conf.d/paseo.toml"
        legacy.parent.mkdir(parents=True, exist_ok=True)
        legacy.write_text('[tools]\nnode = "lts"\n' + PASEO_LINE + "\n")
        sb.env["AGENT_HOST_PASEO_CONFD"] = str(legacy)
        r = sb.run("--no-rtk", "--paseo")
        self.assertEqual(r.returncode, 0, r.stderr)
        # Exact content: a bad edit must not leave junk behind (a sed "/" bug did).
        self.assertEqual(legacy.read_text(), '[tools]\nnode = "lts"\n')
        self.assertIn("getpaseo", Path(str(legacy) + ".bak-agent-host-paseo").read_text())

    def test_migration_is_idempotent(self):
        sb = self.sandbox()
        self.assertEqual(sb.run("--no-rtk", "--paseo").returncode, 0)
        first = sb.config.read_text()
        sb.log.write_text("")
        r = sb.run("--no-rtk", "--paseo")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.log.read_text()
        self.assertEqual(sb.config.read_text(), first)
        self.assertNotIn("npm install -g", calls)
        self.assertNotIn("mise uninstall --all npm:@getpaseo/cli", calls)

    def test_failed_npm_install_restores_the_mise_entry(self):
        sb = self.sandbox()
        sb.env["NPM_FAIL"] = "1"
        r = sb.run("--no-rtk", "--paseo")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(PASEO_LINE, sb.config.read_text())
        self.assertNotIn("mise uninstall --all npm:@getpaseo/cli", sb.log.read_text())

    def test_fresh_host_never_gets_a_mise_paseo_entry(self):
        sb = self.sandbox(legacy=False)
        sb.config.unlink()
        r = sb.run("--no-rtk", "--paseo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("getpaseo", sb.config.read_text())
        self.assertIn("npm install -g @getpaseo/cli@latest", sb.log.read_text())

    def test_without_the_flag_nothing_paseo_happens(self):
        sb = self.sandbox()
        sb.run("--no-rtk")
        self.assertIn("getpaseo", sb.config.read_text())
        self.assertNotIn("npm install", sb.log.read_text())


class VersionServiceWarning(unittest.TestCase):
    """paseo-version flags a paseo.service that does not run the npm -g binary."""

    def run_version(self, effective, with_unit=True, with_systemctl=True):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            bindir = tmp / "bin"
            bindir.mkdir()
            for tool in TOOLS:
                found = shutil.which(tool)
                if found:
                    (bindir / tool).symlink_to(found)
            stub(bindir / "paseo", "echo 1.2.3\n")
            stub(
                bindir / "npm",
                'case "$1" in prefix) echo /home/u/.npm-global;; ls) exit 0;; '
                "view) echo 1.2.3;; esac\n",
            )
            if with_systemctl:
                stub(
                    bindir / "systemctl",
                    'case "$1" in cat) exit %d;; show) echo "$FAKE_EXEC";; esac\n'
                    % (0 if with_unit else 1),
                )
            env = {"PATH": str(bindir), "HOME": str(tmp), "FAKE_EXEC": effective}
            r = subprocess.run(
                ["bash", str(BIN / "executable_paseo-version")],
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout

    def test_mise_shim_execstart_warns(self):
        out = self.run_version(
            "{ path=/usr/bin/env ; argv[]=/usr/bin/env /h/.local/share/mise/shims/paseo daemon run }"
        )
        self.assertIn("paseo.service ExecStart still runs", out)
        self.assertIn("/mise/shims/paseo", out)
        self.assertIn("run paseo-setup", out)
        self.assertIn("/etc/systemd/system/paseo.service.d", out)

    def test_npm_global_execstart_is_silent(self):
        out = self.run_version(
            "{ path=/usr/bin/env ; argv[]=/usr/bin/env /home/u/.npm-global/bin/paseo daemon run }"
        )
        self.assertNotIn("ExecStart still runs", out)

    def test_other_launcher_warns(self):
        out = self.run_version("{ path=/opt/x/paseo ; argv[]=/opt/x/paseo daemon run }")
        self.assertIn("ExecStart still runs /opt/x/paseo", out)

    def test_no_unit_or_no_systemctl_is_silent(self):
        mise = "{ argv[]=/h/mise/shims/paseo daemon run }"
        self.assertNotIn("ExecStart still runs", self.run_version(mise, with_unit=False))
        self.assertNotIn(
            "ExecStart still runs", self.run_version(mise, with_systemctl=False)
        )


if __name__ == "__main__":
    unittest.main()
