#!/usr/bin/env python3
"""retire-agent-stacks: cursor-agent/cursor-worker, Orca and Happy leave every host
(decision 2026-12-02) and never come back.

Runs the real helper and the real uninstallers in a sandbox HOME, with a fake
system root (RETIRE_SYSROOT) and stub systemctl / sudo / brew / nft / agent-alert.
"""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN_SRC = ROOT / "dot_local/bin"
HELPER = BIN_SRC / "executable_retire-agent-stacks"
WRAPPER = (
    ROOT
    / ".chezmoiscripts/03-configure/run_onchange_after_20-retire-agent-stacks.sh.tmpl"
)
IGNORE = ROOT / ".chezmoiignore.tmpl"
DEPLOYED = (
    "retire-agent-stacks",
    "cursor-uninstall",
    "orca-uninstall",
    "happy-uninstall",
)

# One log line per call, even for multi-line arguments (alert bodies).
LOGGER = (
    "#!/usr/bin/env bash\n"
    '{ printf "%s " "$(basename "$0")" "$@" | tr "\\n" " "; echo; } >> "$STUB_LOG"\n'
)
# Simulate both available and unavailable passwordless sudo without running
# anything. Any invocation of this stub is a regression.
SUDO = """#!/usr/bin/env bash
echo "sudo $*" >> "$STUB_LOG"
[ "${STUB_SUDO_OK:-0}" = 1 ]
"""
# brew: installed casks/taps live in files so uninstall is observable.
BREW = """#!/usr/bin/env bash
echo "brew $*" >> "$STUB_LOG"
casks="$STUB_STATE/casks"; taps="$STUB_STATE/taps"
touch "$casks" "$taps"
case "$1 $2" in
  "list --cask") grep -qx "$3" "$casks"; exit ;;
  "uninstall --cask") grep -vx "$3" "$casks" > "$casks.new"; mv "$casks.new" "$casks"; exit 0 ;;
esac
case "$1" in
  tap)   cat "$taps"; exit 0 ;;
  untap) grep -vx "$2" "$taps" > "$taps.new"; mv "$taps.new" "$taps"; exit 0 ;;
esac
exit 0
"""


class Sandbox:
    def __init__(self, test, sudo_ok=True, os_name="Linux"):
        self.tmp = Path(tempfile.mkdtemp(prefix="retire-"))
        test.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.sys = self.tmp / "sysroot"
        self.stubs = self.tmp / "stubs"
        self.state = self.tmp / "stubstate"
        self.log = self.tmp / "calls.log"
        for d in (self.home, self.sys, self.stubs, self.state):
            d.mkdir()
        self.log.write_text("")
        self.bin = self.home / ".local/bin"
        self.bin.mkdir(parents=True)
        self.sudo_ok = sudo_ok
        self.os_name = os_name
        for name in DEPLOYED:
            dst = self.bin / name
            shutil.copy(BIN_SRC / ("executable_" + name), dst)
            dst.chmod(0o755)
        for name, body in (
            ("systemctl", LOGGER),
            ("nft", LOGGER),
            ("sudo", SUDO),
            ("brew", BREW),
        ):
            self.write_exec(self.stubs / name, body)
        self.write_exec(self.bin / "agent-alert", LOGGER)

    @staticmethod
    def write_exec(path, body):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        path.chmod(0o755)

    def touch(self, rel, base=None, text="x\n"):
        p = (base or self.sys) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        return p

    # --- fixtures ---------------------------------------------------------
    def with_cursor(self):
        store = self.home / ".local/share/cursor-agent/versions/2026.11.22/cursor-agent"
        self.write_exec(store, "#!/bin/sh\n")
        (self.bin / "cursor-agent").symlink_to(store)
        units = self.home / ".config/systemd/user"
        for u in (
            "cursor-worker.service",
            "cursor-update.service",
            "cursor-update.timer",
        ):
            self.touch(u, units)
        self.touch("cursor-worker.service.d/override.conf", units)
        self.touch("cli-config.json", self.home / ".cursor")
        self.touch("worker.env", self.home / ".config/cursor")
        self.write_exec(self.bin / "cursor-setup", "#!/bin/sh\n")
        self.write_exec(self.bin / "update-cursor-agent", "#!/bin/sh\n")

    def with_orca(self):
        for rel in (
            "opt/orca/orca-linux.AppImage",
            "etc/systemd/system/orca-serve.service",
            "etc/systemd/system/orca-serve.service.d/zz-alert.conf",
            "etc/systemd/system/orca-update.timer",
            "etc/systemd/system/orca-health.timer",
            "etc/systemd/system/orca-firewall.service",
            "etc/orca/orca-guard.nft",
            "etc/orca-alert.conf",
            "usr/local/bin/update-orca",
            "usr/local/bin/orca-health",
            "var/lib/orca-health/fails",
        ):
            self.touch(rel)
        # Shared with Paseo: must survive.
        self.touch("usr/local/bin/agent-alert")
        self.touch("etc/agent-alert.conf", text="ALERT_TELEGRAM_BOT_TOKEN=secret\n")
        for w in (
            "orca-setup",
            "orca-gui",
            "orca-health",
            "orca-pair",
            "orca-version",
            "update-orca",
        ):
            self.write_exec(self.bin / w, "#!/bin/sh\n")
        skill = self.touch(
            "orca-cli/SKILL.md",
            self.home / ".claude/skills",
            text="---\nname: orca-cli\ndescription: Use the public `orca` CLI\n",
        )
        self.touch(
            "computer-use/SKILL.md",
            self.home / ".claude/skills",
            text="Use Orca's computer-use CLI\n",
        )
        # Someone else's computer-use skill (no Orca in it) is left alone.
        self.touch(
            "computer-use/SKILL.md",
            self.home / ".codex/skills",
            text="Anthropic computer use helper\n",
        )
        self.touch("settings.json", self.home / ".config/orca")
        return skill

    def with_happy(self):
        for rel in (
            "usr/local/bin/happy-agent",
            "usr/local/bin/happy-agent.prev",
            "usr/local/bin/happy-setup",
            "usr/local/sbin/happy-health",
            "etc/systemd/system/happy-agent.service",
            "etc/systemd/system/happy-health.service",
            "etc/systemd/system/happy-health.timer",
            "var/lib/happy-health/fails",
        ):
            self.touch(rel)
        self.touch("agent/settings.json", self.home / ".happy")
        self.write_exec(self.bin / "happy-setup", "#!/bin/sh\n")

    def with_casks(self, casks=(), taps=()):
        (self.state / "casks").write_text("".join(c + "\n" for c in casks))
        (self.state / "taps").write_text("".join(t + "\n" for t in taps))

    # --- run ----------------------------------------------------------------
    def env(self, **extra):
        env = {
            "HOME": str(self.home),
            "USER": "tester",
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
            "PATH": f"{self.stubs}:/usr/bin:/bin",
            "STUB_LOG": str(self.log),
            "STUB_STATE": str(self.state),
            "STUB_SUDO_OK": "1" if self.sudo_ok else "0",
            "RETIRE_OS": self.os_name,
            "RETIRE_SYSROOT": str(self.sys),
            "RETIRE_KEEP_ORCA_GUI": "0",
        }
        env.update(extra)
        return env

    def run(self, *args, **extra):
        return subprocess.run(
            ["bash", str(self.bin / "retire-agent-stacks"), *args],
            env=self.env(**extra),
            text=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
        )

    def calls(self):
        return [
            line.strip() for line in self.log.read_text().splitlines() if line.strip()
        ]

    def marker(self, name):
        return self.home / ".local/state/install-ai/opt-out" / name


class RemovalLinux(unittest.TestCase):
    def test_linux_reports_system_cleanup_with_or_without_passwordless_sudo(self):
        for sudo_ok in (True, False):
            with self.subTest(sudo_ok=sudo_ok):
                sb = Sandbox(self, sudo_ok=sudo_ok)
                sb.with_cursor()
                skill = sb.with_orca()
                sb.with_happy()
                r = sb.run()
                out = r.stdout + r.stderr
                self.assertEqual(r.returncode, 3, out)
                self.assertIn("Orca: administrator cleanup required", out)
                self.assertIn("Happy: administrator cleanup required", out)
                self.assertNotIn("sudo ", out)

                calls = sb.calls()
                self.assertFalse(any(c.startswith("sudo ") for c in calls), calls)
                self.assertFalse(
                    any(c.startswith(("systemctl disable", "nft ")) for c in calls),
                    calls,
                )
                for rel in (
                    "opt/orca/orca-linux.AppImage",
                    "etc/systemd/system/orca-serve.service",
                    "etc/systemd/system/happy-agent.service",
                    "usr/local/bin/happy-agent",
                    "usr/local/bin/happy-agent.prev",
                    "usr/local/bin/agent-alert",
                    "etc/agent-alert.conf",
                ):
                    self.assertTrue((sb.sys / rel).exists(), rel)

                # User-scope cleanup, backups and no-reinstall markers still work.
                self.assertFalse((sb.bin / "cursor-agent").is_symlink())
                self.assertFalse((sb.home / ".local/share/cursor-agent").exists())
                self.assertEqual(list((sb.home / ".config/systemd/user").glob("cursor-*")), [])
                stop = calls.index(
                    "systemctl --user disable --now cursor-worker.service cursor-update.timer"
                )
                self.assertLess(stop, calls.index("systemctl --user daemon-reload"))
                for w in (
                    "cursor-setup",
                    "update-cursor-agent",
                    "orca-setup",
                    "orca-gui",
                    "update-orca",
                    "happy-setup",
                ):
                    self.assertFalse((sb.bin / w).exists(), w)
                self.assertFalse(skill.exists())
                backups = (sb.home / ".local/state/retire-agent-stacks/backup").rglob("SKILL.md")
                self.assertEqual(len(list(backups)), 2)
                self.assertTrue((sb.home / ".codex/skills/computer-use/SKILL.md").exists())
                for d in (".cursor", ".config/cursor", ".happy", ".config/orca"):
                    self.assertTrue((sb.home / d).exists(), d)
                for name in ("cursor", "orca", "happy"):
                    self.assertTrue(sb.marker(name).exists(), name)
                alerts = [c for c in calls if c.startswith("agent-alert")]
                self.assertEqual(len(alerts), 1, calls)
                self.assertIn("--category chezmoi", alerts[0])
                self.assertIn("system cleanup pending", alerts[0])

    def test_reports_partial_system_removals(self):
        for name, rel in (
            ("Orca", "etc/systemd/system/orca-alert@.service"),
            ("Orca", "etc/systemd/system/orca-update.timer.d/override.conf"),
            ("Happy", "usr/local/bin/happy-agent.prev"),
        ):
            with self.subTest(rel=rel):
                sb = Sandbox(self)
                leftover = sb.touch(rel)
                self.assertEqual(sb.run("--check").returncode, 1)
                r = sb.run()
                self.assertEqual(r.returncode, 3, r.stderr)
                self.assertIn(f"{name}: administrator cleanup required", r.stderr)
                self.assertTrue(leftover.exists())
                self.assertFalse(any(c.startswith("sudo ") for c in sb.calls()))

    def test_failed_step_alerts_and_exits_1(self):
        sb = Sandbox(self)
        sb.with_cursor()
        sb.write_exec(sb.bin / "cursor-uninstall", "#!/bin/sh\nexit 7\n")
        r = sb.run()
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("exit 7", r.stderr)
        self.assertTrue(any(c.startswith("agent-alert") for c in sb.calls()))

    def test_idempotent_second_run_is_a_noop(self):
        sb = Sandbox(self)
        sb.with_cursor()
        self.assertEqual(sb.run().returncode, 0)
        sb.log.write_text("")
        r = sb.run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("nothing left", r.stdout)
        self.assertEqual(sb.calls(), [])
        self.assertEqual(sb.run("--check").returncode, 0)

    def test_clean_host_does_nothing_but_writes_markers(self):
        sb = Sandbox(self)
        r = sb.run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(sb.calls(), [])
        self.assertTrue(sb.marker("orca").exists())

    def test_dry_run_changes_nothing(self):
        sb = Sandbox(self)
        sb.with_cursor()
        sb.with_orca()
        sb.with_happy()
        self.assertEqual(sb.run("--check").returncode, 1)
        r = sb.run("--dry-run")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("Orca: system cleanup pending", r.stdout)
        self.assertIn("Happy: system cleanup pending", r.stdout)
        self.assertNotIn("sudo ", r.stdout)
        self.assertIn(f"+ {sb.bin}/cursor-uninstall -y", r.stdout)
        self.assertTrue((sb.bin / "cursor-agent").is_symlink())
        self.assertTrue((sb.sys / "opt/orca").exists())
        self.assertFalse(sb.marker("cursor").exists())
        self.assertEqual([c for c in sb.calls() if not c.startswith("brew")], [])


class RemovalMacOS(unittest.TestCase):
    def test_casks_tap_and_cursor_binary_removed(self):
        sb = Sandbox(self, os_name="Darwin")
        sb.with_cursor()
        sb.with_casks(
            casks=("cursor-cli", "stablyai/orca/orca", "cursor"),
            taps=("stablyai/orca",),
        )
        r = sb.run()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = sb.calls()
        self.assertIn("brew uninstall --cask cursor-cli", calls)
        self.assertIn("brew uninstall --cask stablyai/orca/orca", calls)
        self.assertIn("brew untap stablyai/orca", calls)
        self.assertFalse(any("--zap" in c for c in calls), calls)
        self.assertFalse(any(c.startswith("sudo") for c in calls), calls)
        # The Cursor IDE stays.
        self.assertEqual((sb.state / "casks").read_text(), "cursor\n")
        self.assertFalse((sb.bin / "cursor-agent").is_symlink())
        sb.log.write_text("")
        self.assertIn("nothing left", sb.run().stdout)

    def test_work_mac_keeps_orca_gui_and_skills(self):
        # mac-pro (work MacBook Air) uses Orca daily: only cursor-cli goes.
        sb = Sandbox(self, os_name="Darwin")
        sb.with_casks(
            casks=("cursor-cli", "stablyai/orca/orca", "cursor"),
            taps=("stablyai/orca",),
        )
        skill = sb.home / ".claude/skills/orca-cli"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("Orca CLI skill\n")
        r = sb.run(RETIRE_KEEP_ORCA_GUI="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = sb.calls()
        self.assertIn("brew uninstall --cask cursor-cli", calls)
        self.assertFalse(any("orca" in c for c in calls), calls)
        self.assertTrue((skill / "SKILL.md").exists())
        self.assertEqual(sb.run("--check", RETIRE_KEEP_ORCA_GUI="1").returncode, 0)

    def test_keep_orca_gui_ignored_on_linux(self):
        sb = Sandbox(self)
        sb.with_orca()
        # The macOS-only flag must not hide Linux Orca leftovers.
        r = sb.run("--check", RETIRE_KEEP_ORCA_GUI="1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)


class NoReinstall(unittest.TestCase):
    def run_tool(self, name, *args):
        return subprocess.run(
            ["bash", str(BIN_SRC / ("executable_" + name)), *args],
            text=True,
            capture_output=True,
            stdin=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin", "HOME": tempfile.gettempdir()},
        )

    def test_agentsvc_refuses_retired_targets(self):
        for target in ("orca", "cursor", "happy"):
            r = self.run_tool("agentsvc", "update", target)
            self.assertNotEqual(r.returncode, 0, target)
            self.assertIn("retired", r.stderr, target)

    def test_agentctl_only_uninstalls_retired_tools(self):
        for action in ("install", "configure", "update", "pair", "status"):
            for tool in ("orca", "cursor", "happy"):
                r = self.run_tool("agentctl", action, tool)
                self.assertNotEqual(r.returncode, 0, (action, tool))
                self.assertIn("retired", r.stderr, (action, tool))

    def test_no_installer_or_updater_left(self):
        for name in (
            "cursor-setup",
            "update-cursor-agent",
            "orca-setup",
            "orca-gui",
            "orca-health",
            "orca-pair",
            "orca-version",
            "update-orca",
            "happy-setup",
        ):
            self.assertFalse((BIN_SRC / ("executable_" + name)).exists(), name)
        for name in ("agents-update", "agent-host-setup", "sysup", "install-ai"):
            text = (BIN_SRC / ("executable_" + name)).read_text()
            self.assertNotIn("cursor.com/install", text, name)
            self.assertNotIn("update-cursor-agent", text, name)
            self.assertNotIn('"cursor-agent:', text, name)
            self.assertNotIn("orca-setup", text, name)
            self.assertNotIn("happy-setup", text, name)

    def test_chezmoi_no_longer_deploys_their_units_or_wrappers(self):
        units = ROOT / "dot_config/systemd/user"
        self.assertEqual(list(units.glob("cursor-*")), [])
        text = IGNORE.read_text()
        self.assertNotIn('cursor-agent")', text)  # no stat gate needed any more
        reload = (
            ROOT / ".chezmoiscripts/03-configure/"
            "run_onchange_after_reload-agent-units.sh.tmpl"
        ).read_text()
        self.assertNotIn("cursor-", reload)


class WrapperAndPortability(unittest.TestCase):
    def test_wrapper_never_fails_apply_and_tracks_the_helper(self):
        text = WRAPPER.read_text()
        self.assertIn(
            'include "dot_local/bin/executable_retire-agent-stacks" | sha256sum', text
        )
        for name in ("cursor-uninstall", "orca-uninstall"):
            self.assertIn(
                f'include "dot_local/bin/executable_{name}" | sha256sum', text
            )
        self.assertIn('eq .chezmoi.os "linux"', text)
        self.assertIn('eq .chezmoi.os "darwin"', text)
        self.assertIn("</dev/null || echo", text)
        self.assertTrue(text.rstrip().endswith("exit 0\n{{- end -}}".rstrip()))
        self.assertNotIn("set -e", text)

    def test_wrapper_runs_helper_with_minimal_env(self):
        body = (
            WRAPPER.read_text()
            .split("#!/usr/bin/env bash", 1)[1]
            .rsplit("{{- end -}}", 1)[0]
        )
        body = re.sub(r"\{\{.*?\}\}", "", body)
        with tempfile.TemporaryDirectory() as home:
            r = subprocess.run(
                ["bash", "-c", body],
                env={"HOME": home, "PATH": "/usr/bin:/bin"},
                text=True,
                capture_output=True,
            )
            self.assertEqual(r.returncode, 0)
            self.assertIn("missing, skipped", r.stderr)
            b = Path(home, ".local/bin")
            b.mkdir(parents=True)
            Sandbox.write_exec(b / "retire-agent-stacks", "#!/bin/sh\nexit 1\n")
            r = subprocess.run(
                ["bash", "-c", body],
                env={"HOME": home, "PATH": "/usr/bin:/bin"},
                text=True,
                capture_output=True,
            )
            self.assertEqual(r.returncode, 0)
            self.assertIn("finished with exit 1", r.stderr)

    def test_wrapper_reports_pending_without_elevation_or_apply_failure(self):
        sb = Sandbox(self)
        sb.with_happy()
        body = (
            WRAPPER.read_text()
            .split("#!/usr/bin/env bash", 1)[1]
            .rsplit("{{- end -}}", 1)[0]
        )
        body = re.sub(r"\{\{.*?\}\}", "", body)
        r = subprocess.run(
            ["bash", "-c", body],
            env=sb.env(),
            text=True,
            capture_output=True,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Happy: administrator cleanup required", r.stderr)
        self.assertIn("finished with exit 3", r.stderr)
        self.assertTrue((sb.sys / "usr/local/bin/happy-agent").exists())
        self.assertFalse(any(c.startswith("sudo ") for c in sb.calls()))

    def test_helper_is_bash_32_safe(self):
        # Stock macOS bash 3.2: no associative arrays, case modification,
        # mapfile/readarray, [[ -v ]], &>> or ${var@...}; and no arrays at all
        # (empty "${a[@]}" is an error under set -u on 3.2).
        text = HELPER.read_text()
        for bad in (
            "declare -A",
            "mapfile",
            "readarray",
            "[[ -v",
            "&>>",
            ",,}",
            "^^}",
            "@Q}",
            "[@]",
        ):
            self.assertNotIn(bad, text, bad)
        r = subprocess.run(["bash", "-n", str(HELPER)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_uninstallers_keep_shared_alerting(self):
        for name in ("orca-uninstall", "happy-uninstall"):
            text = (BIN_SRC / ("executable_" + name)).read_text()
            code = "\n".join(
                line for line in text.splitlines() if not line.lstrip().startswith("#")
            )
            self.assertNotRegex(code, r"rm [^\n]*agent-alert", name)
            self.assertNotIn("orca-setup", code, name)
            self.assertNotRegex(code, r"(^|[;&|]\s*)(exec\s+)?\S*happy-setup\s", name)
            self.assertNotIn("sudo -E", code, name)


if __name__ == "__main__":
    unittest.main()
