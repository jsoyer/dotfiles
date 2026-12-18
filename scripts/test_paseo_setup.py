#!/usr/bin/env python3
"""paseo-setup guarantees, and the agents-update daemon restart hook."""

import os
import re
import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETUP_PATH = ROOT / "dot_local/bin/executable_paseo-setup"
UPDATE_PATH = ROOT / "dot_local/bin/executable_agents-update"
SETUP = SETUP_PATH.read_text()
UPDATE = UPDATE_PATH.read_text()


class PaseoSetup(unittest.TestCase):
    def test_parses(self):
        subprocess.run(["bash", "-n", str(SETUP_PATH)], check=True)

    def test_firewall_fails_closed(self):
        self.assertIn('tcp dport ${PORT} iifname != { "lo", "tailscale0" } drop', SETUP)
        self.assertIn("Requires=paseo-firewall.service", SETUP)
        self.assertIn("After=paseo-firewall.service", SETUP)

    def test_relay_off_web_ui_on(self):
        self.assertIn("daemon.relay.enabled false", SETUP)
        # The web UI is useful: keep it on, protect it instead.
        self.assertIn("features.webUi.enabled true", SETUP)
        self.assertNotIn("features.webUi.enabled false", SETUP)

    def test_unit_environment(self):
        self.assertIn("${SVC_HOME}/.local/share/mise/shims:${SVC_HOME}/.local/bin:${SVC_HOME}/.grok/bin", SETUP)
        for var in ("MISE_DATA_DIR", "MISE_CONFIG_DIR", "MISE_STATE_DIR", "MISE_CACHE_DIR"):
            self.assertIn(f'"{var}=${{SVC_HOME}}/', SETUP)
        self.assertIn("daemon run --home", SETUP)

    def test_no_start_without_password(self):
        self.assertIn("No Paseo password yet: not starting", SETUP)
        self.assertIn("--allow-no-password", SETUP)

    def test_rejects_bad_arguments(self):
        for args in (["--user", "Bad User"], ["--port", "80", "--user", "ok"], ["--bogus"]):
            with self.subTest(args=args):
                r = subprocess.run(
                    ["bash", str(SETUP_PATH), *args],
                    capture_output=True, text=True, check=False,
                    env=dict(os.environ, PATH="/usr/bin:/bin"),
                )
                self.assertNotEqual(r.returncode, 0)



def run_trusted_source(script_text, setup_uid_env, make):
    """Extract trusted_source() from a setup script and run it on a temp file.

    `make(dir_path, file_path)` adjusts modes/links; returns True if accepted.
    """
    import os
    import subprocess
    import tempfile

    start = script_text.index("trusted_source() {")
    func = script_text[start:script_text.index("\n}\n", start) + 3]
    with tempfile.TemporaryDirectory() as tmp:
        d = os.path.join(tmp, "bin")
        os.mkdir(d)
        os.chmod(d, 0o755)
        f = os.path.join(d, "helper")
        with open(f, "w") as fh:
            fh.write("#!/bin/sh\n")
        os.chmod(f, 0o644)
        target = make(d, f) or f
        env = {"PATH": os.environ["PATH"]}
        env.update(setup_uid_env)
        r = subprocess.run(["bash", "-c", func + '\ntrusted_source "$1"', "_", target],
                           env=env, capture_output=True, text=True)
        return r.returncode == 0


class TrustedSource:
    """Root-run helpers must come only from admin/root-owned, non-writable paths."""

    SCRIPT = None  # set by subclasses

    def check(self, env, make=lambda d, f: None):
        return run_trusted_source(self.SCRIPT, env, make)

    def test_owner_is_invoking_admin_and_not_writable(self):
        import os
        self.assertTrue(self.check({"SUDO_UID": str(os.getuid())}))

    def test_group_or_world_writable_file_refused(self):
        import os
        for mode in (0o666, 0o664, 0o646):
            with self.subTest(mode=oct(mode)):
                self.assertFalse(self.check({"SUDO_UID": str(os.getuid())},
                                            lambda d, f, m=mode: os.chmod(f, m)))

    def test_writable_directory_refused(self):
        import os
        for mode in (0o777, 0o775, 0o757):
            with self.subTest(mode=oct(mode)):
                self.assertFalse(self.check({"SUDO_UID": str(os.getuid())},
                                            lambda d, f, m=mode: os.chmod(d, m)))

    def test_symlink_refused(self):
        import os

        def link(d, f):
            ln = os.path.join(d, "link")
            os.symlink(f, ln)
            return ln

        self.assertFalse(self.check({"SUDO_UID": str(os.getuid())}, link))

    def test_unknown_non_root_owner_refused(self):
        import os
        if os.geteuid() == 0:
            self.skipTest("running as root: root-owned files are trusted")
        # No SUDO_UID, owner is a regular user: not trusted.
        self.assertFalse(self.check({}))
        # SUDO_UID of somebody else: not trusted either.
        self.assertFalse(self.check({"SUDO_UID": str(os.getuid() + 12345)}))


class PaseoTrustedSource(TrustedSource, unittest.TestCase):
    SCRIPT = SETUP

    def test_agent_alert_never_taken_from_service_user_home(self):
        self.assertNotIn("${SVC_HOME}/.local/bin/agent-alert", SETUP)
        self.assertIn('trusted_source "$c"', SETUP)


class AgentsUpdateRestartHook(unittest.TestCase):
    def test_paseo_and_gemini_smoke_tested(self):
        self.assertIn('"paseo:paseo --version"', UPDATE)
        self.assertIn('"gemini:gemini --version"', UPDATE)

    def test_restart_only_when_kept_and_changed(self):
        block = UPDATE[UPDATE.index("# --- 1b."):UPDATE.index("# --- 2.")]
        self.assertIn("rolled_back == 0", block)
        self.assertIn('grep -q "^${cli} " <<<"$changes"', block)
        self.assertIn('sudo -n systemctl restart "$unit"', block)

    def test_restart_on_is_validated_and_persisted(self):
        self.assertIn(r"^[a-z0-9_-]+=[A-Za-z0-9@_.-]+\.service$", UPDATE)
        self.assertIn('Environment="AGENTS_UPDATE_RESTART_ON=${restart_on[*]}"', UPDATE)
        pattern = re.compile(r"^[a-z0-9_-]+=[A-Za-z0-9@_.-]+\.service$")
        self.assertTrue(pattern.match("paseo=paseo.service"))
        self.assertFalse(pattern.match("paseo=paseo.service; rm -rf /"))


def extract_func(text, name):
    start = text.index(f"{name}() {{")
    return text[start:text.index("\n}\n", start) + 3]


class AgentsUpdateHold(unittest.TestCase):
    """rtk >= 1.2.0 dies with SIGILL on CPUs without AVX2 (Ivy Bridge host):
    it must be held, or the whole-set rollback cancels every agent update."""

    def test_rtk_smoke_tested(self):
        self.assertIn('"rtk:rtk --version"', UPDATE)

    def test_default_hold_only_without_avx2(self):
        self.assertIn('grep -qw avx2 /proc/cpuinfo', UPDATE)
        self.assertIn('HOLD="aqua:rtk-ai/rtk"', UPDATE)
        self.assertIn('AGENTS_UPDATE_HOLD+x', UPDATE)  # "" explicitly holds nothing

    def test_upgrade_targets_skip_held_tools(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp, "mise")
            fake.write_text('#!/bin/sh\necho \'{"aqua:rtk-ai/rtk":[],"node":[],'
                            '"npm:@getpaseo/cli":[],"npm:@openai/codex":[]}\'\n')
            fake.chmod(0o755)
            script = ("die(){ echo \"$*\" >&2; exit 1; }\n" + extract_func(UPDATE, "upgrade_targets")
                      + "\nHOLD='aqua:rtk-ai/rtk'; upgrade_targets\n")
            r = subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                               env={"PATH": f"{tmp}:/usr/bin:/bin"}, check=True)
            self.assertEqual(r.stdout.split(), ["node", "npm:@openai/codex"])
            r = subprocess.run(["bash", "-c", script.replace("HOLD='aqua:rtk-ai/rtk'", "HOLD=''")],
                               capture_output=True, text=True,
                               env={"PATH": f"{tmp}:/usr/bin:/bin"}, check=True)
            # No hold: the pinned set is still listed explicitly (0617438f), minus Paseo,
            # which follows its own `latest` request outside the --pin upgrade.
            self.assertEqual(r.stdout.split(), ["aqua:rtk-ai/rtk", "node", "npm:@openai/codex"])

    def test_both_upgrade_paths_use_the_holds(self):
        self.assertIn("mise_upgrade --dry-run", UPDATE)
        self.assertIn("mise_upgrade --no-prune --yes", UPDATE)
        self.assertNotRegex(UPDATE, r"(?m)^[^#\n]*mise upgrade --bump --pin --no-prune")


class PaseoProviders(unittest.TestCase):
    def py_block(self):
        start = SETUP.index("<<'PY'\n") + len("<<'PY'\n")
        return SETUP[start:SETUP.index("\nPY\n", start)]

    def run_block(self, home, sel, *present):
        """The python writer: argv = <selected provider or ''> <installed CLIs...>."""
        return subprocess.run(["python3", "-c", self.py_block(), sel, *present], capture_output=True,
                              text=True, env=dict(os.environ, PASEO_HOME=home), check=True).stdout.strip()

    def cfg(self, home, data=None):
        import json
        f = Path(home, "config.json")
        if data is not None:
            f.write_text(json.dumps(data))
        return json.loads(f.read_text()) if f.exists() else None

    def test_acp_commands(self):
        for cmd in ('["gemini", "--acp"]', '["grok", "agent", "stdio"]', '["devin", "acp"]'):
            self.assertIn(cmd, SETUP)
        # cursor-agent is retired (2026-12-02): no Cursor provider any more.
        self.assertNotIn('"cursor-agent"', SETUP)
        self.assertIn('"extends": "acp"', SETUP)

    def test_only_missing_keys_written_and_mode_600(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            self.cfg(home, {"daemon": {"password": "h"},
                            "agents": {"providers": {"grok": {"label": "Mine"}}}})
            out = self.run_block(home, "", "grok", "omp", "muse")
            self.assertEqual(out, "omp")
            c = self.cfg(home)
            self.assertEqual(c["agents"]["providers"]["grok"], {"label": "Mine"})
            self.assertEqual(c["agents"]["providers"]["omp"], {"enabled": True})
            self.assertEqual(c["daemon"]["password"], "h")
            self.assertEqual(Path(home, "config.json").stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.run_block(home, "", "grok", "omp", "muse"), "")  # idempotent

    def test_no_option_writes_nothing_when_nothing_to_add(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            self.run_block(home, "", "muse")
            self.assertFalse(Path(home, "config.json").exists())

    def test_provider_enables_exactly_one_and_leaves_other_keys(self):
        import tempfile
        everything = "claude codex copilot opencode pi omp antigravity muse gemini grok devin".split()
        with tempfile.TemporaryDirectory() as home:
            self.cfg(home, {"daemon": {"password": "h", "listen": "x"},
                            "agents": {"providers": {"gemini": {"extends": "acp", "label": "Mine",
                                                                "command": ["gemini", "--acp"]}},
                                       "other": 1}})
            self.run_block(home, "codex", "gemini")
            prov = self.cfg(home)["agents"]["providers"]
            self.assertEqual([k for k in everything if prov.get(k, {}).get("enabled")], ["codex"])
            self.assertIs(prov["gemini"]["enabled"], False)
            self.assertEqual(prov["gemini"]["label"], "Mine")          # ACP definition kept
            self.assertNotIn("grok", prov)                              # undefined ACP: not invented
            c = self.cfg(home)
            self.assertEqual((c["daemon"], c["agents"]["other"]), ({"password": "h", "listen": "x"}, 1))
            before = Path(home, "config.json").read_text()
            self.run_block(home, "codex", "gemini")
            self.assertEqual(Path(home, "config.json").read_text(), before)   # idempotent

    def test_provider_acp_gets_its_definition_even_when_cli_absent(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            self.run_block(home, "grok")
            g = self.cfg(home)["agents"]["providers"]["grok"]
            self.assertEqual((g["extends"], g["command"], g["enabled"]), ("acp", ["grok", "agent", "stdio"], True))

    def test_provider_switch_flips_the_previous_one(self):
        import tempfile
        with tempfile.TemporaryDirectory() as home:
            self.run_block(home, "claude")
            self.run_block(home, "pi")
            prov = self.cfg(home)["agents"]["providers"]
            self.assertEqual((prov["claude"]["enabled"], prov["pi"]["enabled"]), (False, True))

    def test_unknown_provider_refused_before_root_check(self):
        r = subprocess.run(["bash", str(SETUP_PATH), "--provider", "nope", "--user", "x"],
                           capture_output=True, text=True, env=dict(os.environ, PATH="/usr/bin:/bin"))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("unknown id 'nope'", r.stderr)

    def test_provider_ids_documented_in_script_are_accepted(self):
        for pid in "claude codex copilot opencode pi omp antigravity grok muse gemini devin".split():
            r = subprocess.run(["bash", str(SETUP_PATH), "--provider", pid],
                               capture_output=True, text=True, env=dict(os.environ, PATH="/usr/bin:/bin"))
            self.assertNotIn("unknown id", r.stderr, pid)

    def test_self_installs_where_sudo_finds_it(self):
        self.assertIn('SELF_BIN="/usr/local/bin/paseo-setup"', SETUP)


def run_dropin_check(script_text, files, effective, with_systemctl=True):
    """Extract warn_unit_dropins() and run it against a temp UNIT_DIR.

    `files` maps drop-in names to content (None: no drop-in dir); `effective` is
    what the fake `systemctl show -p ExecStart --value` prints.
    """
    import os
    import subprocess
    import tempfile

    start = script_text.index("warn_unit_dropins() {")
    func = script_text[start:script_text.index("\n}\n", start) + 3]
    with tempfile.TemporaryDirectory() as tmp:
        unit_dir = os.path.join(tmp, "units")
        bindir = os.path.join(tmp, "bin")
        os.makedirs(unit_dir)
        os.makedirs(bindir)
        if files is not None:
            dd = os.path.join(unit_dir, "paseo.service.d")
            os.mkdir(dd)
            for name, body in files.items():
                with open(os.path.join(dd, name), "w") as fh:
                    fh.write(body)
        if with_systemctl:
            sc = os.path.join(bindir, "systemctl")
            with open(sc, "w") as fh:
                fh.write("#!/bin/sh\nprintf '%s\\n' \"$FAKE_EXEC\"\n")
            os.chmod(sc, 0o755)
        script = ('warn() { printf "WARN %s\\n" "$*" >&2; }\n'
                  'UNIT_DIR="$1"; PASEO_BIN=/home/u/.npm-global/bin/paseo\n'
                  + func + "\nwarn_unit_dropins")
        if with_systemctl:
            path = bindir + ":/usr/bin:/bin"
        else:  # grep only: systemctl really absent
            os.symlink(shutil.which("grep"), os.path.join(bindir, "grep"))
            path = bindir
        r = subprocess.run(["/bin/bash", "-c", script, "_", unit_dir],
                           env={"PATH": path, "FAKE_EXEC": effective},
                           capture_output=True, text=True)
        left = sorted(os.listdir(os.path.join(unit_dir, "paseo.service.d"))) \
            if files is not None else None
        return r, left


class DropinWarning(unittest.TestCase):
    MISE = "{ path=/usr/bin/env ; argv[]=/usr/bin/env /home/u/.local/share/mise/shims/paseo daemon run }"
    NPM = "{ path=/usr/bin/env ; argv[]=/usr/bin/env /home/u/.npm-global/bin/paseo daemon run }"
    OVERRIDE = "[Service]\nExecStart=\nExecStart=/usr/bin/env /x/mise/shims/paseo daemon run\n"

    def test_overriding_dropin_warns_with_fix_and_moves_nothing(self):
        r, left = run_dropin_check(SETUP, {"selinux-exec.conf": self.OVERRIDE}, self.MISE)
        self.assertEqual(r.returncode, 0)
        self.assertIn("selinux-exec.conf", r.stderr)
        self.assertIn("sudo mv ", r.stderr)
        self.assertIn(".bak", r.stderr)
        self.assertIn("systemctl daemon-reload", r.stderr)
        self.assertIn("systemctl restart paseo.service", r.stderr)
        self.assertEqual(left, ["selinux-exec.conf"])

    def test_dropin_without_execstart_is_silent(self):
        r, _ = run_dropin_check(SETUP, {"env.conf": "[Service]\nEnvironment=A=B\nExecStart=\n"}, self.NPM)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_no_dropin_dir_is_silent(self):
        r, _ = run_dropin_check(SETUP, None, self.MISE)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_effective_execstart_on_npm_binary_is_silent(self):
        r, _ = run_dropin_check(SETUP, {"o.conf": self.OVERRIDE}, self.NPM)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_missing_systemctl_is_silent(self):
        r, _ = run_dropin_check(SETUP, {"o.conf": self.OVERRIDE}, self.MISE, with_systemctl=False)
        self.assertEqual((r.returncode, r.stderr), (0, ""))

    def test_called_right_after_daemon_reload(self):
        self.assertIn("\nsystemctl daemon-reload\nwarn_unit_dropins\nsystemctl enable --now", SETUP)


class EnvPassword(unittest.TestCase):
    """A PASEO_PASSWORD in the root-only /etc/paseo/daemon.env, wired by a drop-in, is a password."""

    def check(self, env_text, dropin_text):
        import tempfile
        start = SETUP.index("env_password() {")
        func = SETUP[start:SETUP.index("\n", start) + 1]
        with tempfile.TemporaryDirectory() as tmp:
            guard, units = os.path.join(tmp, "paseo"), os.path.join(tmp, "units")
            os.makedirs(os.path.join(units, "paseo.service.d"))
            os.makedirs(guard)
            if env_text is not None:
                Path(guard, "daemon.env").write_text(env_text)
            if dropin_text is not None:
                Path(units, "paseo.service.d", "password.conf").write_text(
                    dropin_text.replace("@ENV@", os.path.join(guard, "daemon.env")))
            script = 'GUARD_DIR="$1"; UNIT_DIR="$2"\n' + func + "env_password"
            return subprocess.run(["/bin/bash", "-c", script, "_", guard, units],
                                  capture_output=True, text=True).returncode

    DROPIN = "[Service]\nEnvironmentFile=@ENV@\n"

    def test_env_file_and_dropin_count(self):
        self.assertEqual(self.check("PASEO_PASSWORD=abc\n", self.DROPIN), 0)

    def test_empty_value_does_not_count(self):
        self.assertNotEqual(self.check("PASEO_PASSWORD=\n", self.DROPIN), 0)

    def test_without_the_dropin_the_daemon_would_not_see_it(self):
        self.assertNotEqual(self.check("PASEO_PASSWORD=abc\n", None), 0)
        self.assertNotEqual(self.check("PASEO_PASSWORD=abc\n", "[Service]\nEnvironment=A=B\n"), 0)

    def test_no_env_file(self):
        self.assertNotEqual(self.check(None, self.DROPIN), 0)

    def test_start_gate_uses_it_and_file_stays_short(self):
        self.assertIn("|| env_password; } && has_password=1", SETUP)
        self.assertLess(len(SETUP.splitlines()), 400)


if __name__ == "__main__":
    unittest.main()
