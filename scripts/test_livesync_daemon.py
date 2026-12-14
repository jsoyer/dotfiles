#!/usr/bin/env python3
"""livesync daemon mode (Linux): setup --mode daemon, the unit template, --daemon-exec,
--alert-on-exit, --pause-daemon, the instance lock shared with the daemon, uninstall of
the units, `agentsvc livesync`, and the real livesync-update restarting the units.

Every external command is a fake in a sandbox PATH that logs its argv (systemctl,
loginctl, sudo, node, agent-alert, livesync-update, journalctl); HOME is a temporary
directory. No network, no real systemd. Every fake secret value starts with `TEST-`.
Python 3.9 compatible.
"""

import json
import os
import re
import signal
import stat
import subprocess
import tempfile
import threading
import time
import unittest

import test_livesync_cli as C
import test_livesync_update as U

ROOT = C.ROOT
BIN = C.BIN
AGENTSVC = BIN / "executable_agentsvc"
UNIT_SRC = ROOT / "dot_local/share/livesync-cli/livesync-mirror@.service"

NODE = r"""#!/bin/bash
[ "$1" = "--version" ] && { echo "v22.22.1"; exit 0; }
echo "node $0 $*" >> "$CALLS"
printf 'NODE\n' >> "$NODECALLS"
for a in "$@"; do printf 'ARG:%s\n' "$a" >> "$NODECALLS"; done
prev=""; vault=""; settings=""
for a in "$@"; do
  [ "$prev" = --vault ] && vault="$a"
  [ "$prev" = --settings ] && settings="$a"
  prev="$a"
done
case " $* " in
  *" daemon "*)
    [ -n "${FAKE_NODE_PIDFILE:-}" ] && echo $$ > "$FAKE_NODE_PIDFILE"
    exec sleep "${FAKE_DAEMON_SLEEP:-30}" ;;
  *" fetch "*)
    if [ -n "${FAKE_FETCH_FAIL:-}" ]; then
      [ -n "${FAKE_FETCH_DB:-}" ] && echo ldb > "$2/000001.ldb"
      exit 1
    fi
    [ -n "${FAKE_FETCH_CHECK_LOCK:-}" ] && ls "$HOME"/.local/state/livesync-cli/*.lock/pid >> "$FAKE_FETCH_CHECK_LOCK" 2>&1
    for f in ${FAKE_FETCH_FILES:-}; do mkdir -p "$(dirname "$vault/$f")"; echo x > "$vault/$f"; done
    [ -n "${FAKE_FETCH_DB:-}" ] && echo ldb > "$2/000001.ldb"
    if [ -n "${FAKE_FETCH_REWRITE:-}" ]; then
      rm -f "$settings"
      (umask 022; echo '{"passphrase": "TEST-rewritten"}' > "$settings")
    fi
    exit 0 ;;
esac
[ -n "${FAKE_NODE_SLEEP:-}" ] && exec sleep "$FAKE_NODE_SLEEP"
[ -n "${FAKE_NODE_FAIL:-}" ] && exit 7
echo "node-output"
exit 0
"""

SYSTEMCTL = r"""#!/bin/bash
echo "systemctl $*" >> "$CALLS"
A="$ACTIVEFILE"
case "$*" in
  *"show -p ActiveState"*)
    if [ -n "${FAKE_ACTIVE_STATE:-}" ]; then echo "$FAKE_ACTIVE_STATE"
    elif [ -e "$A" ]; then echo active; else echo inactive; fi
    exit 0 ;;
  *is-active*) [ -e "$A" ]; exit $? ;;
  *is-enabled*) [ -e "$A" ] || [ -n "${FAKE_ENABLED:-}" ]; exit $? ;;
  *"disable --now"*)
    echo "xdg=${XDG_RUNTIME_DIR:-unset}" >> "$CALLS.xdg"
    [ -n "${FAKE_DISABLE_FAIL:-}" ] && exit 1
    rm -f "$A"; exit 0 ;;
  *"try-restart "*)
    [ -n "${FAKE_RESTART_FAIL:-}" ] && exit 1
    exit 0 ;;
  *"enable --now"*)
    [ -n "${FAKE_ENABLE_FAIL:-}" ] && exit 1
    [ -z "${FAKE_STAY_INACTIVE:-}" ] && : > "$A"
    exit 0 ;;
  *" stop "*)
    if [ -n "${FAKE_STOP_PIDFILE:-}" ]; then
      ( sleep "${FAKE_STOP_DELAY:-1}"; kill "$(cat "$FAKE_STOP_PIDFILE")"; rm -f "$A" ) >/dev/null 2>&1 &
    else
      rm -f "$A"
    fi
    exit 0 ;;
  *" start "*) : > "$A"; exit 0 ;;
  *list-units*) printf '%b' "${FAKE_UNITS:-}"; exit 0 ;;
esac
exit 0
"""
LOGINCTL = r"""#!/bin/bash
echo "loginctl $*" >> "$CALLS"
case "$1" in
  show-user) echo "Linger=${FAKE_LINGER:-no}" ;;
  enable-linger) exit "${FAKE_LOGINCTL_RC:-0}" ;;
esac
exit 0
"""
SUDO = '#!/bin/sh\necho "sudo $*" >> "$CALLS"\nexit "${FAKE_SUDO_RC:-0}"\n'
ALERT = '#!/bin/sh\necho "agent-alert $*" >> "$CALLS"\n'
JOURNALCTL = '#!/bin/sh\necho "journalctl $*" >> "$CALLS"\n'


class DBox(C.Box):
    def __init__(self, tmp, alert=True):
        super().__init__(tmp)
        C.exe(self.tools / "livesync-settings", C.SETTINGS.read_text())
        C.exe(self.tools / "node", NODE)
        C.exe(self.tools / "systemctl", SYSTEMCTL)
        C.exe(self.tools / "loginctl", LOGINCTL)
        C.exe(self.tools / "sudo", SUDO)
        C.exe(self.tools / "journalctl", JOURNALCTL)
        if alert:
            C.exe(self.tools / "agent-alert", ALERT)
        (self.share / UNIT_SRC.name).write_text(UNIT_SRC.read_text())
        self.activefile = self.root / "unit-active"
        self.units = self.home / ".config/systemd/user"
        self.procs = []

    def env(self, **extra):
        base = dict(
            USER="tester", ACTIVEFILE=str(self.activefile), LIVESYNC_ACTIVATE_WAIT="0"
        )
        base.update(extra)
        return super().env(**base)

    def set_active(self, on=True):
        if on:
            self.activefile.write_text("")
        elif self.activefile.exists():
            self.activefile.unlink()

    def dsetup(self, name="noxys", *more, **extra):
        args = ["--instance", name, "--mode", "daemon"]
        if "novault" not in extra:
            args += ["--vault", str(self.vault / name)]
        extra.pop("novault", None)
        return self.setup(*args, *more, **extra)

    def daemon_ready(self, name="noxys", vault_files=("Note.md",), db=True, **extra):
        """An installed daemon-mode instance with settings, a populated vault and DB."""
        rc, out, err = self.dsetup(
            name, FAKE_FETCH_FILES=" ".join(vault_files), FAKE_FETCH_DB="1" if db else "", **extra
        )
        self.write_settings(name)
        return rc, out, err

    def make_instance(self, name="noxys", mode="daemon", vault_files=("Note.md",), db=True, interval=""):
        """Write an instance by hand (no setup): config, vault and database."""
        d = self.cfg / name
        d.mkdir(parents=True, exist_ok=True)
        dbdir = self.share / name / "db"
        dbdir.mkdir(parents=True, exist_ok=True)
        vault = self.vault / name
        vault.mkdir(parents=True, exist_ok=True)
        (d / "instance.env").write_text(
            'LIVESYNC_MODE="%s"\nLIVESYNC_VAULT="%s"\nLIVESYNC_DB="%s"\n'
            'LIVESYNC_INTERVAL="%s"\nLIVESYNC_WRITE_PREFIXES=""\n' % (mode, vault, dbdir, interval)
        )
        self.write_settings(name)
        for f in vault_files:
            (vault / f).parent.mkdir(parents=True, exist_ok=True)
            (vault / f).write_text("x")
        if db:
            (dbdir / "000001.ldb").write_text("ldb")
        # the payload (livesync-update fake) so that the wrapper finds node and index.cjs
        rel = self.lib / "releases" / C.REL
        (rel / "dist").mkdir(parents=True, exist_ok=True)
        (rel / "dist/index.cjs").write_text("js")
        (rel / "node-path").write_text(str(self.tools / "node") + "\n")
        if not (self.lib / "current").exists():
            os.symlink("releases/" + C.REL, self.lib / "current")
        return vault, dbdir

    def start_daemon(self, name="noxys", **extra):
        p = subprocess.Popen(
            ["bash", str(C.WRAP), "--instance", name, "--daemon-exec"],
            env=self.env(INVOCATION_ID="inv-1", **extra),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.procs.append(p)
        threading.Thread(target=p.wait, daemon=True).start()  # reap it like systemd would
        lock = self.state / (name + ".lock/pid")
        for _ in range(100):
            if lock.exists() and lock.read_text().strip():
                return p
            time.sleep(0.05)
        raise AssertionError("the fake daemon never took the lock")

    def kill_all(self):
        for p in self.procs:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
            try:
                p.wait(timeout=5)
            except Exception:
                pass

    def lines(self):
        return self.calls_text().splitlines()

    def calls_with(self, word):
        return [ln for ln in self.lines() if word in ln]


class DBase(unittest.TestCase):
    alert = True

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = DBox(self._tmp.name, alert=self.alert)
        self.addCleanup(self.box.kill_all)

    def exec_daemon(self, name="noxys", **extra):
        return self.box.run(C.WRAP, "--instance", name, "--daemon-exec", **extra)

    def wrap_env(self, **extra):
        return self.box.run(C.WRAP, **extra)


# ============================================================ unit template
class UnitTemplateTest(unittest.TestCase):
    EXPECTED = """[Unit]
Description=Self-hosted LiveSync CLI daemon (%i)
After=network-online.target
Wants=network-online.target
StartLimitIntervalSec=300
StartLimitBurst=5
[Service]
Type=exec
EnvironmentFile=%h/.config/livesync-cli/%i/instance.env
ExecStart=%h/.local/bin/livesync --instance %i --daemon-exec
Restart=on-failure
RestartSec=10
TimeoutStartSec=300
RuntimeMaxSec=6h
LimitNOFILE=65536
UMask=0077
NoNewPrivileges=yes
RestartPreventExitStatus=4
ExecStopPost=%h/.local/bin/livesync --instance %i --alert-on-exit
SyslogIdentifier=livesync-mirror-%i
[Install]
WantedBy=default.target
""".splitlines()

    def test_every_contract_line_is_present_and_nothing_else(self):
        lines = [ln for ln in UNIT_SRC.read_text().splitlines() if ln.strip() and not ln.startswith("#")]
        self.assertEqual(lines, self.EXPECTED)

    def test_runtime_max_guard_restarts_and_stays_coherent_with_start_limits(self):
        text = UNIT_SRC.read_text()
        self.assertIn("RuntimeMaxSec=6h", text)
        # RuntimeMaxSec expiry gives SERVICE_RESULT=timeout, which Restart=on-failure restarts
        self.assertIn("Restart=on-failure", text)
        self.assertNotIn("Restart=no", text)
        # 6 h is far above the 5 min start-limit window and the 4-5 min Pi startup
        self.assertGreater(6 * 3600, 10 * 300)

    def test_hardening_and_no_debug_nor_secret(self):
        text = UNIT_SRC.read_text()
        self.assertIn("UMask=0077", text)
        self.assertIn("NoNewPrivileges=yes", text)
        self.assertIn("RestartPreventExitStatus=4", text)
        unit_section = text.split("[Service]")[0]
        self.assertIn("StartLimitIntervalSec=300", unit_section)  # [Unit], not [Service]
        self.assertIn("StartLimitBurst=5", unit_section)
        self.assertNotIn("--debug", text)
        self.assertIsNone(re.search(r"(?i)password|passphrase|couchdb|TEST-|op://", text))
        self.assertNotIn("--system", text)

    def test_no_fleet_hostname(self):
        self.assertIsNone(re.search(C.FLEET_HOSTS, UNIT_SRC.read_text()))


# ============================================================== setup guards
class SetupGuardsTest(DBase):
    def nothing_written(self):
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertFalse(self.box.units.exists() and any(self.box.units.iterdir()))
        self.assertNotIn("livesync-update", self.box.calls_text())
        self.assertNotIn("enable", self.box.calls_text())
        self.assertNotIn("fetch", self.box.calls_text())

    def test_syncthing_folder_in_the_vault_is_code_4(self):
        (self.box.vault / "noxys").mkdir(parents=True)
        (self.box.vault / "noxys/.stfolder").mkdir()
        rc, _, err = self.box.dsetup()
        self.assertEqual(rc, 4, err)
        self.assertIn("Syncthing", err)
        self.nothing_written()

    def test_syncthing_folder_in_home_or_a_parent_is_code_4(self):
        for parent in (self.box.home, self.box.vault):
            parent.mkdir(parents=True, exist_ok=True)
            (parent / ".stfolder").mkdir()
            rc, _, err = self.box.dsetup()
            self.assertEqual(rc, 4, (str(parent), err))
            self.nothing_written()
            (parent / ".stfolder").rmdir()

    def test_cli_mode_is_not_concerned_by_the_daemon_guards(self):
        (self.box.vault / "noxys").mkdir(parents=True)
        (self.box.vault / "noxys/.stfolder").mkdir()
        rc, _, err = self.box.setup("--instance", "noxys", "--vault", str(self.box.vault / "noxys"))
        self.assertEqual(rc, 0, err)

    def test_existing_database_with_an_empty_vault_is_code_4_without_fetch(self):
        (self.box.share / "noxys/db").mkdir(parents=True)
        (self.box.share / "noxys/db/000001.ldb").write_text("ldb")
        self.box.write_settings("noxys")
        for prep in (lambda: None, lambda: (self.box.vault / "noxys/.git").mkdir(parents=True)):
            prep()
            rc, _, err = self.box.dsetup()
            self.assertEqual(rc, 4, err)
            self.assertNotIn("fetch", self.box.calls_text())
            self.assertNotIn("enable", self.box.calls_text())

    def test_empty_database_with_a_non_empty_vault_is_code_4_without_fetch(self):
        (self.box.vault / "noxys").mkdir(parents=True)
        (self.box.vault / "noxys/Note.md").write_text("newer note")
        self.box.write_settings("noxys")
        rc, _, err = self.box.dsetup()
        self.assertEqual(rc, 4, err)
        self.assertIn("coffre non vide sans base", err)
        self.assertIn("risque d'écraser des notes plus récentes", err)
        self.assertNotIn("fetch", self.box.calls_text())
        self.assertEqual((self.box.vault / "noxys/Note.md").read_text(), "newer note")

    def test_workstation_guard_still_comes_first(self):
        rc, _, _ = self.box.dsetup(DISPLAY=":0")
        self.assertEqual(rc, 4)
        self.assertEqual(self.box.calls_text(), "")

    def test_no_systemd_on_the_host_is_refused_before_any_write(self):
        os.unlink(self.box.tools / "systemctl")
        rc, _, err = self.box.dsetup()
        self.assertEqual(rc, 2, err)
        self.assertIn("systemd", err)
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertNotIn("livesync-update", self.box.calls_text())


# ================================================================= bootstrap
class BootstrapTest(DBase):
    def test_empty_vault_and_empty_database_bootstrap_with_fetch_then_activate(self):
        self.box.write_settings("noxys")
        rc, out, err = self.box.dsetup(
            FAKE_FETCH_FILES="Note.md sub/Other.md", FAKE_FETCH_DB="1"
        )
        self.assertEqual(rc, 0, err)
        b = self.box
        fetch = [ln for ln in b.lines() if ln.startswith("node ") and " fetch " in ln]
        self.assertEqual(len(fetch), 1, b.calls_text())
        db = b.share / "noxys/db"
        want = "%s --settings %s --vault %s fetch --force --write-settings" % (
            db,
            b.cfg / "noxys/settings.json",
            b.vault / "noxys",
        )
        self.assertTrue(fetch[0].endswith(want), fetch[0])
        # the node is the absolute path recorded by livesync-update, never bare `node`
        self.assertTrue(fetch[0].startswith("node %s " % (b.tools / "node")), fetch[0])
        lines = b.lines()
        order = [
            i for i, ln in enumerate(lines)
            if ln.startswith(("livesync-update", "node ", "systemctl --user daemon-reload", "systemctl --user enable"))
        ]
        kinds = [lines[i].split(" ")[0] + (" " + lines[i].split(" ")[2] if lines[i].startswith("systemctl") else "") for i in order]
        self.assertEqual(kinds, ["livesync-update", "node", "systemctl daemon-reload", "systemctl enable"])
        self.assertIn(
            "systemctl --user enable --now livesync-mirror@noxys.service", lines
        )
        self.assertTrue((b.vault / "noxys/Note.md").exists())
        self.assertEqual(stat.S_IMODE((b.vault / "noxys").stat().st_mode), 0o700)

    def test_fetch_runs_under_the_instance_lock_which_is_released_after(self):
        self.box.write_settings("noxys")
        probe = self.box.root / "lockprobe"
        rc, _, err = self.box.dsetup(FAKE_FETCH_FILES="a.md", FAKE_FETCH_CHECK_LOCK=str(probe))
        self.assertEqual(rc, 0, err)
        self.assertIn("noxys.lock/pid", probe.read_text())
        self.assertFalse((self.box.state / "noxys.lock").exists())

    def test_busy_instance_lock_is_code_3_without_fetch(self):
        self.box.make_instance("noxys", mode="cli", vault_files=(), db=False)
        shutil_rm = self.box.share / "noxys/db"
        for f in shutil_rm.iterdir():
            f.unlink()
        holder = subprocess.Popen(["sleep", "60"], stdout=subprocess.DEVNULL)
        self.addCleanup(holder.kill)
        lock = self.box.state / "noxys.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text("%d\n" % holder.pid)
        rc, _, err = self.box.dsetup(LIVESYNC_LOCK_WAIT="1")
        self.assertEqual(rc, 3, err)
        self.assertNotIn("fetch", self.box.calls_text())
        self.assertNotIn("enable", self.box.calls_text())

    def test_failed_fetch_is_code_1_without_activation(self):
        self.box.write_settings("noxys")
        rc, _, err = self.box.dsetup(FAKE_FETCH_FAIL="1")
        self.assertEqual(rc, 1, err)
        self.assertNotIn("enable", self.box.calls_text())
        self.assertFalse((self.box.state / "noxys.lock").exists())

    def test_missing_settings_means_no_fetch_no_activation_code_0(self):
        rc, out, err = self.box.dsetup()
        self.assertEqual(rc, 0, err)
        self.assertNotIn("fetch", self.box.calls_text())
        self.assertNotIn("enable", self.box.calls_text())
        self.assertIn("livesync-settings render --instance noxys", out)
        rc, out, _ = self.box.setup("--check", "--instance", "noxys")
        self.assertEqual(rc, 0)
        self.assertIn("settings=missing", out)

    def test_existing_database_and_non_empty_vault_never_fetch(self):
        self.box.make_instance("noxys", mode="cli")
        rc, _, err = self.box.dsetup()
        self.assertEqual(rc, 0, err)
        self.assertNotIn("fetch", self.box.calls_text())
        self.assertIn("systemctl --user enable --now livesync-mirror@noxys.service", self.box.lines())

    def test_settings_stay_0600_and_never_appear_in_the_vault(self):
        self.box.write_settings("noxys")
        rc, _, err = self.box.dsetup(FAKE_FETCH_FILES="Note.md", FAKE_FETCH_REWRITE="1")
        self.assertEqual(rc, 0, err)
        settings = self.box.cfg / "noxys/settings.json"
        self.assertIn("TEST-rewritten", settings.read_text())
        self.assertEqual(stat.S_IMODE(settings.stat().st_mode), 0o600)
        for p in (self.box.vault / "noxys").rglob("*"):
            self.assertNotEqual(p.name, "settings.json")
            if p.is_file():
                self.assertNotIn("TEST-", p.read_text())

    def test_no_secret_in_any_argv_or_log(self):
        self.box.write_settings("noxys")
        self.box.dsetup(FAKE_FETCH_FILES="Note.md", FAKE_FETCH_DB="1")
        text = self.box.calls_text() + self.box.nodecalls.read_text()
        for log in self.box.state.glob("*.log"):
            text += log.read_text()
        for s in C.SECRETS:
            self.assertNotIn(s, text)

    def test_dry_run_writes_nothing_under_home(self):
        before = self.box.tree()
        rc, out, err = self.box.dsetup("noxys", "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.box.tree(), before)
        self.assertNotIn("fetch", self.box.calls_text())
        self.assertNotIn("enable", self.box.calls_text())

    def test_default_vault_is_private_home_vaults_instance(self):
        self.box.write_settings("noxys")
        rc, _, err = self.box.dsetup(novault=True, FAKE_FETCH_FILES="n.md")
        self.assertEqual(rc, 0, err)
        v = self.box.home / "vaults/noxys"
        self.assertTrue((v / "n.md").exists())
        self.assertEqual(stat.S_IMODE(v.stat().st_mode), 0o700)
        self.assertEqual(self.box.env_file("noxys")["LIVESYNC_VAULT"], str(v))


# ================================================================ activation
class ActivationTest(DBase):
    def test_existing_daemon_migrates_only_two_flags_and_reloads_once(self):
        b = self.box
        vault, db = b.make_instance()
        b.set_active()
        f = b.cfg / "noxys/settings.json"
        previous = json.loads(f.read_text())
        previous.update(liveSync=False, syncOnStart=False, usePathObfuscation=True)
        f.write_text(json.dumps(previous))
        f.chmod(0o600)
        rc, out, err = b.dsetup(FAKE_LINGER="yes")
        self.assertEqual(rc, 0, (out, err))
        previous.update(liveSync=True, syncOnStart=True)
        self.assertEqual(json.loads(f.read_text()), previous)
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertEqual((vault / "Note.md").read_text(), "x")
        self.assertEqual((db / "000001.ldb").read_text(), "ldb")
        self.assertFalse(b.calls_with(" fetch "))
        reload = "systemctl --user try-restart livesync-mirror@noxys.service"
        self.assertEqual(b.calls_with(reload), [reload])
        inode = f.stat().st_ino
        rc, out, err = b.dsetup(FAKE_LINGER="yes")
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(b.calls_with(reload), [reload])
        self.assertEqual(f.stat().st_ino, inode)

    def test_failed_reload_is_retried_on_the_next_setup(self):
        b = self.box
        b.make_instance()
        b.set_active()
        marker = b.state / "noxys.daemon-settings-pending"
        rc, out, err = b.dsetup(FAKE_RESTART_FAIL="1", FAKE_LINGER="yes")
        self.assertEqual(rc, 1, (out, err))
        self.assertTrue(marker.exists())
        self.assertFalse(b.calls_with("enable --now"))
        rc, out, err = b.dsetup(FAKE_LINGER="yes")
        self.assertEqual(rc, 0, (out, err))
        self.assertFalse(marker.exists())
        self.assertEqual(len(b.calls_with("try-restart")), 2)

    def test_invalid_or_symlinked_settings_are_not_rewritten_or_activated(self):
        for kind in ("invalid", "symlink"):
            with self.subTest(kind=kind):
                b = self.box
                b.make_instance(name=kind)
                f = b.cfg / kind / "settings.json"
                payload = b'{"passphrase":"TEST-private-value"'
                if kind == "symlink":
                    target = b.root / "other-settings.json"
                    target.write_bytes(payload)
                    f.unlink()
                    f.symlink_to(target)
                else:
                    f.write_bytes(payload)
                rc, out, err = b.dsetup(kind, FAKE_LINGER="yes")
                self.assertEqual(rc, 1, (out, err))
                self.assertNotIn("TEST-private-value", out + err)
                self.assertEqual(f.read_bytes(), payload)
                self.assertEqual(f.is_symlink(), kind == "symlink")
                self.assertFalse(b.calls_with("try-restart"))
                self.assertFalse(b.calls_with("enable --now"))

    def test_cli_setup_does_not_migrate_daemon_flags(self):
        b = self.box
        b.make_instance(mode="cli")
        f = b.cfg / "noxys/settings.json"
        before = f.read_bytes()
        rc, out, err = b.setup("--instance", "noxys", "--mode", "cli")
        self.assertEqual(rc, 0, (out, err))
        self.assertEqual(f.read_bytes(), before)
        self.assertFalse(b.calls_with("try-restart"))

    def setUp(self):
        super().setUp()
        self.box.make_instance("noxys", mode="cli")  # populated vault + database

    def test_unit_is_copied_not_linked_reloaded_enabled_and_checked(self):
        rc, out, err = self.box.dsetup()
        self.assertEqual(rc, 0, err)
        unit = self.box.units / "livesync-mirror@.service"
        self.assertTrue(unit.is_file() and not unit.is_symlink())
        self.assertEqual(unit.read_text(), UNIT_SRC.read_text())
        lines = self.box.lines()
        self.assertLess(
            lines.index("systemctl --user daemon-reload"),
            lines.index("systemctl --user enable --now livesync-mirror@noxys.service"),
        )
        self.assertIn("systemctl --user is-active --quiet livesync-mirror@noxys.service", lines)
        self.assertEqual(self.box.env_file("noxys")["LIVESYNC_MODE"], "daemon")

    def test_no_update_timer_is_installed(self):
        self.box.dsetup()
        names = [p.name for p in self.box.units.rglob("*")]
        self.assertFalse([n for n in names if "update" in n], names)
        self.assertFalse([n for n in names if n.endswith(".timer")], names)

    def test_linger_without_sudo(self):
        rc, _, err = self.box.dsetup()
        self.assertEqual(rc, 0, err)
        self.assertIn("loginctl enable-linger tester", self.box.lines())
        self.assertEqual(self.box.calls_with("sudo"), [])

    def test_linger_already_enabled_is_left_alone(self):
        rc, _, err = self.box.dsetup(FAKE_LINGER="yes")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.box.calls_with("enable-linger"), [])

    def test_linger_with_sudo_when_the_plain_call_fails(self):
        rc, _, err = self.box.dsetup(FAKE_LOGINCTL_RC="1")
        self.assertEqual(rc, 0, err)
        self.assertIn("sudo -n loginctl enable-linger tester", self.box.lines())

    def test_linger_refused_twice_activates_the_unit_but_is_code_1(self):
        rc, out, err = self.box.dsetup(FAKE_LOGINCTL_RC="1", FAKE_SUDO_RC="1")
        self.assertEqual(rc, 1, err)
        self.assertIn("\nsudo loginctl enable-linger tester\n", "\n" + out + "\n")
        self.assertIn("systemctl --user enable --now livesync-mirror@noxys.service", self.box.lines())
        alerts = self.box.calls_with("agent-alert")
        self.assertEqual(len(alerts), 1, alerts)
        self.assertIn("--priority high", alerts[0])
        self.assertIn("--category livesync", alerts[0])
        for s in C.SECRETS:
            self.assertNotIn(s, alerts[0])

    def test_root_uses_the_user_manager_never_system(self):
        rc, _, err = self.box.dsetup(USER="root")
        self.assertEqual(rc, 0, err)
        sysd = [ln for ln in self.box.lines() if ln.startswith("systemctl")]
        self.assertTrue(sysd)
        for ln in sysd:
            self.assertIn("--user", ln)
            self.assertNotIn("--system", ln)
        self.assertIn("loginctl enable-linger root", self.box.lines())

    def test_unit_not_active_after_enable_is_code_1_with_journal_hint(self):
        rc, out, err = self.box.dsetup(FAKE_STAY_INACTIVE="1")
        self.assertEqual(rc, 1)
        self.assertIn("journalctl --user -u livesync-mirror@noxys.service -n 20", out + err)
        # only the one-line readability probe, never the 20-line read
        self.assertEqual(
            self.box.calls_with("journalctl"),
            ["journalctl --user -u livesync-mirror@noxys.service -n 1 --no-pager -q"],
        )

    def test_failed_enable_is_code_1(self):
        rc, _, _ = self.box.dsetup(FAKE_ENABLE_FAIL="1")
        self.assertEqual(rc, 1)

    def test_two_instances_get_two_enablements_and_one_template(self):
        self.box.make_instance("jsoyer", mode="cli")
        self.assertEqual(self.box.dsetup("noxys")[0], 0)
        self.assertEqual(self.box.dsetup("jsoyer")[0], 0)
        lines = self.box.lines()
        self.assertIn("systemctl --user enable --now livesync-mirror@noxys.service", lines)
        self.assertIn("systemctl --user enable --now livesync-mirror@jsoyer.service", lines)
        self.assertEqual(
            [p.name for p in self.box.units.iterdir()], ["livesync-mirror@.service"]
        )

    def test_check_reports_unit_linger_and_update_hook(self):
        self.box.dsetup()
        hook = self.box.root / "agents-update.service"
        hook.write_text("[Service]\nExecStopPost=-/usr/local/bin/livesync-update\n")
        rc, out, _ = self.box.setup(
            "--check", "--instance", "noxys", FAKE_LINGER="yes", LIVESYNC_AGENTS_UPDATE_UNIT=str(hook)
        )
        self.assertEqual(rc, 0)
        self.assertIn("unit=active\n", out)
        self.assertIn("linger=yes\n", out)
        self.assertIn("update_hook=yes\n", out)
        self.box.set_active(False)
        rc, out, _ = self.box.setup(
            "--check", "--instance", "noxys", LIVESYNC_AGENTS_UPDATE_UNIT=str(self.box.root / "none")
        )
        self.assertIn("unit=inactive\n", out)
        self.assertIn("linger=no\n", out)
        self.assertIn("update_hook=no\n", out)

    def test_check_unit_is_absent_for_a_cli_instance(self):
        self.assertEqual(self.box.setup("--instance", "noxys")[0], 0)
        rc, out, _ = self.box.setup("--check", "--instance", "noxys")
        self.assertIn("unit=absent\n", out)


# ================================================================ daemon-exec
class DaemonExecTest(DBase):
    def test_reserved_to_the_unit(self):
        self.box.make_instance("noxys")
        rc, _, err = self.exec_daemon()
        self.assertEqual(rc, 2, err)
        self.assertEqual(self.box.nodecalls.read_text(), "")
        rc, _, _ = self.exec_daemon(INVOCATION_ID="")
        self.assertEqual(rc, 2)

    def test_syncthing_folder_is_code_4(self):
        vault, _ = self.box.make_instance("noxys")
        (self.box.home / ".stfolder").mkdir()
        rc, _, err = self.exec_daemon(INVOCATION_ID="i")
        self.assertEqual(rc, 4, err)
        self.assertEqual(self.box.nodecalls.read_text(), "")

    def test_existing_database_with_an_empty_vault_is_code_4(self):
        self.box.make_instance("noxys", vault_files=())
        rc, _, err = self.exec_daemon(INVOCATION_ID="i")
        self.assertEqual(rc, 4, err)
        self.assertEqual(self.box.nodecalls.read_text(), "")

    def test_cli_instance_is_refused(self):
        self.box.make_instance("noxys", mode="cli")
        rc, _, _ = self.exec_daemon(INVOCATION_ID="i")
        self.assertEqual(rc, 4)
        self.assertEqual(self.box.nodecalls.read_text(), "")

    def test_launches_the_absolute_node_with_the_exact_arguments(self):
        vault, db = self.box.make_instance("noxys")
        self.box.start_daemon("noxys", FAKE_NODE_PIDFILE=str(self.box.root / "npid"))
        args = self.box.node_calls()[0]
        self.assertEqual(
            args,
            [
                str(self.box.lib / "current/dist/index.cjs"),
                str(db),
                "--settings",
                str(self.box.cfg / "noxys/settings.json"),
                "--vault",
                str(vault),
                "daemon",
            ],
        )
        self.assertIn("node %s " % (self.box.tools / "node"), self.box.calls_text())

    def test_interval_is_forwarded_before_the_command(self):
        self.box.make_instance("noxys", interval="30")
        self.box.start_daemon("noxys")
        args = self.box.node_calls()[0]
        self.assertEqual(args[-3:], ["--interval", "30", "daemon"])

    def test_the_lock_carries_the_daemon_pid_which_survives_exec(self):
        self.box.make_instance("noxys")
        p = self.box.start_daemon("noxys")
        self.assertEqual((self.box.state / "noxys.lock/pid").read_text().strip(), str(p.pid))
        self.assertIsNone(p.poll())

    def test_a_base_command_waits_then_is_code_3_while_the_daemon_runs(self):
        self.box.make_instance("noxys")
        self.box.start_daemon("noxys")
        before = len(self.box.node_calls())
        t0 = time.time()
        rc, _, err = self.box.wrap("--instance", "noxys", "cat", "Note.md", LIVESYNC_LOCK_WAIT="1")
        self.assertEqual(rc, 3, err)
        self.assertGreaterEqual(time.time() - t0, 1)
        self.assertEqual(len(self.box.node_calls()), before)  # never a second Node

    def test_a_second_daemon_never_runs_beside_the_first(self):
        self.box.make_instance("noxys")
        self.box.start_daemon("noxys")
        rc, _, err = self.exec_daemon(INVOCATION_ID="i", LIVESYNC_LOCK_WAIT="1")
        self.assertEqual(rc, 3, err)
        self.assertEqual(len(self.box.node_calls()), 1)

    def test_the_lock_of_a_dead_daemon_is_taken_over(self):
        self.box.make_instance("noxys")
        p = self.box.start_daemon("noxys")
        os.killpg(p.pid, signal.SIGKILL)
        p.wait(timeout=5)
        rc, _, err = self.box.wrap("--instance", "noxys", "ls", LIVESYNC_LOCK_WAIT="5")
        self.assertEqual(rc, 0, err)
        self.assertFalse((self.box.state / "noxys.lock").exists())

    def test_two_instances_have_two_independent_daemons_and_locks(self):
        self.box.make_instance("noxys")
        self.box.make_instance("jsoyer")
        a = self.box.start_daemon("noxys")
        b = self.box.start_daemon("jsoyer")
        self.assertNotEqual(
            (self.box.state / "noxys.lock/pid").read_text(), (self.box.state / "jsoyer.lock/pid").read_text()
        )
        os.killpg(a.pid, signal.SIGKILL)
        a.wait(timeout=5)
        self.assertIsNone(b.poll())
        rc, _, err = self.box.wrap("--instance", "jsoyer", "cat", "Note.md", LIVESYNC_LOCK_WAIT="1")
        self.assertEqual(rc, 3, err)
        self.assertEqual(self.box.wrap("--instance", "noxys", "ls")[0], 0)


# =============================================================== daemon guard
class DaemonGuardTest(DBase):
    def test_active_daemon_makes_base_commands_code_3(self):
        self.box.make_instance("noxys")
        self.box.set_active(True)
        for cmd in (["sync"], ["ls"], ["cat", "Note.md"], ["info", "Note.md"], ["cat-rev", "Note.md", "1-ab"]):
            rc, _, err = self.box.wrap("--instance", "noxys", *cmd)
            self.assertEqual(rc, 3, (cmd, err))
            self.assertIn("--pause-daemon", err)
            self.assertIn(str(self.box.vault / "noxys"), err)
        for cmd in (["put", "Robot Workspace/a.md"], ["rm", "Robot Workspace/a.md"], ["pull", "Note.md", "out.md"]):
            self.assertEqual(self.box.wrap("--instance", "noxys", *cmd)[0], 3, cmd)
        self.assertEqual(self.box.nodecalls.read_text(), "")

    def test_inactive_daemon_lets_the_command_through(self):
        self.box.make_instance("noxys")
        rc, out, err = self.box.wrap("--instance", "noxys", "ls")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.box.node_calls()), 1)
        self.assertNotIn("--pause-daemon", self.box.node_calls()[0])

    def test_mirror_is_still_code_4(self):
        self.box.make_instance("noxys")
        self.box.set_active(True)
        self.assertEqual(self.box.wrap("--instance", "noxys", "mirror")[0], 4)

    def test_destructive_commands_stay_code_2_even_with_the_daemon(self):
        self.box.make_instance("noxys")
        for cmd in ("rebuild", "fetch", "init-settings", "setup", "daemon", "p2p-host", "remote-x"):
            self.assertEqual(self.box.wrap("--instance", "noxys", cmd)[0], 2, cmd)
        self.assertEqual(self.box.nodecalls.read_text(), "")

    def test_pause_daemon_is_refused_when_the_unit_does_not_exist(self):
        self.box.make_instance("noxys", mode="cli")
        rc, _, err = self.box.wrap("--instance", "noxys", "--pause-daemon", "ls")
        self.assertEqual(rc, 2, err)
        self.assertEqual(self.box.calls_with("systemctl --user stop"), [])
        self.assertEqual(self.box.nodecalls.read_text(), "")

    def test_pause_daemon_runs_the_command_only_after_the_lock_is_released(self):
        self.box.make_instance("noxys")
        p = self.box.start_daemon("noxys")
        self.box.set_active(True)
        rc, out, err = self.box.wrap(
            "--instance", "noxys", "--pause-daemon", "ls",
            LIVESYNC_LOCK_WAIT="20", FAKE_STOP_PIDFILE=str(self.box.state / "noxys.lock/pid"),
        )
        self.assertEqual(rc, 0, err)
        self.assertIn("node-output", out)
        p.wait(timeout=5)  # the daemon was gone before the command ran
        names = [ln for ln in self.box.lines() if " daemon" not in ln or ln.startswith("systemctl")]
        stop = next(i for i, ln in enumerate(names) if " stop " in ln)
        ran = next(i for i, ln in enumerate(names) if ln.startswith("node ") and " ls" in ln)
        start = next(i for i, ln in enumerate(names) if " start " in ln)
        self.assertTrue(stop < ran < start, names)
        self.assertFalse((self.box.state / "noxys.lock").exists())
        self.assertTrue(self.box.activefile.exists())  # restarted

    def test_pause_daemon_restarts_the_unit_even_when_the_command_fails(self):
        self.box.make_instance("noxys")
        self.box.set_active(True)
        rc, _, err = self.box.wrap("--instance", "noxys", "--pause-daemon", "ls", FAKE_NODE_FAIL="1")
        self.assertEqual(rc, 7, err)  # the command's own code
        self.assertIn("systemctl --user start livesync-mirror@noxys.service", self.box.lines())
        self.assertFalse((self.box.state / "noxys.lock").exists())

    def test_pause_daemon_restarts_the_unit_on_sigterm(self):
        self.box.make_instance("noxys")
        self.box.set_active(True)
        p = self.box.popen(
            C.WRAP, "--instance", "noxys", "--pause-daemon", "ls", FAKE_NODE_SLEEP="30"
        )
        for _ in range(100):
            if self.box.node_calls():
                break
            time.sleep(0.05)
        self.assertTrue(self.box.node_calls())
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=15)
        self.assertEqual(p.returncode, 143)
        self.assertIn("systemctl --user start livesync-mirror@noxys.service", self.box.lines())
        self.assertFalse((self.box.state / "noxys.lock").exists())

    def test_pause_daemon_restarts_the_unit_when_the_lock_stays_busy(self):
        self.box.make_instance("noxys")
        holder = subprocess.Popen(["sleep", "60"], stdout=subprocess.DEVNULL)
        self.addCleanup(holder.kill)
        lock = self.box.state / "noxys.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text("%d\n" % holder.pid)
        self.box.set_active(True)
        rc, _, err = self.box.wrap(
            "--instance", "noxys", "--pause-daemon", "ls", LIVESYNC_LOCK_WAIT="1"
        )
        self.assertEqual(rc, 3, err)
        self.assertIn("systemctl --user start livesync-mirror@noxys.service", self.box.lines())

    def test_pause_daemon_does_not_start_a_unit_that_was_not_running(self):
        self.box.make_instance("noxys")
        rc, _, err = self.box.wrap("--instance", "noxys", "--pause-daemon", "ls")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.box.calls_with(" start "), [])


# ============================================================== alert-on-exit
class AlertOnExitTest(DBase):
    def alert(self, **extra):
        return self.box.run(C.WRAP, "--instance", "noxys", "--alert-on-exit", **extra)

    def setUp(self):
        super().setUp()
        self.box.make_instance("noxys")

    def test_reserved_to_the_unit(self):
        rc, _, _ = self.alert(SERVICE_RESULT="exit-code", EXIT_STATUS="1")
        self.assertEqual(rc, 2)
        self.assertEqual(self.box.calls_with("agent-alert"), [])

    def test_success_does_not_alert(self):
        rc, _, _ = self.alert(INVOCATION_ID="i", SERVICE_RESULT="success", EXIT_STATUS="0")
        self.assertEqual(rc, 0)
        self.assertEqual(self.box.calls_with("agent-alert"), [])
        rc, _, _ = self.alert(INVOCATION_ID="i")
        self.assertEqual(rc, 0)
        self.assertEqual(self.box.calls_with("agent-alert"), [])

    def test_runtime_max_timeout_is_logged_but_does_not_alert(self):
        rc, _, err = self.alert(INVOCATION_ID="i", SERVICE_RESULT="timeout", EXIT_STATUS="TERM")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.box.calls_with("agent-alert"), [])
        log = (self.box.state / "noxys.log").read_text()
        self.assertIn("exit", log)
        self.assertIn("result=timeout", log)

    def test_timeout_ended_by_sigkill_still_alerts(self):
        rc, _, err = self.alert(INVOCATION_ID="i", SERVICE_RESULT="timeout", EXIT_STATUS="KILL")
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(self.box.calls_with("agent-alert")), 1)

    def test_failure_sends_one_alert_with_only_instance_and_result(self):
        rc, _, err = self.alert(INVOCATION_ID="i", SERVICE_RESULT="exit-code", EXIT_STATUS="4")
        self.assertEqual(rc, 0, err)
        alerts = self.box.calls_with("agent-alert")
        self.assertEqual(len(alerts), 1)
        a = alerts[0]
        self.assertTrue(a.startswith("agent-alert --category livesync --title livesync-cli testhost --priority high "), a)
        self.assertIn("noxys", a)
        self.assertIn("exit-code", a)
        self.assertIn("4", a)
        self.assertTrue((self.box.state / "noxys.alerted").exists())

    def test_two_close_failures_alert_once_then_again_after_six_hours(self):
        env = dict(INVOCATION_ID="i", SERVICE_RESULT="exit-code", EXIT_STATUS="1")
        self.assertEqual(self.alert(**env)[0], 0)
        self.assertEqual(self.alert(**env)[0], 0)
        self.assertEqual(len(self.box.calls_with("agent-alert")), 1)
        (self.box.state / "noxys.alerted").write_text("%d\n" % (int(time.time()) - 7 * 3600))
        self.assertEqual(self.alert(**env)[0], 0)
        self.assertEqual(len(self.box.calls_with("agent-alert")), 2)

    def test_instances_are_rate_limited_independently(self):
        self.box.make_instance("jsoyer")
        env = dict(INVOCATION_ID="i", SERVICE_RESULT="exit-code", EXIT_STATUS="1")
        self.alert(**env)
        self.box.run(C.WRAP, "--instance", "jsoyer", "--alert-on-exit", **env)
        self.assertEqual(len(self.box.calls_with("agent-alert")), 2)

    def test_hostile_values_never_reach_the_message(self):
        rc, _, _ = self.alert(INVOCATION_ID="i", SERVICE_RESULT="x; touch /tmp/pwned $(id)", EXIT_STATUS="1")
        self.assertEqual(rc, 0)
        a = self.box.calls_with("agent-alert")[0]
        self.assertNotIn("$", a)
        self.assertNotIn(";", a)


class AlertWithoutAgentAlertTest(DBase):
    alert = False

    def test_falls_back_to_a_log_line_without_secret(self):
        self.box.make_instance("noxys")
        rc, _, err = self.box.run(
            C.WRAP, "--instance", "noxys", "--alert-on-exit",
            INVOCATION_ID="i", SERVICE_RESULT="exit-code", EXIT_STATUS="1",
        )
        self.assertEqual(rc, 0, err)
        log = (self.box.state / "noxys.log").read_text()
        self.assertIn("noxys", log)
        self.assertIn("exit-code", log)
        for s in C.SECRETS:
            self.assertNotIn(s, log)
        self.assertEqual(stat.S_IMODE((self.box.state / "noxys.log").stat().st_mode), 0o600)


# ================================================================== uninstall
class UninstallDaemonTest(DBase):
    def install_two(self):
        for n in ("noxys", "jsoyer"):
            self.box.make_instance(n, mode="cli")
            self.assertEqual(self.box.dsetup(n)[0], 0)
        self.box.calls.write_text("")

    def test_one_instance_disables_its_unit_and_leaves_the_other_and_the_template(self):
        self.install_two()
        rc, _, err = self.box.uninstall("--instance", "noxys")
        self.assertEqual(rc, 0, err)
        lines = self.box.lines()
        self.assertIn("systemctl --user disable --now livesync-mirror@noxys.service", lines)
        self.assertEqual(self.box.calls_with("jsoyer"), [])
        self.assertTrue((self.box.units / "livesync-mirror@.service").exists())
        self.assertTrue((self.box.state / "opt-out.d/noxys").exists())

    def test_last_instance_removes_the_template_and_reloads(self):
        self.install_two()
        self.assertEqual(self.box.uninstall("--instance", "noxys", "--purge", "--yes")[0], 0)
        self.assertEqual(self.box.uninstall("--instance", "jsoyer")[0], 0)
        self.assertFalse((self.box.units / "livesync-mirror@.service").exists())
        self.assertIn("systemctl --user daemon-reload", self.box.lines())

    def test_all_removes_units_template_and_the_receiver(self):
        self.install_two()
        for name in ("livesync-incoming.path", "livesync-incoming.service"):
            (self.box.units / name).write_text("[Unit]\n")
        incoming = self.box.share / "incoming"
        incoming.mkdir()
        (incoming / "x.ready").write_text("")
        (self.box.units / "vault-git-backup@.timer").write_text("[Timer]\n")
        rc, out, err = self.box.uninstall("--all")
        self.assertEqual(rc, 0, err)
        lines = self.box.lines()
        self.assertIn("systemctl --user disable --now livesync-mirror@noxys.service", lines)
        self.assertIn("systemctl --user disable --now livesync-mirror@jsoyer.service", lines)
        self.assertIn("systemctl --user disable --now livesync-incoming.path", lines)
        for name in ("livesync-mirror@.service", "livesync-incoming.path", "livesync-incoming.service"):
            self.assertFalse((self.box.units / name).exists(), name)
        self.assertFalse(incoming.exists())
        self.assertIn("systemctl --user daemon-reload", lines)
        # the git backup timer is not ours to remove: kept and mentioned
        self.assertTrue((self.box.units / "vault-git-backup@.timer").exists())
        self.assertIn("vault-git-backup", out)
        self.assertEqual(self.box.calls_with("vault-git-backup"), [])

    def test_a_single_instance_never_touches_the_receiver(self):
        self.install_two()
        (self.box.units / "livesync-incoming.path").write_text("[Unit]\n")
        incoming = self.box.share / "incoming"
        incoming.mkdir()
        self.assertEqual(self.box.uninstall("--instance", "noxys")[0], 0)
        self.assertTrue((self.box.units / "livesync-incoming.path").exists())
        self.assertTrue(incoming.exists())
        self.assertEqual(self.box.calls_with("livesync-incoming"), [])


class DaemonToCliTest(DBase):
    """D26: switching an instance to --mode cli disables its daemon unit, never its data."""

    UNIT = "systemctl --user disable --now livesync-mirror@noxys.service"

    def switch(self, **extra):
        self.box.make_instance("noxys", mode="daemon")
        vault = self.box.vault / "noxys"
        db = self.box.share / "noxys/db"
        before = (sorted(p.name for p in vault.iterdir()), sorted(p.name for p in db.iterdir()))
        self.box.calls.write_text("")
        rc, out, err = self.box.setup("--instance", "noxys", "--mode", "cli", **extra)
        after = (sorted(p.name for p in vault.iterdir()), sorted(p.name for p in db.iterdir()))
        self.assertEqual(before, after, "vault and DB must be untouched")
        return rc, out, err

    def test_active_unit_is_disabled_with_a_message_and_instance_becomes_cli(self):
        self.box.set_active(True)
        rc, out, err = self.switch()
        self.assertEqual(rc, 0, err)
        self.assertIn(self.UNIT, self.box.lines())
        self.assertIn("livesync-mirror@noxys.service", out)
        self.assertIn("disabled", out)
        self.assertIn('LIVESYNC_MODE="cli"', (self.box.cfg / "noxys/instance.env").read_text())

    def test_enabled_but_inactive_unit_is_disabled(self):
        rc, out, err = self.switch(FAKE_ENABLED="1")
        self.assertEqual(rc, 0, err)
        self.assertIn(self.UNIT, self.box.lines())

    def test_unit_neither_enabled_nor_active_is_left_alone(self):
        rc, out, err = self.switch()
        self.assertEqual(rc, 0, err)
        self.assertNotIn("disable", self.box.calls_text())

    def test_other_instances_units_are_not_touched(self):
        self.box.make_instance("jsoyer", mode="daemon")
        self.box.set_active(True)
        rc, _, err = self.switch()
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.box.calls_with("jsoyer"), [])

    def test_staying_in_daemon_mode_does_not_disable(self):
        self.box.make_instance("noxys", mode="daemon")
        self.box.set_active(True)
        self.box.calls.write_text("")
        self.box.setup("--instance", "noxys")  # mode inherited from instance.env
        self.assertNotIn("disable", self.box.calls_text())

    def test_without_systemctl_the_switch_still_succeeds(self):
        os.unlink(self.box.tools / "systemctl")
        rc, out, err = self.switch()
        self.assertEqual(rc, 0, err)

    def test_dry_run_never_disables(self):
        self.box.make_instance("jsoyer", mode="daemon")
        self.box.set_active(True)
        self.box.calls.write_text("")
        rc, out, err = self.box.setup("--instance", "jsoyer", "--mode", "cli", "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertNotIn("disable", self.box.calls_text())


# =================================================================== agentsvc
class AgentsvcTest(DBase):
    def agentsvc(self, *args, **extra):
        return self.box.run(AGENTSVC, *args, **extra)

    def setUp(self):
        super().setUp()

    def test_status_lists_the_units_found_and_absent_otherwise(self):
        rc, out, err = self.agentsvc("status", "livesync")
        self.assertEqual(rc, 0, err)
        self.assertIn("livesync", out)
        self.assertIn("absent", out)
        units = "livesync-mirror@noxys.service loaded active running x\\nvault-git-backup@noxys.timer loaded active waiting y\\n"
        rc, out, err = self.agentsvc("status", "livesync", FAKE_UNITS=units)
        self.assertEqual(rc, 0, err)
        self.assertIn("livesync-mirror@noxys.service", out)
        self.assertIn("vault-git-backup@noxys.timer", out)
        self.assertIn("--user", self.box.calls_text())
        self.assertNotIn("systemctl is-active", self.box.calls_text())  # user scope only

    def test_status_finds_enabled_units_that_are_not_loaded(self):
        wants = self.box.units / "default.target.wants"
        wants.mkdir(parents=True)
        (wants / "livesync-mirror@jsoyer.service").write_text("")
        rc, out, _ = self.agentsvc("status", "livesync")
        self.assertIn("livesync-mirror@jsoyer.service", out)

    def test_update_runs_livesync_update(self):
        rc, _, err = self.agentsvc("update", "livesync")
        self.assertEqual(rc, 0, err)
        self.assertIn("livesync-update", self.box.calls_text())

    def test_restart_restarts_every_mirror_unit(self):
        rc, _, err = self.agentsvc("restart", "livesync")
        self.assertEqual(rc, 0, err)
        self.assertIn("systemctl --user restart livesync-mirror@*.service", self.box.lines())

    def test_logs_follow_the_mirror_units(self):
        self.agentsvc("logs", "livesync")
        self.assertIn("journalctl --user -u livesync-mirror@* -f", self.box.lines())

    def test_unknown_target_lists_livesync(self):
        rc, _, err = self.agentsvc("status", "bogus")
        self.assertEqual(rc, 1)
        self.assertIn("livesync", err)

    def test_header_and_help_document_the_target(self):
        text = AGENTSVC.read_text()
        self.assertIn("livesync", text.split("set -uo pipefail")[0])
        self.assertIn("moshi|herdr|t3|paseo|livesync|all", text)


# ==================================================== livesync-update bumping
class UpdateIntegrationTest(unittest.TestCase):
    UNITS = (
        "livesync-mirror@noxys.service loaded active running x\\n"
        "livesync-mirror@jsoyer.service loaded active running y\\n"
    )

    def box(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        b = U.Box(tmp.name, fakes=("systemctl", "agent-alert"))
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        return b

    def test_a_pin_bump_builds_once_and_restarts_both_units(self):
        b = self.box()
        r = b.run("--install", FAKE_UNITS=self.UNITS)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = b.log()
        self.assertEqual(log.count("npm run build"), 1)
        self.assertEqual(log.count("restart livesync-mirror@noxys.service"), 1)
        self.assertEqual(log.count("restart livesync-mirror@jsoyer.service"), 1)
        self.assertEqual(b.current(), U.REL)

    def test_an_opted_out_instance_is_not_restarted(self):
        b = self.box()
        (b.state / "opt-out.d").mkdir(parents=True)
        (b.state / "opt-out.d/jsoyer").write_text("")
        r = b.run("--install", FAKE_UNITS=self.UNITS)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("restart livesync-mirror@noxys.service", b.log())
        self.assertNotIn("restart livesync-mirror@jsoyer.service", b.log())

    def test_a_unit_that_does_not_stay_active_rolls_back_and_alerts(self):
        b = self.box()
        r = b.run("--install", FAKE_UNITS=self.UNITS, FAKE_INACTIVE="jsoyer")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(b.current(), "1.0.52-cli-aaaaaaaaaaaa")
        self.assertEqual(b.log().count("agent-alert"), 1)
        self.assertEqual(b.log().count("npm run build"), 1)


# ====================================================================== static
class StaticTest(unittest.TestCase):
    SETUP = C.SETUP.read_text()
    WRAP = C.WRAP.read_text()

    def test_the_daemon_never_execs_a_bare_node(self):
        self.assertIsNone(re.search(r"exec node ", self.WRAP))
        self.assertIsNone(re.search(r"exec node ", self.SETUP))
        self.assertIn('exec "$NODE"', self.WRAP)

    def test_no_rebuild_call_anywhere(self):
        for f in (C.SETUP, C.WRAP, C.UNINSTALL, AGENTSVC, BIN / "executable_livesync-update"):
            for ln in f.read_text().splitlines():
                if "rebuild" not in ln:
                    continue
                stripped = ln.strip()
                refusal = stripped.startswith("#") or "refused" in stripped or re.match(
                    r"^(daemon \| )?rebuild \|", stripped
                )
                self.assertTrue(refusal, "%s: %s" % (f.name, ln))

    def test_fetch_force_is_only_called_from_livesync_setup(self):
        hits = []
        for f in sorted(BIN.glob("executable_*")) + sorted((ROOT / "dot_local/share/livesync-cli").glob("*.service")):
            if re.search(r"fetch --force", f.read_text()):
                hits.append(f.name)
        self.assertEqual(hits, ["executable_livesync-setup"])

    def test_no_update_timer_script_exists(self):
        self.assertFalse((BIN / "executable_update-livesync-cli").exists())
        shared = ROOT / "dot_local/share/livesync-cli"
        self.assertFalse([p.name for p in shared.glob("*update*.timer")])

    def test_bash_3_2_portability_and_syntax(self):
        bad = (
            r"declare -A|mapfile|readarray|[$][{][A-Za-z_]+(,,|\^\^)[}]|&>>|[|]&|\[\[ -v|mv -T|sort -V|"
            r"readlink -f"
        )
        for f in (C.SETUP, C.WRAP, C.UNINSTALL, AGENTSVC):
            subprocess.check_call(["bash", "-n", str(f)])
        for f in (C.SETUP, C.WRAP, C.UNINSTALL):
            self.assertIsNone(re.search(bad, f.read_text()), f.name)

    def test_no_fleet_hostnames(self):
        for f in (C.SETUP, C.WRAP, C.UNINSTALL, UNIT_SRC):
            self.assertIsNone(re.search(C.FLEET_HOSTS, f.read_text()), f.name)

    def test_validate_yml_is_left_to_sprint_5(self):
        self.assertTrue(C.VALIDATE)


# ======================================================= review fix round 1
class ReviewFix1Test(DBase):
    def test_bootstrap_on_a_fresh_host_without_the_state_directory(self):
        self.box.write_settings("noxys")
        self.assertFalse(self.box.state.exists())
        rc, _, err = self.box.dsetup(FAKE_FETCH_FILES="Note.md", FAKE_FETCH_DB="1", LIVESYNC_LOCK_WAIT="3")
        self.assertEqual(rc, 0, err)
        self.assertEqual(stat.S_IMODE(self.box.state.stat().st_mode), 0o700)
        self.assertEqual(len([ln for ln in self.box.lines() if " fetch " in ln]), 1)

    def test_vault_filled_while_waiting_for_the_lock_is_code_4_without_fetch(self):
        b = self.box
        b.write_settings("noxys")
        vault = b.vault / "noxys"
        lock = b.state / "noxys.lock"
        lock.mkdir(parents=True)
        holder = subprocess.Popen(
            ["bash", "-c", 'sleep 2; mkdir -p "$1"; echo x > "$1/Note.md"; rm -rf "$2"', "h", str(vault), str(lock)],
            stdout=subprocess.DEVNULL,
        )
        self.addCleanup(holder.kill)
        (lock / "pid").write_text("%d\n" % holder.pid)
        rc, _, err = b.dsetup(LIVESYNC_LOCK_WAIT="20", FAKE_FETCH_FILES="Other.md")
        self.assertEqual(rc, 4, err)
        self.assertEqual([ln for ln in b.lines() if " fetch " in ln], [])
        self.assertNotIn("enable", b.calls_text())
        self.assertFalse((vault / "Other.md").exists())

    def test_failed_fetch_removes_the_database_setup_created(self):
        b = self.box
        b.write_settings("noxys")
        rc, _, err = b.dsetup(FAKE_FETCH_FAIL="1", FAKE_FETCH_DB="1")
        self.assertNotEqual(rc, 0, err)
        self.assertFalse((b.share / "noxys/db").exists(), "partial database must not survive")
        self.assertFalse((b.state / "noxys.lock").exists())
        # the next run is refused until the partial state is reset, then it works
        rc, _, err = b.dsetup(FAKE_FETCH_FILES="Note.md", FAKE_FETCH_DB="1")
        self.assertEqual(rc, 4, err)
        self.assertEqual(b.setup("--reset-partial", "noxys")[0], 0)
        rc, _, err = b.dsetup(FAKE_FETCH_FILES="Note.md", FAKE_FETCH_DB="1")
        self.assertEqual(rc, 0, err)

    def test_failed_fetch_keeps_a_preexisting_database_directory_and_says_how_to_reset(self):
        b = self.box
        b.write_settings("noxys")
        db = b.share / "noxys/db"
        db.mkdir(parents=True)
        rc, _, err = b.dsetup(FAKE_FETCH_FAIL="1", FAKE_FETCH_DB="1")
        self.assertNotEqual(rc, 0, err)
        self.assertTrue((db / "000001.ldb").exists())
        self.assertIn("livesync-setup --reset-partial noxys", err)
        self.assertNotIn("rm -" + "rf", err)

    def test_daemon_in_auto_restart_still_owns_the_database(self):
        b = self.box
        b.make_instance("noxys")
        rc, _, err = b.wrap("--instance", "noxys", "ls", FAKE_ACTIVE_STATE="activating")
        self.assertEqual(rc, 3, err)
        self.assertEqual(b.nodecalls.read_text(), "")

    def test_pause_daemon_stops_and_restarts_an_activating_unit(self):
        b = self.box
        b.make_instance("noxys")
        rc, out, err = b.wrap("--instance", "noxys", "--pause-daemon", "ls", FAKE_ACTIVE_STATE="activating")
        self.assertEqual(rc, 0, err)
        stops = b.calls_with("systemctl --user stop livesync-mirror@noxys.service")
        starts = b.calls_with("systemctl --user start livesync-mirror@noxys.service")
        self.assertEqual((len(stops), len(starts)), (1, 1), b.calls_text())
        self.assertEqual(len(b.node_calls()), 1)

    def test_inactive_state_text_does_not_refuse(self):
        self.box.make_instance("noxys")
        rc, _, err = self.box.wrap("--instance", "noxys", "ls", FAKE_ACTIVE_STATE="inactive")
        self.assertEqual(rc, 0, err)

    def test_alert_on_exit_exits_0_when_instance_env_is_gone(self):
        b = self.box
        b.make_instance("noxys")
        (b.cfg / "noxys/instance.env").unlink()
        rc, _, err = b.run(
            C.WRAP, "--instance", "noxys", "--alert-on-exit",
            INVOCATION_ID="i", SERVICE_RESULT="exit-code", EXIT_STATUS="1",
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(len(b.calls_with("agent-alert")), 1)

    def test_alert_on_exit_exits_0_without_any_instance(self):
        rc, _, err = self.box.run(C.WRAP, "--alert-on-exit", INVOCATION_ID="i", SERVICE_RESULT="exit-code")
        self.assertEqual(rc, 0, err)

    def test_uninstall_sets_xdg_runtime_dir_before_disable(self):
        b = self.box
        b.make_instance("noxys", mode="cli")
        self.assertEqual(b.dsetup("noxys")[0], 0)
        rc, _, err = b.uninstall("--instance", "noxys")
        self.assertEqual(rc, 0, err)
        text = open(str(b.calls) + ".xdg").read()
        self.assertNotIn("xdg=unset", text)
        self.assertIn("/run/user/", text)

    def test_uninstall_warns_when_disable_fails(self):
        b = self.box
        b.make_instance("noxys", mode="cli")
        self.assertEqual(b.dsetup("noxys")[0], 0)
        rc, _, err = b.uninstall("--instance", "noxys", FAKE_DISABLE_FAIL="1")
        self.assertIn("livesync-mirror@noxys.service", err)
        self.assertIn("disable", err)


# ================================================ visible failures: state log, status
TOKEN_URL = "https://api.telegram.org/botTEST-123456:ABCDEF/sendMessage"
ISO = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z"


def alert_fake(stderr_text="", rc=0):
    body = '#!/bin/sh\necho "agent-alert $*" >> "$CALLS"\n'
    if stderr_text:
        body += "printf '%s\\n' '" + stderr_text + "' >&2\n"
    return body + "exit %d\n" % rc


class AlertLogTest(DBase):
    MATRIX = [
        ("", 0, "result=ok backend=telegram reason=-"),
        (TOKEN_URL, 1, "result=fail backend=unknown reason=unknown"),
        ("[agent-alert] failed to send via telegram", 1, "result=fail backend=telegram reason=unknown"),
        ("[agent-alert] curl not found", 1, "result=fail backend=telegram reason=unknown"),
        (
            "[agent-alert] ERROR: /etc/agent-alert.conf not readable by tester, alert NOT delivered",
            1,
            "result=fail backend=none reason=config-unreadable",
        ),
        (
            "[agent-alert] ERROR: no usable alert backend (config=x), alert NOT delivered",
            1,
            "result=fail backend=none reason=no-backend",
        ),
        (
            "[agent-alert] livesync-cli testhost: instance noxys stopped: result=exit-code status=1",
            0,
            "result=fail backend=none reason=no-backend",
        ),
        (
            "[agent-alert] failed to send via telegram reason=http-401 " + TOKEN_URL,
            1,
            "result=fail backend=telegram reason=http-401",
        ),
        ("reason=evil;touch-x " + TOKEN_URL, 1, "result=fail backend=unknown reason=unknown"),
    ]

    def setUp(self):
        super().setUp()
        self.box.make_instance("noxys")

    def stop(self, **extra):
        env = dict(INVOCATION_ID="i", SERVICE_RESULT="exit-code", EXIT_STATUS="1")
        env.update(extra)
        return self.box.run(C.WRAP, "--instance", "noxys", "--alert-on-exit", **env)

    def log(self):
        return (self.box.state / "noxys.log").read_text()

    def test_every_stop_is_logged_and_a_success_does_not_alert(self):
        rc, _, err = self.stop(SERVICE_RESULT="success", EXIT_STATUS="0")
        self.assertEqual(rc, 0, err)
        self.assertRegex(
            self.log().strip(), r"^%s exit code=0 result=success unit=livesync-mirror@noxys\.service$" % ISO
        )
        self.assertEqual(self.box.calls_with("agent-alert"), [])

    def test_a_failed_stop_logs_the_exit_then_the_alert_result(self):
        rc, _, err = self.stop()
        self.assertEqual(rc, 0, err)
        lines = self.log().splitlines()
        self.assertRegex(lines[0], r"^%s exit code=1 result=exit-code unit=livesync-mirror@noxys\.service$" % ISO)
        self.assertRegex(lines[1], r"^%s alert result=ok backend=telegram reason=-$" % ISO)
        self.assertEqual(stat.S_IMODE((self.box.state / "noxys.log").stat().st_mode), 0o600)

    def test_agent_alert_output_is_classified_and_never_written(self):
        for text, code, expected in self.MATRIX:
            with self.subTest(text=text):
                (self.box.state / "noxys.log").unlink(missing_ok=True)
                (self.box.state / "noxys.alerted").unlink(missing_ok=True)
                C.exe(self.box.tools / "agent-alert", alert_fake(text, code))
                rc, out, err = self.stop()
                self.assertEqual(rc, 0, err)  # the caller's exit status is unaffected
                alert_line = self.log().splitlines()[-1]
                self.assertRegex(alert_line, r"^%s alert %s$" % (ISO, re.escape(expected)))
                for blob in (self.log(), out, err):
                    self.assertNotIn("TEST-123456", blob)
                    self.assertNotIn("telegram.org", blob)
                    self.assertNotIn("evil", blob)
                self.assertIn(alert_line, err)  # the same classified line reaches the journal

    def test_token_never_lands_in_any_file_under_home(self):
        C.exe(self.box.tools / "agent-alert", alert_fake(TOKEN_URL, 1))
        self.stop()
        for path in self.box.home.rglob("*"):
            if path.is_file():
                self.assertNotIn("TEST-123456", path.read_text(errors="replace"), str(path))

    def test_the_log_is_bounded(self):
        self.box.state.mkdir(parents=True, exist_ok=True)
        (self.box.state / "noxys.log").write_text("".join("2026-01-01T00:00:00Z exit code=1 result=x unit=u\n" for _ in range(600)))
        rc, _, err = self.stop(SERVICE_RESULT="success", EXIT_STATUS="0")
        self.assertEqual(rc, 0, err)
        lines = self.log().splitlines()
        self.assertEqual(len(lines), 200)
        self.assertIn("result=success", lines[-1])


class AlertMissingTest(DBase):
    alert = False

    def test_missing_agent_alert_is_a_visible_failure(self):
        self.box.make_instance("noxys")
        rc, _, err = self.box.run(
            C.WRAP, "--instance", "noxys", "--alert-on-exit",
            INVOCATION_ID="i", SERVICE_RESULT="exit-code", EXIT_STATUS="1",
        )
        self.assertEqual(rc, 0, err)
        self.assertRegex(
            (self.box.state / "noxys.log").read_text().splitlines()[-1],
            r"^%s alert result=fail backend=none reason=no-backend$" % ISO,
        )
        self.assertNotIn("instance noxys stopped", (self.box.state / "noxys.log").read_text())


class StatusTest(DBase):
    def status(self, *args, **extra):
        return self.box.run(C.WRAP, "--instance", "noxys", "status", *args, **extra)

    def test_status_without_any_log_says_none(self):
        self.box.make_instance("noxys")
        rc, out, err = self.status()
        self.assertEqual(rc, 0, err)
        self.assertIn("instance=noxys\n", out)
        self.assertIn("mode=daemon\n", out)
        self.assertIn("unit=inactive\n", out)
        self.assertIn("last_exit=none\n", out)
        self.assertIn("last_alert=none\n", out)
        self.assertIn("state_log=%s\n" % (self.box.state / "noxys.log"), out)

    def test_status_reports_the_unit_and_the_cli_mode(self):
        self.box.make_instance("noxys")
        self.box.set_active()
        self.assertIn("unit=active\n", self.status()[1])
        self.box.make_instance("jsoyer", mode="cli")
        rc, out, _ = self.box.run(C.WRAP, "--instance", "jsoyer", "status")
        self.assertEqual(rc, 0)
        self.assertIn("mode=cli\n", out)
        self.assertIn("unit=absent\n", out)

    def test_status_prints_the_last_exit_and_the_last_alert(self):
        self.box.make_instance("noxys")
        C.exe(self.box.tools / "agent-alert", alert_fake(TOKEN_URL, 1))
        env = dict(INVOCATION_ID="i", SERVICE_RESULT="exit-code", EXIT_STATUS="4")
        self.box.run(C.WRAP, "--instance", "noxys", "--alert-on-exit", **env)
        rc, out, err = self.status()
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"(?m)^last_exit=%s code=4 result=exit-code$" % ISO)
        self.assertRegex(out, r"(?m)^last_alert=%s result=fail backend=unknown reason=unknown$" % ISO)
        self.assertNotIn("TEST-123456", out + err)

    def test_status_takes_no_argument_and_never_touches_the_database(self):
        self.box.make_instance("noxys")
        self.assertEqual(self.status("extra")[0], 2)
        self.status()
        self.assertEqual(self.box.nodecalls.read_text(), "")
        self.assertFalse((self.box.state / "noxys.lock").exists())

    def test_status_works_without_payload_and_settings(self):
        self.box.make_instance("noxys")
        (self.box.cfg / "noxys/settings.json").unlink()
        self.assertEqual(self.status()[0], 0)

    def test_empty_journal_on_a_volatile_journal_without_linger(self):
        self.box.make_instance("noxys")
        rc, out, _ = self.status(LIVESYNC_JOURNAL_DIR=str(self.box.root / "no-journal"), FAKE_LINGER="no")
        self.assertEqual(rc, 0)
        self.assertIn("journal=empty\n", out)
        self.assertIn("volatile journal (no %s): logs are lost at reboot" % (self.box.root / "no-journal"), out)
        self.assertIn("linger off: the user journal and unit stop at logout", out)
        self.assertIn("see the state log: %s" % (self.box.state / "noxys.log"), out)

    def test_empty_journal_with_persistent_storage_and_linger_only_points_to_the_log(self):
        self.box.make_instance("noxys")
        jd = self.box.root / "journal"
        jd.mkdir()
        rc, out, _ = self.status(LIVESYNC_JOURNAL_DIR=str(jd), FAKE_LINGER="yes")
        self.assertIn("journal=empty\n", out)
        self.assertNotIn("volatile", out)
        self.assertNotIn("linger off", out)
        self.assertIn("see the state log", out)

    def test_a_readable_journal_is_ok(self):
        self.box.make_instance("noxys")
        C.exe(self.box.tools / "journalctl", "#!/bin/sh\necho 'Dec 07 unit started'\n")
        rc, out, _ = self.status()
        self.assertIn("journal=ok\n", out)
        self.assertNotIn("journal=empty", out)

    def test_status_is_documented_in_the_header(self):
        head = C.WRAP.read_text().split("\nset -u", 1)[0]
        self.assertIn("livesync status", head)
        self.assertIn("status | sync", head)
        self.assertIn("LIVESYNC_JOURNAL_DIR", head)


if __name__ == "__main__":
    unittest.main()
