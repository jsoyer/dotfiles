#!/usr/bin/env python3
"""T3 Code and Paseo command sets (thin wrappers around the upstream CLIs).

Every script runs against a temp HOME with fake t3/paseo/systemctl/loginctl/
tailscale/npm/node/sudo/curl/mise executables on PATH that log their argv, so we
assert WHICH upstream commands are invoked, never touching the real machine.
Python 3.9-compatible, stdlib only.
"""

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "dot_local/bin"

T3_SCRIPTS = [
    "t3-setup",
    "update-t3",
    "t3-health",
    "t3-pair",
    "t3-version",
    "t3-uninstall",
]
PASEO_SCRIPTS = [
    "paseo-setup",
    "update-paseo",
    "paseo-pair",
    "paseo-version",
    "paseo-uninstall",
]
ALL_SCRIPTS = T3_SCRIPTS + PASEO_SCRIPTS
CORE_TOOLS = (
    "bash sh sed grep awk cat cut head tail tr dirname basename mkdir rmdir rm mv cp "
    "chmod stat cmp mktemp date hostname id uname sleep env printf ls sort uniq "
    "readlink wc paste"
).split()

# Generic logger: every stub appends "<name> <argv>" to $STUB_LOG.
LOGGER = '#!/bin/sh\necho "$(basename "$0") $*" >> "$STUB_LOG"\n'

STUBS = {
    "t3": LOGGER
    + r"""
case "$1" in
  --version) cat "$STUB_DIR/t3.version"; exit 0 ;;
  update) echo 0.0.2 > "$STUB_DIR/t3.version"; exit 0 ;;
  status) echo '{"status":"running"}'; exit 0 ;;
esac
exit 0
""",
    "paseo": LOGGER
    + r"""
case "$1" in
  --version) cat "$STUB_DIR/paseo.version"; exit 0 ;;
esac
exit 0
""",
    "systemctl": LOGGER
    + r"""
case "$*" in
  *show-environment*) exit 0 ;;
  *is-active*) if [ -n "$STUB_ACTIVE" ]; then echo active; exit 0; fi; echo inactive; exit 3 ;;
  *NRestarts*) echo 0; exit 0 ;;
esac
exit 0
""",
    "loginctl": LOGGER + 'echo "Linger=no"\n',
    "tailscale": LOGGER + "echo 100.64.0.7\n",
    "npm": LOGGER
    + r"""
case "$*" in
  *"@getpaseo/cli@latest"*) echo 0.18.0 > "$STUB_DIR/paseo.version" ;;
  *"@getpaseo/cli@0.17.4"*) echo 0.17.4 > "$STUB_DIR/paseo.version" ;;
  view*) echo 0.18.0 ;;
esac
exit 0
""",
    "node": LOGGER + "echo v22.3.0\n",
    "sudo": LOGGER,
    "npx": LOGGER,
    "curl": LOGGER + 'echo "echo stub-installer"\n',
    "mise": LOGGER,
    "agent-alert": LOGGER,
    # Smoke tests called by the updaters: exit code driven by $SMOKE_RC.
    "t3-health": LOGGER + 'exit "${SMOKE_RC:-0}"\n',
}


class Sandbox:
    """Temp HOME + stub bin dir; `run()` executes a script from the repo."""

    def __init__(self, omit=(), extra_env=None):
        self.tmp = Path(tempfile.mkdtemp(prefix="t3paseo-"))
        self.home = self.tmp / "home"
        self.stubs = self.tmp / "stubs"
        self.home.mkdir()
        self.stubs.mkdir()
        # Whitelisted core tools only: the real tailscale/node/mise/systemctl of the
        # host must stay invisible, otherwise `omit=` could not simulate absence.
        self.tools = self.tmp / "tools"
        self.tools.mkdir()
        for tool in CORE_TOOLS:
            found = shutil.which(tool)
            if found:
                os.symlink(found, str(self.tools / tool))
        self.log = self.tmp / "calls.log"
        self.log.write_text("")
        (self.stubs / "t3.version").write_text("0.0.1\n")
        (self.stubs / "paseo.version").write_text("0.17.4\n")
        for name, body in STUBS.items():
            if name in omit:
                continue
            path = self.stubs / name
            path.write_text(body)
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        self.env = {
            "HOME": str(self.home),
            "PATH": "%s:%s" % (self.stubs, self.tools),
            "STUB_LOG": str(self.log),
            "STUB_DIR": str(self.stubs),
            "XDG_RUNTIME_DIR": str(self.tmp),
            "LANG": "C",
        }
        self.env.update(extra_env or {})

    def run(self, script, *args, stdin=""):
        return subprocess.run(
            ["bash", str(BIN / ("executable_" + script)), *args],
            env=self.env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def calls(self):
        return self.log.read_text()

    def cleanup(self):
        shutil.rmtree(str(self.tmp), ignore_errors=True)


class SandboxCase(unittest.TestCase):
    def sandbox(self, **kw):
        sb = Sandbox(**kw)
        self.addCleanup(sb.cleanup)
        return sb


class Static(SandboxCase):
    def test_bash_syntax(self):
        for name in ALL_SCRIPTS:
            r = subprocess.run(
                ["bash", "-n", str(BIN / ("executable_" + name))],
                capture_output=True,
                text=True,
            )
            self.assertEqual(r.returncode, 0, "%s: %s" % (name, r.stderr))

    def test_scripts_stay_small(self):
        for name in ALL_SCRIPTS:
            n = len((BIN / ("executable_" + name)).read_text().splitlines())
            self.assertLess(n, 400, name)

    def test_help_exits_zero(self):
        for name in ALL_SCRIPTS:
            sb = Sandbox()
            self.addCleanup(sb.cleanup)
            r = sb.run(name, "--help")
            self.assertEqual(r.returncode, 0, "%s: %s" % (name, r.stderr))
            self.assertIn(
                "Usage", r.stdout + r.stderr, name
            ) if "uninstall" in name or "setup" in name else None
            self.assertEqual(sb.calls(), "", "%s --help must not call anything" % name)

    def test_unknown_option_rejected(self):
        for name in ("t3-setup", "paseo-setup", "t3-uninstall", "paseo-uninstall"):
            sb = self.sandbox()
            self.assertNotEqual(sb.run(name, "--bogus").returncode, 0, name)


class T3Setup(SandboxCase):
    def test_dry_run_prints_upstream_commands_and_changes_nothing(self):
        sb = self.sandbox()
        r = sb.run(
            "t3-setup", "--dry-run", "--lan", "--port", "3773", "--update-at", "04:30"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout
        self.assertIn("t3 service install", out)
        self.assertIn("sudo loginctl enable-linger", out)
        self.assertIn(
            "systemctl --user enable --now t3-health.timer t3-update.timer", out
        )
        self.assertIn("T3CODE_LAN=true", out)
        self.assertIn("T3CODE_PORT=3773", out)
        self.assertNotIn("t3 service install", sb.calls())  # printed, not executed
        self.assertFalse((sb.home / ".t3").exists())
        self.assertFalse((sb.home / ".config").exists())

    def test_missing_cli_points_to_agentctl_install(self):
        # The CLI install moved out of t3-setup into t3-install / `agentctl
        # install t3` (0617438f): setup only configures an installed CLI.
        sb = self.sandbox(omit=("t3",))
        r = sb.run("t3-setup", "--dry-run")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("agentctl install t3", r.stderr)
        self.assertNotIn("curl", sb.calls())  # never runs an installer itself
        self.assertFalse((sb.home / ".t3").exists())

    def test_real_run_writes_env_0600_and_units(self):
        sb = self.sandbox()
        r = sb.run(
            "t3-setup",
            "--lan",
            "--port",
            "3773",
            "--host",
            "100.64.0.7",
            "--update-at",
            "04:30",
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        env_file = sb.home / ".t3/service.env"
        self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)
        lines = env_file.read_text().splitlines()
        for want in ("T3CODE_LAN=true", "T3CODE_PORT=3773", "T3CODE_HOST=100.64.0.7"):
            self.assertIn(want, lines)
        calls = sb.calls()
        self.assertIn("t3 service install", calls)
        self.assertIn("t3 service restart", calls)  # env changed -> restart
        self.assertIn("sudo loginctl enable-linger", calls)
        units = sb.home / ".config/systemd/user"
        self.assertIn(
            "OnFailure=t3-alert@%n.service",
            (units / "t3code.service.d/zz-alert.conf").read_text(),
        )
        self.assertIn(
            "OnCalendar=*-*-* 04:30:00", (units / "t3-update.timer").read_text()
        )
        dropin = (units / "t3code.service.d/zz-user-path.conf").read_text()
        self.assertIn("%h/.local/share/mise/shims:%h/.local/bin:%h/.grok/bin", dropin)
        for var in ("MISE_DATA_DIR", "MISE_CONFIG_DIR", "MISE_STATE_DIR", "MISE_CACHE_DIR"):
            self.assertIn(f'"{var}=%h/', dropin)
        # The restart comes after daemon-reload, so it picks up the drop-ins.
        self.assertLess(calls.index("systemctl --user daemon-reload"),
                        calls.rindex("t3 service restart"))
        self.assertIn(
            "ExecStart=%h/.local/bin/update-t3",
            (units / "t3-update.service").read_text(),
        )

    def _opencode_sandbox(self, instance):
        import json
        sb = self.sandbox()
        os.symlink(shutil.which("python3"), str(sb.tools / "python3"))
        oc2 = sb.stubs / "opencode2"
        oc2.write_text("#!/bin/sh\nexit 0\n")
        oc2.chmod(0o755)
        settings = sb.home / ".t3/userdata/settings.json"
        settings.parent.mkdir(parents=True)
        settings.write_text(json.dumps({"providerInstances": {"opencode": instance}}))
        return sb, oc2, settings

    def test_opencode_instance_pointed_at_opencode2(self):
        import json
        sb, oc2, settings = self._opencode_sandbox({"driver": "opencode", "enabled": True})
        r = sb.run("t3-setup")
        self.assertEqual(r.returncode, 0, r.stderr)
        inst = json.loads(settings.read_text())["providerInstances"]["opencode"]
        self.assertEqual(inst["config"]["binaryPath"], str(oc2))
        self.assertEqual(stat.S_IMODE(settings.stat().st_mode), 0o600)
        self.assertTrue((settings.parent / "settings.json.bak-t3-setup").exists())
        calls = sb.calls()
        self.assertIn("systemctl --user stop t3code.service", calls)  # edited while stopped
        self.assertIn("t3 service restart", calls)

    def test_opencode_binary_path_set_by_hand_is_kept(self):
        import json
        sb, oc2, settings = self._opencode_sandbox(
            {"driver": "opencode", "config": {"binaryPath": "/opt/my-opencode"}})
        r = sb.run("t3-setup")
        self.assertEqual(r.returncode, 0, r.stderr)
        inst = json.loads(settings.read_text())["providerInstances"]["opencode"]
        self.assertEqual(inst["config"]["binaryPath"], "/opt/my-opencode")
        self.assertNotIn("systemctl --user stop t3code.service", sb.calls())

    def test_env_update_replaces_key_and_keeps_others(self):
        sb = self.sandbox()
        sb.run("t3-setup", "--lan", "--port", "3773")
        r = sb.run("t3-setup", "--port", "4000")
        self.assertEqual(r.returncode, 0, r.stderr)
        env_file = sb.home / ".t3/service.env"
        lines = env_file.read_text().splitlines()
        self.assertEqual(lines.count("T3CODE_PORT=4000"), 1)
        self.assertNotIn("T3CODE_PORT=3773", lines)
        self.assertIn("T3CODE_LAN=true", lines)
        self.assertEqual(stat.S_IMODE(env_file.stat().st_mode), 0o600)

    def test_rejects_unsafe_values(self):
        sb = self.sandbox()
        self.assertNotEqual(
            sb.run("t3-setup", "--dry-run", "--port", "99999").returncode, 0
        )
        self.assertNotEqual(
            sb.run("t3-setup", "--dry-run", "--host", "a\nB=c").returncode, 0
        )
        self.assertNotEqual(
            sb.run("t3-setup", "--dry-run", "--update-at", "25:00").returncode, 0
        )

    def test_uninstall_uses_upstream(self):
        sb = self.sandbox()
        r = sb.run("t3-setup", "--uninstall", "-y")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("t3 service uninstall", sb.calls())


@unittest.skipUnless(sys.platform.startswith("linux"), "t3-install is Linux-only")
class T3Install(SandboxCase):
    def test_dry_run_prints_installer_when_missing(self):
        sb = self.sandbox(omit=("t3",))
        r = sb.run("t3-install", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("curl -fsSL https://t3.codes/install.sh | sh", r.stdout)
        self.assertNotIn("curl", sb.calls())  # printed, not executed

    def test_already_installed_is_a_no_op(self):
        sb = self.sandbox()
        r = sb.run("t3-install")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already installed", r.stdout)
        self.assertNotIn("curl", sb.calls())


class T3Wrappers(SandboxCase):
    def test_pair_passes_arguments_through(self):
        sb = self.sandbox()
        self.assertEqual(sb.run("t3-pair", "--tailscale").returncode, 0)
        self.assertIn("t3 pair --tailscale", sb.calls())

    def test_update_restarts_on_version_change_and_smokes(self):
        sb = self.sandbox()
        r = sb.run("update-t3")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        self.assertIn("t3 update --yes", calls)
        self.assertIn("t3 service restart", calls)
        self.assertIn("t3-health", calls)

    def test_update_fails_when_smoke_fails(self):
        sb = self.sandbox(extra_env={"SMOKE_RC": "1"})
        r = sb.run("update-t3")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--allow-downgrade", r.stderr)

    def test_health_reports_inactive_service(self):
        sb = self.sandbox()
        r = sb.run("t3-health")
        self.assertEqual(r.returncode, 1)
        self.assertIn("<3>T3 Code down", r.stdout)
        self.assertIn("agent-alert --title T3 Code down on", sb.calls())
        self.assertIn("--priority high", sb.calls())

    def test_health_ok_when_active(self):
        sb = self.sandbox(extra_env={"STUB_ACTIVE": "1"})
        r = sb.run("t3-health")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("t3 status --json", sb.calls())

    def test_health_warns_on_restart_pending(self):
        sb = self.sandbox(extra_env={"STUB_ACTIVE": "1"})
        (sb.stubs / "t3").write_text(
            STUBS["t3"].replace('{"status":"running"}', '{"status":"restart-pending"}')
        )
        r = sb.run("t3-health")
        self.assertEqual(r.returncode, 0)
        self.assertIn("<4>T3 Code warning", r.stdout)

    def test_version_tolerates_missing_fields(self):
        sb = self.sandbox()
        r = sb.run("t3-version")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0.0.1", r.stdout)

    def test_uninstall_keeps_data_unless_purge(self):
        sb = self.sandbox()
        (sb.home / ".t3").mkdir()
        (sb.home / ".t3/service.env").write_text("T3CODE_PORT=1\n")
        self.assertEqual(sb.run("t3-uninstall", "-y").returncode, 0)
        calls = sb.calls()
        self.assertIn("t3 service uninstall", calls)
        self.assertIn("t3 uninstall", calls)
        self.assertTrue((sb.home / ".t3").exists())
        self.assertEqual(sb.run("t3-uninstall", "-y", "--purge").returncode, 0)
        self.assertFalse((sb.home / ".t3").exists())


class PaseoHelpers(SandboxCase):
    """Helpers around the #71 system-scope Paseo server (paseo-setup is #71's)."""

    def test_pair_passes_arguments_through(self):
        sb = self.sandbox()
        self.assertEqual(sb.run("paseo-pair", "--relay").returncode, 0)
        self.assertIn("paseo daemon pair --relay", sb.calls())

    def test_pair_status_delegates_to_paseo_setup(self):
        sb = self.sandbox()
        (sb.stubs / "paseo-setup").write_text(LOGGER)
        (sb.stubs / "paseo-setup").chmod(0o755)
        self.assertEqual(sb.run("paseo-pair", "--status").returncode, 0)
        self.assertIn("paseo-setup --status", sb.calls())

    def test_update_is_a_thin_wrapper_over_agents_update(self):
        sb = self.sandbox()
        (sb.stubs / "agents-update").write_text(
            LOGGER + 'echo "restart_on=$AGENTS_UPDATE_RESTART_ON" >> "$STUB_LOG"\n'
        )
        (sb.stubs / "agents-update").chmod(0o755)
        r = sb.run("update-paseo", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        self.assertIn("agents-update --dry-run", calls)
        self.assertIn("restart_on=paseo=paseo.service", calls)
        self.assertNotIn("npm install", calls)  # no duplicated update logic

    def test_update_propagates_agents_update_failure(self):
        sb = self.sandbox()
        (sb.stubs / "agents-update").write_text(LOGGER + "exit 3\n")
        (sb.stubs / "agents-update").chmod(0o755)
        self.assertEqual(sb.run("update-paseo").returncode, 3)

    def test_version_reports_installed_and_latest(self):
        sb = self.sandbox()
        r = sb.run("paseo-version")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("0.17.4", r.stdout)
        self.assertIn("0.18.0", r.stdout)

    def test_uninstall_runs_paseo_setup_and_keeps_data_unless_purge(self):
        sb = self.sandbox()
        (sb.stubs / "paseo-setup").write_text(LOGGER)
        (sb.stubs / "paseo-setup").chmod(0o755)
        (sb.home / ".paseo").mkdir()
        self.assertEqual(sb.run("paseo-uninstall", "-y").returncode, 0)
        self.assertIn("paseo-setup --uninstall", sb.calls())
        self.assertTrue((sb.home / ".paseo").exists())
        self.assertEqual(sb.run("paseo-uninstall", "-y", "--purge").returncode, 0)
        self.assertFalse((sb.home / ".paseo").exists())

    def test_uninstall_without_paseo_setup_removes_units_by_hand(self):
        sb = self.sandbox()
        self.assertEqual(sb.run("paseo-uninstall", "-y").returncode, 0)
        calls = sb.calls()
        self.assertIn(
            "systemctl disable --now paseo-health.timer paseo.service paseo-firewall.service",
            calls,
        )
        self.assertNotIn("npm uninstall", calls)


HUB_PASEO = LOGGER + r"""
case "$1 $2" in
  "hub status") if [ -n "${STATUS_TO_STDERR:-}" ]; then cat "$STUB_DIR/hub.json" >&2; exit 1; fi
    cat "$STUB_DIR/hub.json"; exit 0 ;;
  "daemon config") case "$3" in
    get) if [ -f "$STUB_DIR/cfg.$4" ]; then printf '{"set":true,"value":%s}' "$(cat "$STUB_DIR/cfg.$4")"; else echo '{"set":false}'; fi ;;
    set) echo "$5" > "$STUB_DIR/cfg.$4" ;;
  esac; exit 0 ;;
  "daemon status") if [ -n "${DAEMON_UP:-}" ]; then echo '{"localDaemon": "running"}'; else echo '{"localDaemon": "stopped"}'; fi; exit 0 ;;
  "hub permissions") case "$3" in
    list) if [ -f "$STUB_DIR/perms.txt" ]; then printf '['; sed 's/.*/{"permission": "&"}/' "$STUB_DIR/perms.txt" | paste -sd, -; printf ']'; else echo '[]'; fi ;;
    grant) echo "$4" >> "$STUB_DIR/perms.txt" ;;
  esac; exit 0 ;;
  "hub connect") echo "key=${PASEO_HUB_API_KEY:-none}" >> "$STUB_LOG"
    printf '[{"state":"connected","hub":"%s","error":null}]' "$3" > "$STUB_DIR/hub.json"; exit "${CONNECT_RC:-0}" ;;
esac
exit 0
"""
CONNECTED = '[{"state":"connected","hub":"https://hub.example.test","error":null}]'
NOT_CONNECTED = '[{"state":"disconnected","hub":null,"error":null}]'


class PaseoHub(SandboxCase):
    """paseo-hub: idempotent Hub link; no hub URL or key ever in argv or repo."""

    def hub_sandbox(self, status, **env):
        sb = self.sandbox(extra_env=env)
        (sb.stubs / "paseo").write_text(HUB_PASEO)
        (sb.stubs / "paseo").chmod(0o755)
        (sb.stubs / "hub.json").write_text(status)
        os.symlink(shutil.which("python3"), str(sb.tools / "python3"))
        return sb

    def test_status_connected(self):
        sb = self.hub_sandbox(CONNECTED)
        r = sb.run("paseo-hub", "status")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "connected https://hub.example.test")

    def test_status_not_connected_exits_1(self):
        sb = self.hub_sandbox(NOT_CONNECTED)
        r = sb.run("paseo-hub", "status")
        self.assertEqual(r.returncode, 1)
        self.assertIn("not connected", r.stdout)

    def test_status_daemon_error(self):
        sb = self.hub_sandbox('{"error":{"code":"DAEMON_NOT_RUNNING","message":"Daemon is not running"}}')
        r = sb.run("paseo-hub", "status")
        self.assertEqual(r.returncode, 1)
        self.assertIn("error: Daemon is not running", r.stdout)

    def test_daemon_error_on_stderr_is_reported(self):
        # real paseo prints the DAEMON_NOT_RUNNING JSON on stderr with a non-zero exit
        sb = self.hub_sandbox('{"error":{"code":"DAEMON_NOT_RUNNING","message":"Daemon is not running"}}',
                              STATUS_TO_STDERR="1")
        r = sb.run("paseo-hub", "connect", "https://hub.example.test")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Daemon is not running", r.stderr)
        self.assertNotIn("hub connect", sb.calls())

    def test_connect_skips_when_already_connected(self):
        sb = self.hub_sandbox(CONNECTED, PASEO_HUB_URL="https://hub.example.test/")
        r = sb.run("paseo-hub", "connect")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("already connected", r.stdout)
        self.assertNotIn("hub connect", sb.calls())

    def test_connect_refuses_other_hub(self):
        sb = self.hub_sandbox(CONNECTED)
        r = sb.run("paseo-hub", "connect", "https://other.example.test")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("hub connect", sb.calls())

    def test_connect_enrolls_with_default_permission(self):
        sb = self.hub_sandbox(NOT_CONNECTED, PASEO_HUB_URL="https://hub.example.test")
        r = sb.run("paseo-hub", "connect")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("paseo hub connect https://hub.example.test --permission hub.execute", sb.calls())
        self.assertIn("connected https://hub.example.test", r.stdout)

    def test_connect_remembers_an_explicit_url_for_next_time(self):
        sb = self.hub_sandbox(NOT_CONNECTED)
        r = sb.run("paseo-hub", "connect", "https://hub.example.test/")
        self.assertEqual(r.returncode, 0, r.stderr)
        saved = sb.home / ".config/paseo-hub/url"
        self.assertEqual(saved.read_text().strip(), "https://hub.example.test")
        self.assertEqual(saved.stat().st_mode & 0o777, 0o600)
        (sb.stubs / "hub.json").write_text(NOT_CONNECTED)
        r = sb.run("paseo-hub", "connect")  # no argument: the saved URL is used
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(sb.calls().count("paseo hub connect https://hub.example.test "), 2)

    def test_failed_connect_does_not_save_the_url(self):
        sb = self.hub_sandbox(NOT_CONNECTED, CONNECT_RC="1")
        r = sb.run("paseo-hub", "connect", "https://hub.example.test")
        self.assertEqual(r.returncode, 2)
        self.assertFalse((sb.home / ".config/paseo-hub/url").exists())

    def test_connect_without_url_fails_and_has_no_builtin_default(self):
        sb = self.hub_sandbox(NOT_CONNECTED)
        r = sb.run("paseo-hub", "connect")
        self.assertEqual(r.returncode, 2)
        self.assertIn("no hub URL", r.stderr)
        self.assertNotIn("hub connect", sb.calls())

    def test_connect_rejects_http_and_api_key_argument(self):
        sb = self.hub_sandbox(NOT_CONNECTED)
        self.assertEqual(sb.run("paseo-hub", "connect", "http://hub.example.test").returncode, 2)
        r = sb.run("paseo-hub", "connect", "https://hub.example.test", "--api-key", "s3cret")
        self.assertEqual(r.returncode, 2)
        self.assertNotIn("s3cret", sb.calls())

    def test_connect_reads_key_ref_into_env_not_argv(self):
        sb = self.hub_sandbox(NOT_CONNECTED)
        (sb.stubs / "secret-read").write_text(LOGGER + 'echo hubkey123\n')
        (sb.stubs / "secret-read").chmod(0o755)
        r = sb.run("paseo-hub", "connect", "https://hub.example.test", "--api-key-ref", "op://Infra/Paseo/key")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        self.assertIn("key=hubkey123", calls)
        self.assertNotIn("connect https://hub.example.test --api-key", calls)
        self.assertNotIn("hubkey123", r.stdout + r.stderr)

    def test_agentctl_routes_hub_to_paseo_hub_only(self):
        sb = self.hub_sandbox(CONNECTED)
        (sb.stubs / "paseo-hub").write_text(LOGGER)
        (sb.stubs / "paseo-hub").chmod(0o755)
        self.assertEqual(sb.run("agentctl", "hub", "paseo", "status").returncode, 0)
        self.assertIn("paseo-hub status", sb.calls())
        self.assertEqual(sb.run("agentctl", "hub", "t3").returncode, 2)

    def test_connect_grants_hub_execute_then_lists(self):
        sb = self.hub_sandbox(NOT_CONNECTED, PASEO_HUB_URL="https://hub.example.test")
        r = sb.run("paseo-hub", "connect")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        self.assertIn("paseo hub permissions grant hub.execute", calls)
        self.assertLess(calls.index("permissions grant"), calls.rindex("permissions list"))

    def test_connect_skips_grant_when_already_granted(self):
        sb = self.hub_sandbox(NOT_CONNECTED, PASEO_HUB_URL="https://hub.example.test")
        (sb.stubs / "perms.txt").write_text("hub.execute\n")
        r = sb.run("paseo-hub", "connect")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("permissions grant", sb.calls())
        self.assertIn("hub.execute", r.stdout)

    def test_connect_grants_each_requested_permission(self):
        sb = self.hub_sandbox(NOT_CONNECTED, PASEO_HUB_URL="https://hub.example.test")
        sb.run("paseo-hub", "connect", "--permission", "a.b", "--permission", "c.d")
        calls = sb.calls()
        self.assertIn("permissions grant a.b", calls)
        self.assertIn("permissions grant c.d", calls)

    def test_repo_holds_no_hub_url(self):
        text = (BIN / "executable_paseo-hub").read_text()
        self.assertNotRegex(text, r"https://[a-z0-9.-]+\.[a-z]{2,}")


class PaseoConfigure(SandboxCase):
    """agentctl configure paseo: paseo-setup via sudo, then user-level daemon config."""

    def cfg_sandbox(self, **env):
        sb = self.sandbox(extra_env=env)
        (sb.stubs / "paseo").write_text(HUB_PASEO)
        (sb.stubs / "paseo").chmod(0o755)
        (sb.stubs / "paseo-setup").write_text(LOGGER)
        (sb.stubs / "paseo-setup").chmod(0o755)
        hub = sb.stubs / "paseo-hub"
        hub.write_text('#!/bin/sh\nexec bash "%s" "$@"\n' % (BIN / "executable_paseo-hub"))
        hub.chmod(0o755)
        os.symlink(shutil.which("python3"), str(sb.tools / "python3"))
        return sb

    def test_runs_setup_with_sudo_then_config_reload_and_skills(self):
        sb = self.cfg_sandbox(DAEMON_UP="1")
        r = sb.run("agentctl", "configure", "paseo")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        self.assertRegex(calls, r"sudo \S*paseo-setup --user \S+")
        for line in ("paseo daemon config set daemon.mcp.enabled true",
                     "paseo daemon config set daemon.mcp.injectIntoAgents true",
                     "paseo reload",
                     "skills add getpaseo/paseo -g"):
            self.assertIn(line, calls)
        self.assertLess(calls.index("sudo"), calls.index("daemon config set"))
        self.assertLess(calls.index("daemon config set"), calls.index("paseo reload"))

    def test_second_run_changes_nothing(self):
        sb = self.cfg_sandbox(DAEMON_UP="1")
        sb.run("agentctl", "configure", "paseo")
        (sb.home / ".agents/skills/paseo").mkdir(parents=True)
        sb.log.write_text("")
        r = sb.run("agentctl", "configure", "paseo")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = sb.calls()
        for gone in ("config set", "paseo reload", "skills add"):
            self.assertNotIn(gone, calls)

    def test_skips_skills_when_present(self):
        sb = self.cfg_sandbox(DAEMON_UP="1")
        (sb.home / ".agents/skills/paseo").mkdir(parents=True)
        sb.run("agentctl", "configure", "paseo")
        self.assertNotIn("skills add", sb.calls())

    def test_skips_reload_when_daemon_not_running(self):
        sb = self.cfg_sandbox()
        r = sb.run("agentctl", "configure", "paseo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("daemon config set daemon.mcp.enabled true", sb.calls())
        self.assertNotIn("paseo reload", sb.calls())

    def test_missing_npx_warns_but_succeeds(self):
        sb = self.cfg_sandbox(DAEMON_UP="1")
        (sb.stubs / "npx").unlink()
        r = sb.run("agentctl", "configure", "paseo")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("npx", r.stderr)

    def test_step_failure_never_fails_configure(self):
        sb = self.cfg_sandbox(DAEMON_UP="1")
        (sb.stubs / "npx").write_text(LOGGER + "exit 1\n")
        r = sb.run("agentctl", "configure", "paseo")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_setup_failure_skips_daemon_config(self):
        sb = self.cfg_sandbox(DAEMON_UP="1")
        (sb.stubs / "sudo").write_text(LOGGER + "exit 7\n")
        r = sb.run("agentctl", "configure", "paseo")
        self.assertEqual(r.returncode, 7)
        self.assertNotIn("config set", sb.calls())


class Integration(unittest.TestCase):
    def test_agentsvc_knows_both_targets(self):
        text = (BIN / "executable_agentsvc").read_text()
        for needle in (
            "t3code.service",
            "paseo.service",
            "t3|paseo",
            "update-t3",
            "update-paseo",
        ):
            self.assertIn(needle, text)

    def test_linux_only_ignore_and_macos_cleanup(self):
        ignore = (ROOT / ".chezmoiignore.tmpl").read_text()
        cleanup = (
            ROOT
            / ".chezmoiscripts/02-install/run_once_12-disable-macos-agent-stacks.sh.tmpl"
        ).read_text()
        for name in ALL_SCRIPTS:
            self.assertIn(".local/bin/" + name, ignore, name)
            self.assertIn(".local/bin/" + name + '"', cleanup, name)

    def test_casks_present_in_mac_host_overlay(self):
        # Brewfile_personal / Brewfile_pro are frozen legacy manifests
        # (sha256-pinned in docs/PACKAGE_BASELINE_2026-11-14.json): new casks go
        # to the host overlay (Orca, which used to sit there, is retired).
        text = (ROOT / "dot_private" / "Brewfile_JeromeSacMiniM6").read_text()
        self.assertIn('cask "t3-code"', text)
        self.assertIn('cask "paseo"', text)


if __name__ == "__main__":
    unittest.main()
