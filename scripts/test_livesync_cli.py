#!/usr/bin/env python3
"""livesync-setup / livesync / livesync-uninstall (cli mode, per-vault instances).

Every external command is a fake in a sandbox PATH (symlinked system tools plus
fakes) and HOME is a temporary directory: no network, no real LiveSync build, no
real 1Password, no systemd, nothing outside the temporary tree is touched.
Every fake secret value starts with `TEST-`. Python 3.9 compatible.
"""

import json
import os
import re
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / "dot_local/bin"
SETUP = BIN / "executable_livesync-setup"
WRAP = BIN / "executable_livesync"
UNINSTALL = BIN / "executable_livesync-uninstall"
SETTINGS = BIN / "executable_livesync-settings"
SHARE_SRC = ROOT / "dot_local/share/livesync-cli"
VALIDATE = (ROOT / ".github/workflows/validate.yml").read_text()

SYSTEM_TOOLS = (
    "bash sh env cat grep sed awk date mkdir rm cp mv ln ls touch tr sort head tail cut wc "
    "sleep dirname basename mktemp python3 kill chmod cmp readlink find rmdir tee uniq "
    "expr true false test id stat sync ps"
).split()

PIN = (
    "LIVESYNC_REPO=https://example.invalid/livesync\nLIVESYNC_TAG=1.0.53-cli\n"
    "LIVESYNC_COMMIT=43cc575f90106cc301e2a3264356bef7b531311c\nNODE_MIN=22.22.0\n"
    "LIVESYNC_RUNTIME_PKG_SHA256=" + "0" * 64 + "\n"
)
REL = "1.0.53-cli-43cc575f9010"

SECRETS = ("TEST-couch-password", "TEST-e2ee-passphrase", "TEST-user")

FAKES = {
    "livesync-update": r"""#!/bin/bash
echo "livesync-update $*" >> "$CALLS"
if [ -n "${FAKE_UPDATE_FAIL:-}" ]; then echo "update failed" >&2; exit "$FAKE_UPDATE_FAIL"; fi
case "$*" in *--dry-run*) echo "dry-run: nothing written"; exit 0 ;; esac
LIB="$HOME/.local/lib/livesync-cli"
if [ -f "$LIB/current/COMMIT" ]; then echo "up to date: REL"; exit 0; fi
mkdir -p "$LIB/releases/REL/dist"
echo js > "$LIB/releases/REL/dist/index.cjs"
echo 43cc575f90106cc301e2a3264356bef7b531311c > "$LIB/releases/REL/COMMIT"
echo "$FAKE_NODE_PATH" > "$LIB/releases/REL/node-path"
ln -s releases/REL "$LIB/current"
echo "installed REL"
""".replace("REL", REL),
    "node": r"""#!/bin/bash
[ "$1" = "--version" ] && { echo "v22.22.1"; exit 0; }
if [ -n "${FAKE_NODE_OVERLAP:-}" ]; then
  mkdir "$FAKE_NODE_OVERLAP" 2>/dev/null || exit 99
  trap 'rmdir "$FAKE_NODE_OVERLAP"' EXIT
fi
printf 'NODE\n' >> "$NODECALLS"
for a in "$@"; do printf 'ARG:%s\n' "$a" >> "$NODECALLS"; done
[ -n "${FAKE_NODE_STDIN:-}" ] && cat > "$FAKE_NODE_STDIN"
[ -n "${FAKE_NODE_SLEEP:-}" ] && sleep "$FAKE_NODE_SLEEP"
[ -n "${FAKE_NODE_FAIL:-}" ] && exit 7
echo "node-output"
exit 0
""",
    "uname": '#!/bin/sh\ncase "$1" in -s) echo "${FAKE_OS:-Linux}" ;; -m) echo x86_64 ;; *) echo "${FAKE_OS:-Linux}" ;; esac\n',
    "hostname": "#!/bin/sh\necho testhost\n",
    "git": '#!/bin/sh\necho "git $*" >> "$CALLS"\n',
    "npm": '#!/bin/sh\necho "npm $*" >> "$CALLS"\n',
}
CHEZMOI = '#!/bin/sh\necho "chezmoi $*" >> "$CALLS"\nprintf \'{\\n  "machine_profile": "%s"\\n}\\n\' "$FAKE_PROFILE"\n'
SYSTEMCTL = (
    '#!/bin/sh\necho "systemctl $*" >> "$CALLS"\nexit "${FAKE_SYSTEMCTL_RC:-0}"\n'
)


def exe(path, body):
    path.write_text(body)
    path.chmod(0o755)


class Box:
    def __init__(self, tmp, chezmoi=False, systemctl=False):
        self.root = Path(tmp)
        self.home = self.root / "home"
        self.tools = self.root / "tools"
        self.calls = self.root / "calls"
        self.nodecalls = self.root / "nodecalls"
        for d in (self.home, self.tools):
            d.mkdir()
        self.calls.write_text("")
        self.nodecalls.write_text("")
        for name in SYSTEM_TOOLS:
            found = shutil.which(name)
            if found:
                os.symlink(found, self.tools / name)
        for name, body in FAKES.items():
            exe(self.tools / name, body)
        shutil.copy(SETTINGS, self.tools / "livesync-settings")
        (self.tools / "livesync-settings").chmod(0o755)
        if chezmoi:
            exe(self.tools / "chezmoi", CHEZMOI)
        if systemctl:
            exe(self.tools / "systemctl", SYSTEMCTL)
        self.share = self.home / ".local/share/livesync-cli"
        self.share.mkdir(parents=True)
        (self.share / "pin.env").write_text(PIN)
        shutil.copy(SHARE_SRC / "settings.base.json", self.share / "settings.base.json")
        self.lib = self.home / ".local/lib/livesync-cli"
        self.state = self.home / ".local/state/livesync-cli"
        self.cfg = self.home / ".config/livesync-cli"
        self.vault = self.home / "vaults"

    def env(self, **extra):
        env = {
            "HOME": str(self.home),
            "PATH": str(self.tools),
            "CALLS": str(self.calls),
            "NODECALLS": str(self.nodecalls),
            "FAKE_NODE_PATH": str(self.tools / "node"),
            "TMPDIR": str(self.root),
            "LIVESYNC_SYSTEM_UPDATER": str(self.root / "no-system-updater"),
        }
        env.update(extra)
        return env

    def popen(self, script, *args, **extra):
        stdin = extra.pop("stdin", None)
        cwd = extra.pop("cwd", None)
        return subprocess.Popen(
            ["bash", str(script)] + list(args),
            env=self.env(**extra),
            cwd=cwd,
            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
        )

    def run(self, script, *args, **extra):
        stdin = extra.get("stdin")
        p = self.popen(script, *args, **extra)
        out, err = p.communicate(stdin)
        return p.returncode, out, err

    def setup(self, *args, **extra):
        return self.run(SETUP, *args, **extra)

    def wrap(self, *args, **extra):
        return self.run(WRAP, *args, **extra)

    def uninstall(self, *args, **extra):
        return self.run(UNINSTALL, *args, **extra)

    def install(self, name, *more, **extra):
        rc, out, err = self.setup(
            "--instance", name, "--vault", str(self.vault / name), *more, **extra
        )
        assert rc == 0, (rc, out, err)

    def write_settings(self, name):
        d = self.cfg / name
        d.mkdir(parents=True, exist_ok=True)
        p = d / "settings.json"
        p.write_text(
            json.dumps(
                {
                    "couchDB_PASSWORD": SECRETS[0],
                    "passphrase": SECRETS[1],
                    "couchDB_USER": SECRETS[2],
                    "couchDB_URI": "https://h.example.invalid",
                }
            )
        )
        p.chmod(0o600)

    def ready(self, *names):
        for n in names:
            self.install(n)
            self.write_settings(n)

    def calls_text(self):
        return self.calls.read_text()

    def node_calls(self):
        out, cur = [], None
        for line in self.nodecalls.read_text().splitlines():
            if line == "NODE":
                cur = []
                out.append(cur)
            elif line.startswith("ARG:"):
                cur.append(line[4:])
        return out

    def tree(self):
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*"))

    def env_file(self, name):
        data = {}
        for line in (self.cfg / name / "instance.env").read_text().splitlines():
            k, _, v = line.partition("=")
            data[k] = v.strip('"')
        return data


class Base(unittest.TestCase):
    chezmoi = False
    systemctl = False

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = Box(self._tmp.name, self.chezmoi, self.systemctl)

    def assert_no_secret(self, *texts):
        for t in texts:
            for s in SECRETS:
                self.assertNotIn(s, t)


# ============================================================ livesync-setup
class SetupTest(Base):
    def test_creates_instance_layout_with_private_modes(self):
        rc, out, err = self.box.setup(
            "--instance", "noxys", "--vault", str(self.box.vault / "noxys")
        )
        self.assertEqual(rc, 0, err)
        inst = self.box.cfg / "noxys"
        self.assertEqual(stat.S_IMODE(inst.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((inst / "instance.env").stat().st_mode), 0o600)
        db = self.box.share / "noxys/db"
        self.assertEqual(stat.S_IMODE(db.stat().st_mode), 0o700)
        env = self.box.env_file("noxys")
        self.assertEqual(env["LIVESYNC_MODE"], "cli")
        self.assertEqual(env["LIVESYNC_VAULT"], str(self.box.vault / "noxys"))
        self.assertEqual(env["LIVESYNC_DB"], str(db))
        self.assertEqual(env["LIVESYNC_INTERVAL"], "")
        self.assertEqual(env["LIVESYNC_WRITE_PREFIXES"], "")
        for v in env.values():
            self.assertNotIn("$", v)
            self.assertNotIn("~", v)
        self.assertIn("livesync-settings render --instance noxys", out)

    def test_delegates_payload_and_never_builds(self):
        self.box.install("noxys", "--no-node-install")
        calls = self.box.calls_text().splitlines()
        self.assertEqual(calls, ["livesync-update --install --no-node-install"])
        self.assertFalse(any(c.startswith(("git", "npm")) for c in calls))
        self.assertEqual(
            (self.box.lib / "current/COMMIT").read_text().strip(),
            "43cc575f90106cc301e2a3264356bef7b531311c",
        )

    def test_two_successive_instances_second_sees_up_to_date_without_build(self):
        rc1, out1, _ = self.box.setup("--instance", "noxys")
        rc2, out2, _ = self.box.setup("--instance", "jsoyer")
        self.assertEqual((rc1, rc2), (0, 0))
        self.assertIn("installed", out1)
        self.assertIn("up to date", out2)
        calls = self.box.calls_text()
        self.assertEqual(calls.count("livesync-update --install"), 2)
        self.assertNotIn("git ", calls)
        self.assertNotIn("npm ", calls)

    def test_update_failure_is_code_1_and_writes_no_instance(self):
        rc, out, err = self.box.setup("--instance", "noxys", FAKE_UPDATE_FAIL="3")
        self.assertEqual(rc, 1)
        self.assertIn("3", err + out)
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertFalse((self.box.share / "noxys").exists())

    def test_dry_run_writes_nothing_and_passes_dry_run_to_update(self):
        before = self.box.tree()
        rc, out, err = self.box.setup("--instance", "noxys", "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.box.tree(), before)
        self.assertEqual(
            self.box.calls_text().strip(), "livesync-update --install --dry-run"
        )

    def test_usage_errors_are_code_2(self):
        for args in (
            ["--mode", "off"],
            ["--mode", "weird"],
            ["--instance", "Bad_Name"],
            ["--bogus"],
            ["--vault", "relative/path"],
            ["--vault", "/a/$HOME"],
            ["--vault", "/a/`id`"],
            ["--vault", '/a/"q'],
            ["--vault", "/a\\b"],
            ["--interval", "abc"],
            [],
        ):
            full = (
                args
                if ("--instance" in args or not args)
                else ["--instance", "noxys"] + args
            )
            rc, _, _ = self.box.setup(*full)
            self.assertEqual(rc, 2, args)
        self.assertFalse((self.box.cfg / "noxys").exists())

    def test_vault_with_newline_is_refused(self):
        rc, _, _ = self.box.setup(
            "--instance", "noxys", "--vault", "/a\nLIVESYNC_MODE=daemon"
        )
        self.assertEqual(rc, 2)

    # ------------------------------------------- review fix round 1 (setup)
    def test_vault_with_a_control_character_is_refused(self):
        for bad in ("/a\tb", "/a\x01b", "/a\x7fb"):
            rc, _, _ = self.box.setup("--instance", "noxys", "--vault", bad)
            self.assertEqual(rc, 2, repr(bad))
        self.assertFalse((self.box.cfg / "noxys").exists())

    def test_vault_inside_the_livesync_directories_is_refused(self):
        link = self.box.root / "alias"
        (self.box.share / "real").mkdir()
        link.symlink_to(self.box.share / "real")
        h = self.box.home
        for bad in (
            h / ".config/livesync-cli",
            str(h / ".config/livesync-cli") + "/",
            h / ".config/livesync-cli/noxys/v",
            h / ".local/share/livesync-cli",
            h / ".local/share/livesync-cli/noxys/db",
            h / ".local/lib/livesync-cli/current",
            link,
        ):
            rc, _, err = self.box.setup("--instance", "noxys", "--vault", str(bad))
            self.assertEqual(rc, 2, (bad, err))
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertNotIn("livesync-update", self.box.calls_text())
        # a sibling sharing the textual prefix is fine
        rc, _, err = self.box.setup(
            "--instance", "noxys", "--vault", str(h / ".config/livesync-cli-vault")
        )
        self.assertEqual(rc, 0, err)

    # ------------------------------------------- review fix round 2 (vault guard)
    def test_vault_guard_is_fail_closed_on_dot_components_and_symlinks(self):
        h = str(self.box.home)
        alias2 = self.box.root / "alias2"
        alias2.symlink_to(self.box.share)
        for bad in (
            h + "/x/../.config/livesync-cli/v",
            h + "/.local/share/livesync-cli/./v",
            h + "//.config/livesync-cli/v",
            str(alias2) + "/new/vault",
            "./v",
        ):
            rc, _, err = self.box.setup("--instance", "noxys", "--vault", bad)
            self.assertEqual(rc, 2, (bad, err))
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertNotIn("livesync-update", self.box.calls_text())

    def test_protected_vault_from_an_existing_instance_env_is_refused(self):
        self.box.install("noxys")
        envf = self.box.cfg / "noxys/instance.env"
        bad = str(self.box.cfg / "noxys/vault")
        envf.write_text(
            re.sub(
                r'LIVESYNC_VAULT="[^"]*"',
                'LIVESYNC_VAULT="%s"' % bad,
                envf.read_text(),
            )
        )
        before = envf.read_text()
        n = self.box.calls_text().count("livesync-update")
        rc, _, err = self.box.setup("--instance", "noxys")
        self.assertEqual(rc, 2, err)
        self.assertEqual(envf.read_text(), before)
        self.assertEqual(self.box.calls_text().count("livesync-update"), n)

    def test_instance_env_db_is_absolute_and_a_relative_one_is_refused(self):
        self.box.install("noxys")
        self.assertTrue(os.path.isabs(self.box.env_file("noxys")["LIVESYNC_DB"]))
        envf = self.box.cfg / "noxys/instance.env"
        envf.write_text(
            re.sub(r'LIVESYNC_DB="[^"]*"', 'LIVESYNC_DB="rel/db"', envf.read_text())
        )
        rc, _, err = self.box.setup("--instance", "noxys")
        self.assertEqual(rc, 2, err)
        self.assertIn("rel/db", envf.read_text())

    @unittest.skipIf(os.geteuid() == 0, "root ignores directory permissions")
    def test_vault_opt_out_marker_survives_a_failed_install(self):
        self.box.install("noxys")
        self.assertEqual(self.box.uninstall("--instance", "noxys")[0], 0)
        shutil.rmtree(str(self.box.cfg / "noxys"))
        marker = self.box.state / "opt-out.d/noxys"
        self.assertTrue(marker.exists())
        self.box.cfg.chmod(0o500)
        self.addCleanup(self.box.cfg.chmod, 0o700)
        rc, _, _ = self.box.setup("--instance", "noxys", "--force")
        self.assertEqual(rc, 1)
        self.assertTrue(marker.exists(), "marker lifted before instance.env existed")
        self.box.cfg.chmod(0o700)
        self.assertEqual(self.box.setup("--instance", "noxys", "--force")[0], 0)
        self.assertFalse(marker.exists())

    def test_rerun_is_idempotent_and_keeps_user_edits(self):
        self.box.install("noxys")
        envf = self.box.cfg / "noxys/instance.env"
        text = envf.read_text().replace(
            'LIVESYNC_WRITE_PREFIXES=""', 'LIVESYNC_WRITE_PREFIXES="Notes/"'
        )
        envf.write_text(text)
        self.box.install("noxys")
        self.assertEqual(
            self.box.env_file("noxys")["LIVESYNC_WRITE_PREFIXES"], "Notes/"
        )
        self.assertEqual(stat.S_IMODE(envf.stat().st_mode), 0o600)

    def test_instance_env_is_never_sourced(self):
        self.box.install("noxys")
        marker = self.box.root / "pwned"
        envf = self.box.cfg / "noxys/instance.env"
        envf.write_text(envf.read_text() + "touch %s\n" % marker)
        self.box.install("noxys")
        rc, _, _ = self.box.setup("--check", "--instance", "noxys")
        self.assertEqual(rc, 0)
        self.assertFalse(marker.exists())

    # --------------------------------------------------------------- guards
    def test_daemon_outside_a_workstation_needs_systemd_and_writes_nothing(self):
        # definitive behaviour (Sprint 3): no more "sprint 3" refusal. This box has no
        # systemctl, so the daemon mode is refused before any write; the workstation
        # guard still comes first (code 4).
        rc, _, err = self.box.setup("--instance", "noxys", "--mode", "daemon")
        self.assertEqual(rc, 2)
        self.assertNotIn("sprint 3", err)
        self.assertIn("systemd", err)
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertEqual(self.box.calls_text(), "")
        rc, _, _ = self.box.setup("--instance", "noxys", "--mode", "daemon", DISPLAY=":0")
        self.assertEqual(rc, 4)

    def test_daemon_is_code_4_on_workstation_signals(self):
        cases = [
            dict(FAKE_OS="Darwin"),
            dict(DISPLAY=":0"),
            dict(WAYLAND_DISPLAY="wayland-0"),
            dict(XDG_CURRENT_DESKTOP="GNOME"),
        ]
        for extra in cases:
            rc, _, _ = self.box.setup(
                "--instance", "noxys", "--mode", "daemon", **extra
            )
            self.assertEqual(rc, 4, extra)
        for rel in (
            ".config/obsidian",
            "Library/Application Support/obsidian",
            ".var/app/md.obsidian.Obsidian",
        ):
            d = self.box.home / rel
            d.mkdir(parents=True)
            rc, _, _ = self.box.setup("--instance", "noxys", "--mode", "daemon")
            self.assertEqual(rc, 4, rel)
            shutil.rmtree(str(d))

    def test_daemon_is_code_4_for_every_workstation_profile(self):
        self.tearDown_box(chezmoi=True)
        for profile in (
            "mac-personal",
            "mac-pro",
            "fedora-desktop",
            "fedora-atomic",
            "toolbox",
            "ubuntu-desktop",
            "arch-desktop",
            "omarchy",
        ):
            rc, _, _ = self.box.setup(
                "--instance", "noxys", "--mode", "daemon", FAKE_PROFILE=profile
            )
            self.assertEqual(rc, 4, profile)
        rc, _, _ = self.box.setup(
            "--instance", "noxys", "--mode", "daemon", FAKE_PROFILE="debian"
        )
        self.assertEqual(rc, 2)

    def tearDown_box(self, **kw):
        self._tmp.cleanup()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = Box(self._tmp.name, **kw)

    def test_mac_pro_profile_is_refused_even_in_cli_mode(self):
        self.tearDown_box(chezmoi=True)
        rc, _, err = self.box.setup("--instance", "noxys", FAKE_PROFILE="mac-pro")
        self.assertEqual(rc, 4)
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertNotIn("livesync-update", self.box.calls_text())
        rc, _, _ = self.box.setup(
            "--instance", "noxys", "--force", FAKE_PROFILE="mac-pro"
        )
        self.assertEqual(rc, 4)

    def test_varonis_is_workstation_only(self):
        rc, _, _ = self.box.setup("--instance", "varonis")  # cli on a headless host
        self.assertEqual(rc, 4)
        rc, _, _ = self.box.setup(
            "--instance", "varonis", "--mode", "daemon", DISPLAY=":0"
        )
        self.assertEqual(rc, 4)
        self.assertFalse((self.box.cfg / "varonis").exists())
        rc, _, err = self.box.setup("--instance", "varonis", DISPLAY=":0")
        self.assertEqual(rc, 0, err)
        self.assertTrue((self.box.cfg / "varonis/instance.env").exists())

    def test_deny_marker_wins_even_with_force(self):
        self.box.cfg.mkdir(parents=True)
        (self.box.cfg / "deny").write_text("")
        for extra in ([], ["--force"]):
            rc, _, _ = self.box.setup("--instance", "noxys", *extra)
            self.assertEqual(rc, 4)
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertNotIn("livesync-update", self.box.calls_text())

    def test_vault_opt_out_blocks_only_that_vault_until_forced(self):
        self.box.install("noxys")
        self.box.install("jsoyer")
        rc, _, _ = self.box.uninstall("--instance", "noxys")
        self.assertEqual(rc, 0)
        rc, _, _ = self.box.setup("--instance", "noxys")
        self.assertEqual(rc, 4)
        self.assertEqual(self.box.setup("--instance", "jsoyer")[0], 0)
        self.assertTrue((self.box.state / "opt-out.d/noxys").exists())
        rc, _, err = self.box.setup("--instance", "noxys", "--force")
        self.assertEqual(rc, 0, err)
        self.assertFalse((self.box.state / "opt-out.d/noxys").exists())

    def test_host_opt_out_needs_the_manual_clear_and_keeps_vault_markers(self):
        self.box.install("noxys")
        self.box.install("jsoyer")
        self.assertEqual(self.box.uninstall("--instance", "jsoyer")[0], 0)
        self.assertEqual(self.box.uninstall("--all")[0], 0)
        self.assertTrue((self.box.state / "opt-out").exists())
        for extra in ([], ["--force"]):
            rc, _, err = self.box.setup("--instance", "noxys", *extra)
            self.assertEqual(rc, 4)
            self.assertIn("--clear-host-opt-out", err)
        self.assertTrue(
            (self.box.state / "opt-out").exists(),
            "--force must not lift the host marker",
        )
        rc, _, _ = self.box.setup("--clear-host-opt-out")
        self.assertEqual(rc, 0)
        self.assertFalse((self.box.state / "opt-out").exists())
        self.assertTrue((self.box.state / "opt-out.d/jsoyer").exists())
        self.assertEqual(self.box.setup("--instance", "jsoyer")[0], 4)
        self.assertEqual(self.box.setup("--instance", "noxys")[0], 0)

    # ---------------------------------------------------------------- check
    def test_check_output_contract_and_no_secret(self):
        self.box.ready("noxys")
        rc, out, err = self.box.setup("--check", "--instance", "noxys")
        self.assertEqual(rc, 0, err)
        keys = [line.split("=", 1)[0] for line in out.splitlines()]
        for expected in (
            "version",
            "pinned",
            "node",
            "updater",
            "mode",
            "unit",
            "settings",
            "uri",
            "dbname",
            "encrypt",
            "passphrase",
            "vault",
            "opt_out",
        ):
            self.assertIn(expected, keys)
        lines = dict(line.split("=", 1) for line in out.splitlines())
        self.assertEqual(lines["version"], REL)
        self.assertEqual(lines["pinned"], REL)
        self.assertEqual(lines["unit"], "absent")
        self.assertEqual(lines["mode"], "cli")
        self.assertEqual(lines["opt_out"], "no")
        self.assertTrue(lines["node"].startswith(str(self.box.tools / "node") + " "))
        self.assertEqual(lines["settings"], "0600")
        self.assert_no_secret(out, err)

    def test_check_without_payload_or_settings(self):
        rc, out, _ = self.box.setup("--check")
        self.assertEqual(rc, 0)
        self.assertIn("version=missing", out.splitlines())
        self.box.install("noxys")
        out = self.box.setup("--check", "--instance", "noxys")[1]
        self.assertIn("settings=missing", out.splitlines())

    def test_check_without_instance_covers_every_instance(self):
        self.box.ready("noxys", "jsoyer")
        out = self.box.setup("--check")[1]
        self.assertIn("instance=noxys", out.splitlines())
        self.assertIn("instance=jsoyer", out.splitlines())

    def test_check_updater_stale_when_copies_differ(self):
        local = self.box.home / ".local/bin"
        local.mkdir(parents=True)
        (local / "livesync-update").write_text("#!/bin/sh\necho one\n")
        system = self.box.root / "system-updater"
        system.write_text("#!/bin/sh\necho two\n")
        out = self.box.setup("--check", LIVESYNC_SYSTEM_UPDATER=str(system))[1]
        self.assertIn("updater=stale", out.splitlines())
        system.write_text("#!/bin/sh\necho one\n")
        out = self.box.setup("--check", LIVESYNC_SYSTEM_UPDATER=str(system))[1]
        self.assertIn("updater=current", out.splitlines())
        out = self.box.setup("--check")[1]
        self.assertIn("updater=current", out.splitlines())
        (local / "livesync-update").unlink()
        out = self.box.setup("--check")[1]
        self.assertIn("updater=absent", out.splitlines())


# ================================================================ livesync
class WrapperTest(Base):
    def test_runs_node_from_node_path_with_ordered_argv_and_no_secret(self):
        self.box.ready("noxys")
        rc, out, err = self.box.wrap("ls", "Robot Workspace/")
        self.assertEqual((rc, out.strip()), (0, "node-output"), err)
        (argv,) = self.box.node_calls()
        self.assertEqual(
            argv,
            [
                str(self.box.lib / "current/dist/index.cjs"),
                str(self.box.share / "noxys/db"),
                "--settings",
                str(self.box.cfg / "noxys/settings.json"),
                "ls",
                "Robot Workspace/",
            ],
        )
        self.assert_no_secret("\n".join(argv), out, err)

    def test_node_comes_from_node_path_never_from_path(self):
        self.box.ready("noxys")
        other = self.box.root / "elsewhere-node"
        exe(
            other,
            '#!/bin/sh\n[ "$1" = "--version" ] && { echo v22.22.1; exit 0; }\necho WRONG-NODE >> "$CALLS"\n',
        )
        (self.box.lib / "releases" / REL / "node-path").write_text(
            str(self.box.tools / "node") + "\n"
        )
        rc, out, _ = self.box.wrap("ls", PATH=str(self.box.tools))
        self.assertEqual(rc, 0)
        self.assertNotIn("WRONG-NODE", self.box.calls_text())
        (self.box.lib / "releases" / REL / "node-path").write_text(str(other) + "\n")
        self.box.wrap("ls")
        self.assertIn(
            "WRONG-NODE", self.box.calls_text(), "node-path is what gets executed"
        )

    def test_exit_code_of_node_is_propagated(self):
        self.box.ready("noxys")
        self.assertEqual(self.box.wrap("ls", FAKE_NODE_FAIL="1")[0], 7)

    def test_missing_payload_or_settings_is_code_1(self):
        self.box.install("noxys")
        shutil.rmtree(str(self.box.lib))
        rc, _, err = self.box.wrap("ls")
        self.assertEqual(rc, 1)
        self.assertIn("livesync-setup", err)
        self.assertEqual(self.box.node_calls(), [])

    def test_forbidden_commands_are_code_2_and_never_reach_node(self):
        self.box.ready("noxys")
        forbidden = [
            "daemon",
            "rebuild",
            "fetch",
            "init-settings",
            "setup",
            "remote-add",
            "remote-rm",
            "remote-set",
            "remote-activate",
            "remote-export",
            "remote-zzz",
            "p2p-host",
        ]
        for cmd in forbidden:
            rc, _, _ = self.box.wrap(cmd, "x")
            self.assertEqual(rc, 2, cmd)
        self.assertEqual(self.box.node_calls(), [])

    def test_mirror_is_code_4_in_cli_mode_and_vault_is_never_passed(self):
        self.box.ready("noxys")
        self.assertEqual(self.box.wrap("mirror")[0], 4)
        self.assertEqual(self.box.node_calls(), [])
        self.box.wrap("ls")
        self.assertNotIn("--vault", self.box.node_calls()[0])

    def test_write_commands_are_limited_to_the_prefixes(self):
        self.box.ready("noxys")
        for cmd in ("put", "rm", "resolve"):
            for bad in ("Other/file.md", "Robot Workspace", "21 - AI-Memory-x/a.md"):
                self.assertEqual(self.box.wrap(cmd, bad)[0], 2, (cmd, bad))
            self.assertEqual(self.box.wrap(cmd)[0], 2)
        self.assertEqual(self.box.node_calls(), [])
        for ok in ("Robot Workspace/a.md", "21 - AI-Memory/b.md"):
            self.assertEqual(self.box.wrap("put", ok)[0], 0, ok)
        self.assertEqual(len(self.box.node_calls()), 2)

    def test_write_prefixes_come_from_instance_env_only(self):
        self.box.ready("noxys")
        envf = self.box.cfg / "noxys/instance.env"
        envf.write_text(
            envf.read_text().replace(
                'LIVESYNC_WRITE_PREFIXES=""', 'LIVESYNC_WRITE_PREFIXES="Notes/:Inbox/"'
            )
        )
        self.assertEqual(self.box.wrap("put", "Inbox/a.md")[0], 0)
        self.assertEqual(self.box.wrap("put", "Robot Workspace/a.md")[0], 2)
        self.assertEqual(
            self.box.wrap("rm", "Other/a.md", LIVESYNC_WRITE_PREFIXES="Other/")[0], 2
        )

    def test_dotdot_and_absolute_paths_are_refused(self):
        self.box.ready("noxys")
        for cmd in (
            "cat",
            "cat-rev",
            "put",
            "rm",
            "resolve",
            "info",
            "pull",
            "pull-rev",
            "push",
        ):
            for bad in ("../x", "Robot Workspace/../../x", "/etc/passwd", "a/.."):
                self.assertEqual(self.box.wrap(cmd, bad)[0], 2, (cmd, bad))
        self.assertEqual(self.box.node_calls(), [])
        self.assertEqual(self.box.wrap("cat", "Robot Workspace/ok..md")[0], 0)

    # ------------------------------------------- security fix round (wrapper)
    def exchange(self, name="noxys"):
        d = self.box.share / name / "exchange"
        d.mkdir(parents=True, exist_ok=True)
        return d

    def test_arity_is_exact_per_command(self):
        self.box.ready("noxys")
        P = "Robot Workspace/a.md"
        bad = [
            ("sync", "x"),
            ("ls", "a", "b"),
            ("cat",),
            ("cat", P, P),
            ("info",),
            ("info", P, P),
            ("put", P, P),
            ("rm", P, P),
            ("rm",),
            ("cat-rev", P),
            ("cat-rev", P, "1-abc", "x"),
            ("resolve", P),
            ("resolve", P, "1-abc", "x"),
            ("pull", P),
            ("pull", P, "a", "b"),
            ("pull-rev", P, "a"),
            ("pull-rev", P, "a", "1-ab", "z"),
            ("push", "a"),
            ("push", "a", P, "z"),
        ]
        for argv in bad:
            self.assertEqual(self.box.wrap(*argv)[0], 2, argv)
        self.assertEqual(self.box.node_calls(), [])
        self.assertEqual(self.box.wrap("sync")[0], 0)
        self.assertEqual(self.box.wrap("ls")[0], 0)
        self.assertEqual(self.box.wrap("ls", "Robot Workspace/")[0], 0)
        self.assertEqual(self.box.wrap("cat-rev", P, "1-abc")[0], 0)
        self.assertEqual(self.box.wrap("resolve", P, "2-0f9")[0], 0)

    def test_put_rm_resolve_validate_every_positional(self):
        self.box.ready("noxys")
        # a second, out-of-prefix or non-rev positional must not slip through
        for argv in (
            ("put", "Robot Workspace/a.md", "../../x"),
            ("rm", "Robot Workspace/a.md", "/etc/passwd"),
            ("resolve", "Robot Workspace/a.md", "../x"),
            ("resolve", "Robot Workspace/a.md", "latest"),
            ("cat-rev", "Robot Workspace/a.md", "1-XYZ"),
            ("cat-rev", "Robot Workspace/a.md", "x"),
        ):
            self.assertEqual(self.box.wrap(*argv)[0], 2, argv)
        self.assertEqual(self.box.node_calls(), [])

    def test_only_allowlisted_commands_reach_node(self):
        self.box.ready("noxys")
        for cmd in (
            "p2p-sync",
            "p2p-peers",
            "journal-skip",
            "mark-resolved",
            "unlock-remote",
            "lock-remote",
            "frobnicate",
            "LS",
            "",
        ):
            self.assertEqual(self.box.wrap(cmd)[0], 2, cmd)
            self.assertEqual(self.box.wrap(cmd, "x")[0], 2, cmd)
        self.assertEqual(self.box.node_calls(), [])

    def test_option_after_the_command_is_refused_and_node_never_called(self):
        self.box.ready("noxys")
        opts = (
            ["--settings", "/tmp/evil.json"],
            ["-s", "/tmp/evil.json"],
            ["--settings=/tmp/evil.json"],
            ["--vault", "/x"],
            ["-V", "/x"],
            ["--force"],
            ["-f"],
            ["--write-settings"],
            ["--interval", "1"],
            ["-i", "1"],
            ["--debug"],
            ["-d"],
            ["--verbose"],
            ["-v"],
            ["--include-db-like-dirs"],
            ["--compat-remote-admin-exit-zero"],
            ["-h"],
            ["--help"],
            ["--zzz"],
            ["--"],
        )
        for o in opts:
            self.assertEqual(self.box.wrap("ls", *o)[0], 2, o)
            self.assertEqual(self.box.wrap("sync", *o)[0], 2, o)
            self.assertEqual(self.box.wrap("cat", "Robot Workspace/a.md", *o)[0], 2, o)
            self.assertEqual(self.box.wrap("put", "Robot Workspace/a.md", *o)[0], 2, o)
        self.assertEqual(self.box.wrap("ls", "--", "x")[0], 2)
        self.assertEqual(self.box.node_calls(), [])
        # `--` before the command stays allowed
        self.assertEqual(self.box.wrap("--", "ls")[0], 0)

    def test_vault_paths_reject_dot_control_and_empty(self):
        self.box.ready("noxys")
        for cmd in ("ls", "cat", "info"):
            for bad in ("", "a/./b", "./a", "a/.", "a\nb", "a\tb", "/abs"):
                self.assertEqual(self.box.wrap(cmd, bad)[0], 2, (cmd, repr(bad)))
        for bad in ("Robot Workspace/./a.md", "Robot Workspace/a\nb.md"):
            self.assertEqual(self.box.wrap("put", bad)[0], 2, repr(bad))
        self.assertEqual(self.box.node_calls(), [])

    def test_pull_and_push_local_paths_are_confined_to_the_exchange_dir(self):
        self.box.ready("noxys")
        ex = self.exchange()
        outside = self.box.root / "outside"
        outside.mkdir()
        (outside / "secret").write_text("S")
        (ex / "lnk-file").symlink_to(outside / "secret")
        (ex / "lnk-dir").symlink_to(outside)
        P = "Robot Workspace/a.md"
        for bad in (
            "/etc/passwd",
            str(ex / "out.md"),
            "../x",
            "a/../x",
            ".hidden",
            "sub/.git/config",
            "./x",
            "a\nb",
            "",
            "lnk-file",
            "lnk-dir/out.md",
        ):
            self.assertEqual(self.box.wrap("pull", P, bad)[0], 2, ("pull", repr(bad)))
            self.assertEqual(
                self.box.wrap("pull-rev", P, bad, "1-ab")[0], 2, ("pull-rev", repr(bad))
            )
            self.assertEqual(
                self.box.wrap("push", bad, "Robot Workspace/x.md")[0],
                2,
                ("push", repr(bad)),
            )
        self.assertEqual(self.box.node_calls(), [])
        self.assertEqual((outside / "secret").read_text(), "S")

    def test_pull_gets_the_absolute_exchange_path(self):
        self.box.ready("noxys")
        rc, _, err = self.box.wrap("pull", "Robot Workspace/a.md", "out.md")
        self.assertEqual(rc, 0, err)
        exd = self.box.share / "noxys/exchange"
        self.assertEqual(
            self.box.node_calls()[-1][-3:],
            ["pull", "Robot Workspace/a.md", str(exd / "out.md")],
        )
        self.assertEqual(stat.S_IMODE(exd.stat().st_mode), 0o700)
        rc, _, err = self.box.wrap(
            "pull-rev", "Robot Workspace/a.md", "out.md", "3-ab12"
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(
            self.box.node_calls()[-1][-4:],
            ["pull-rev", "Robot Workspace/a.md", str(exd / "out.md"), "3-ab12"],
        )
        # the parent must already exist: no implicit mkdir of sub-directories
        self.assertEqual(
            self.box.wrap("pull", "Robot Workspace/a.md", "nodir/o.md")[0], 2
        )
        (exd / "sub").mkdir()
        self.assertEqual(
            self.box.wrap("pull", "Robot Workspace/a.md", "sub/o.md")[0], 0
        )

    def test_push_requires_a_regular_file_inside_exchange_and_a_write_prefix(self):
        self.box.ready("noxys")
        ex = self.exchange()
        (ex / "src.md").write_text("x")
        (ex / "dir").mkdir()
        outside = self.box.root / "o.md"
        outside.write_text("x")
        (ex / "lnk.md").symlink_to(outside)
        self.assertEqual(self.box.wrap("push", "lnk.md", "Robot Workspace/x.md")[0], 2)
        self.assertEqual(self.box.wrap("push", "dir", "Robot Workspace/x.md")[0], 2)
        self.assertEqual(
            self.box.wrap("push", "missing.md", "Robot Workspace/x.md")[0], 2
        )
        self.assertEqual(self.box.wrap("push", "src.md", "Other/x.md")[0], 2)
        self.assertEqual(
            self.box.wrap("push", "src.md", "Robot Workspace/../x.md")[0], 2
        )
        self.assertEqual(self.box.node_calls(), [])
        rc, _, err = self.box.wrap("push", "src.md", "Robot Workspace/x.md")
        self.assertEqual(rc, 0, err)
        self.assertEqual(
            self.box.node_calls()[-1][-3:],
            ["push", str(ex / "src.md"), "Robot Workspace/x.md"],
        )

    def test_instance_resolution(self):
        self.box.ready("noxys")
        self.assertEqual(self.box.wrap("ls")[0], 0)
        self.box.ready("jsoyer")
        self.assertEqual(self.box.wrap("ls")[0], 2)
        self.assertEqual(self.box.wrap("ls", LIVESYNC_INSTANCE="jsoyer")[0], 0)
        self.assertIn(str(self.box.share / "jsoyer/db"), self.box.node_calls()[-1])
        self.assertEqual(
            self.box.wrap("--instance", "noxys", "ls", LIVESYNC_INSTANCE="jsoyer")[0], 0
        )
        self.assertIn(str(self.box.share / "noxys/db"), self.box.node_calls()[-1])
        self.assertEqual(self.box.wrap("--instance", "ghost", "ls")[0], 2)
        self.assertEqual(self.box.wrap("--instance", "../noxys", "ls")[0], 2)

    def test_pause_daemon_is_accepted_and_inert(self):
        self.box.ready("noxys")
        self.assertEqual(self.box.wrap("--pause-daemon", "ls")[0], 0)
        self.assertNotIn("--pause-daemon", self.box.node_calls()[0])

    def test_three_instances_do_not_share_settings_db_or_lock(self):
        self.box.ready("noxys", "jsoyer")
        self.box.install("varonis", DISPLAY=":0")
        self.box.write_settings("varonis")
        for name in ("noxys", "jsoyer", "varonis"):
            self.assertEqual(
                self.box.wrap("--instance", name, "ls", DISPLAY=":0")[0], 0
            )
        calls = self.box.node_calls()
        dbs = [c[1] for c in calls]
        settings = [c[3] for c in calls]
        self.assertEqual(len(set(dbs)), 3)
        self.assertEqual(len(set(settings)), 3)
        self.assertEqual(
            len(
                {
                    str(self.box.state / (n + ".lock"))
                    for n in ("noxys", "jsoyer", "varonis")
                }
            ),
            3,
        )

    # ----------------------------------------------------------------- lock
    def hold(self, name):
        p = subprocess.Popen(
            ["bash", str(WRAP), "--instance", name, "ls"],
            env=self.box.env(FAKE_NODE_SLEEP="30"),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        self.addCleanup(self.kill_group, p)
        lock = self.box.state / (name + ".lock")
        for _ in range(100):
            if lock.exists() and self.box.nodecalls.read_text():
                return p, lock
            time.sleep(0.05)
        self.fail("first call never took the lock")

    @staticmethod
    def kill_group(p):
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except OSError:
            pass
        p.wait()

    def test_second_call_waits_then_is_code_3_and_other_instance_is_free(self):
        self.box.ready("noxys", "jsoyer")
        p, lock = self.hold("noxys")
        start = time.time()
        rc, _, err = self.box.wrap("--instance", "noxys", "ls", LIVESYNC_LOCK_WAIT="1")
        self.assertEqual(rc, 3, err)
        self.assertGreaterEqual(time.time() - start, 1.0)
        self.assertEqual(self.box.wrap("--instance", "jsoyer", "ls")[0], 0)
        self.kill_group(p)
        self.assertFalse(lock.exists(), "lock released when the holder is terminated")
        self.assertEqual(self.box.wrap("--instance", "noxys", "ls")[0], 0)

    def test_lock_is_released_after_success_and_after_failure(self):
        self.box.ready("noxys")
        lock = self.box.state / "noxys.lock"
        self.assertEqual(self.box.wrap("ls")[0], 0)
        self.assertFalse(lock.exists())
        self.assertEqual(self.box.wrap("ls", FAKE_NODE_FAIL="1")[0], 7)
        self.assertFalse(lock.exists())

    def test_orphan_lock_is_reclaimed(self):
        self.box.ready("noxys")
        dead = subprocess.Popen(["true"])
        dead.wait()
        lock = self.box.state / "noxys.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text("%d\n" % dead.pid)
        rc, _, err = self.box.wrap("ls", LIVESYNC_LOCK_WAIT="2")
        self.assertEqual(rc, 0, err)
        self.assertFalse(lock.exists())

    # ------------------------------------------- review fix round 1 (wrapper)
    @staticmethod
    def dead_pid():
        dead = subprocess.Popen(["true"])
        dead.wait()
        return dead.pid

    def sleeper(self):
        p = subprocess.Popen(["sleep", "60"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def test_concurrent_takeover_of_a_stale_lock_never_overlaps_inside_node(self):
        self.box.ready("noxys")
        lock = self.box.state / "noxys.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text("%d\n" % self.dead_pid())
        overlap = self.box.root / "overlap"
        procs = [
            self.box.popen(
                WRAP,
                "ls",
                FAKE_NODE_OVERLAP=str(overlap),
                FAKE_NODE_SLEEP="1",
                LIVESYNC_LOCK_WAIT="30",
            )
            for _ in range(3)
        ]
        results = [(p.communicate(), p.returncode) for p in procs]
        for (out, err), rc in results:
            self.assertEqual(rc, 0, "overlap inside node or lock stolen: " + err)
        self.assertEqual(len(self.box.node_calls()), 3)
        self.assertFalse(lock.exists())
        self.assertFalse((self.box.state / "noxys.lock.reap").exists())

    def test_release_does_not_delete_a_lock_that_is_not_ours(self):
        self.box.ready("noxys")
        lock = self.box.state / "noxys.lock"
        p = self.box.popen(WRAP, "ls", FAKE_NODE_SLEEP="2")
        for _ in range(100):
            if (lock / "node").exists():
                break
            time.sleep(0.05)
        else:
            self.fail("wrapper never started node")
        other = self.sleeper()
        (lock / "pid").write_text("%d\n" % other.pid)
        p.communicate()
        self.assertEqual(p.returncode, 0)
        self.assertTrue(lock.exists(), "a lock carrying another pid must survive")
        self.assertEqual((lock / "pid").read_text().strip(), str(other.pid))

    def test_put_still_gets_stdin_and_exit_code_is_propagated(self):
        self.box.ready("noxys")
        got = self.box.root / "stdin-seen"
        rc, _, err = self.box.wrap(
            "put",
            "Robot Workspace/a.md",
            stdin="body-from-agent\n",
            FAKE_NODE_STDIN=str(got),
        )
        self.assertEqual(rc, 0, err)
        self.assertEqual(got.read_text(), "body-from-agent\n")
        rc, _, _ = self.box.wrap(
            "put", "Robot Workspace/a.md", stdin="x", FAKE_NODE_FAIL="1"
        )
        self.assertEqual(rc, 7)

    def test_lock_with_dead_wrapper_but_live_node_is_not_taken_over(self):
        self.box.ready("noxys")
        lock = self.box.state / "noxys.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text("%d\n" % self.dead_pid())
        (lock / "node").write_text("%d\n" % self.sleeper().pid)
        rc, _, err = self.box.wrap("ls", LIVESYNC_LOCK_WAIT="1")
        self.assertEqual(rc, 3, err)
        self.assertEqual(self.box.node_calls(), [])
        self.assertTrue(lock.exists())

    def test_sigkill_of_the_wrapper_keeps_the_lock_while_node_runs(self):
        self.box.ready("noxys")
        p, lock = self.hold("noxys")
        for _ in range(100):
            if (lock / "node").exists():
                break
            time.sleep(0.05)
        else:
            self.fail("node pid never recorded")
        os.kill(p.pid, signal.SIGKILL)
        p.wait()
        rc, _, err = self.box.wrap("--instance", "noxys", "ls", LIVESYNC_LOCK_WAIT="1")
        self.assertEqual(rc, 3, err)
        self.kill_group(p)

    def test_write_prefix_with_a_glob_character_does_not_glob_match(self):
        self.box.ready("noxys")
        envf = self.box.cfg / "noxys/instance.env"
        envf.write_text(
            envf.read_text().replace(
                'LIVESYNC_WRITE_PREFIXES=""', 'LIVESYNC_WRITE_PREFIXES="*"'
            )
        )
        cwd = self.box.root / "cwd"
        (cwd / "Other").mkdir(parents=True)
        rc, _, _ = self.box.wrap("put", "Other/x.md", cwd=str(cwd))
        self.assertEqual(rc, 2, "a * prefix must not expand to file names of the cwd")
        self.assertEqual(self.box.node_calls(), [])

    def test_relative_db_in_instance_env_is_refused(self):
        self.box.ready("noxys")
        envf = self.box.cfg / "noxys/instance.env"
        envf.write_text(
            re.sub(r'LIVESYNC_DB="[^"]*"', 'LIVESYNC_DB="rel/db"', envf.read_text())
        )
        rc, _, err = self.box.wrap("ls")
        self.assertEqual(rc, 2)
        self.assertIn("absolute", err)
        self.assertEqual(self.box.node_calls(), [])


# ========================================================== livesync-uninstall
class UninstallTest(Base):
    systemctl = True
    hold = WrapperTest.hold
    kill_group = staticmethod(WrapperTest.kill_group)

    def test_selector_is_required(self):
        self.box.install("noxys")
        self.assertEqual(self.box.uninstall()[0], 2)
        self.assertEqual(self.box.uninstall("--purge", "--yes")[0], 2)
        self.assertEqual(self.box.uninstall("--instance", "noxys", "--all")[0], 2)
        self.assertEqual(self.box.uninstall("--instance", "Bad_Name")[0], 2)
        self.assertTrue(self.box.lib.exists())

    def test_one_of_two_vaults_leaves_the_other_active(self):
        self.box.ready("noxys", "jsoyer")
        rc, _, err = self.box.uninstall("--instance", "noxys")
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.box.lib.exists(), "payload kept for the other vault")
        marker = (self.box.state / "opt-out.d/noxys").read_text()
        self.assertRegex(marker, r"\d{4}-\d{2}-\d{2}T")
        self.assertIn("reason=uninstall", marker)
        self.assertFalse((self.box.state / "opt-out").exists())
        self.assertTrue(
            (self.box.cfg / "noxys/instance.env").exists(), "kept without --purge"
        )
        self.assertEqual(self.box.wrap("--instance", "jsoyer", "ls")[0], 0)

    def test_last_vault_removes_the_payload_and_never_the_vault_folder_or_wrapper(self):
        self.box.ready("noxys")
        vault = self.box.vault / "noxys"
        vault.mkdir(parents=True)
        (vault / "note.md").write_text("keep me")
        local = self.box.home / ".local/bin"
        local.mkdir(parents=True)
        (local / "livesync").write_text("wrapper")
        self.assertEqual(self.box.uninstall("--instance", "noxys")[0], 0)
        self.assertFalse(self.box.lib.exists())
        self.assertEqual((vault / "note.md").read_text(), "keep me")
        self.assertTrue((local / "livesync").exists())

    def test_all_writes_host_marker_and_removes_the_payload(self):
        self.box.ready("noxys", "jsoyer")
        self.assertEqual(self.box.uninstall("--all")[0], 0)
        self.assertFalse(self.box.lib.exists())
        marker = (self.box.state / "opt-out").read_text()
        self.assertIn("reason=uninstall", marker)

    def test_purge_needs_confirmation_and_removes_instance_dirs_only(self):
        self.box.ready("noxys", "jsoyer")
        vault = self.box.vault / "noxys"
        vault.mkdir(parents=True)
        rc, _, _ = self.box.uninstall("--instance", "noxys", "--purge", stdin="n\n")
        self.assertNotEqual(rc, 0)
        self.assertTrue((self.box.cfg / "noxys").exists())
        rc, _, err = self.box.uninstall("--instance", "noxys", "--purge", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertFalse((self.box.cfg / "noxys").exists())
        self.assertFalse((self.box.share / "noxys").exists())
        self.assertTrue((self.box.cfg / "jsoyer/instance.env").exists())
        self.assertTrue((self.box.share / "pin.env").exists())
        self.assertTrue(vault.exists())

    def test_purge_makes_the_instance_not_count_for_payload_removal(self):
        self.box.ready("noxys", "jsoyer")
        self.assertEqual(
            self.box.uninstall("--instance", "noxys", "--purge", "--yes")[0], 0
        )
        self.assertTrue(self.box.lib.exists())
        self.assertEqual(self.box.uninstall("--instance", "jsoyer")[0], 0)
        self.assertFalse(self.box.lib.exists())

    def test_stops_mirror_units_without_failing_when_absent(self):
        self.box.ready("noxys")
        rc, _, _ = self.box.uninstall("--instance", "noxys", FAKE_SYSTEMCTL_RC="5")
        self.assertEqual(rc, 0)
        self.assertIn(
            "systemctl --user stop livesync-mirror@noxys.service", self.box.calls_text()
        )
        rc, _, _ = self.box.uninstall("--all", FAKE_SYSTEMCTL_RC="5")
        self.assertEqual(rc, 0)
        self.assertIn("livesync-mirror@*.service", self.box.calls_text())

    # ------------------------------------------- review fix round 1 (uninstall)
    def set_vault(self, name, vault):
        envf = self.box.cfg / name / "instance.env"
        envf.write_text(
            re.sub(
                r'LIVESYNC_VAULT="[^"]*"',
                'LIVESYNC_VAULT="%s"' % vault,
                envf.read_text(),
            )
        )

    def test_purge_refuses_a_vault_inside_the_instance_directories(self):
        self.box.ready("noxys")
        link = self.box.root / "link-to-data"
        link.symlink_to(self.box.share / "noxys")
        for vault in (
            self.box.cfg / "noxys",
            str(self.box.cfg / "noxys") + "/",
            self.box.cfg / "noxys/vault",
            self.box.share / "noxys",
            self.box.share / "noxys/exchange/v",
            link,
        ):
            self.set_vault("noxys", vault)
            rc, _, err = self.box.uninstall("--instance", "noxys", "--purge", "--yes")
            self.assertEqual(rc, 2, (vault, err))
            self.assertTrue((self.box.cfg / "noxys/instance.env").exists(), vault)
            self.assertTrue((self.box.share / "noxys/db").exists(), vault)
            self.assertFalse((self.box.state / "opt-out.d/noxys").exists(), vault)
            self.assertTrue(self.box.lib.exists(), vault)
        # a vault elsewhere (even a prefix-sharing sibling) does not block the purge
        sibling = str(self.box.cfg / "noxys") + "-vault"
        self.set_vault("noxys", sibling)
        rc, _, err = self.box.uninstall("--instance", "noxys", "--purge", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertFalse((self.box.cfg / "noxys").exists())

    def test_purge_vault_guard_is_fail_closed_on_dot_components_and_symlinks(self):
        self.box.ready("noxys")
        cfg, share = str(self.box.cfg), str(self.box.share)
        alias3 = self.box.root / "alias3"
        alias3.symlink_to(self.box.share / "noxys")
        for vault in (
            cfg + "/x/../noxys/v",
            share + "/noxys/./v",
            share + "//noxys/v",
            str(alias3) + "/new/v",
        ):
            self.set_vault("noxys", vault)
            rc, _, err = self.box.uninstall("--instance", "noxys", "--purge", "--yes")
            self.assertEqual(rc, 2, (vault, err))
            self.assertTrue((self.box.cfg / "noxys/instance.env").exists(), vault)
            self.assertTrue((self.box.share / "noxys/db").exists(), vault)

    def test_purge_busy_instance_is_code_3_and_nothing_changes(self):
        self.box.ready("noxys", "jsoyer")
        self.box.calls.write_text("")  # the setup calls (systemctl answers 0 to everything) are not under test
        p, lock = self.hold("noxys")
        rc, _, err = self.box.uninstall(
            "--instance", "noxys", "--purge", "--yes", LIVESYNC_LOCK_WAIT="1"
        )
        self.assertEqual(rc, 3, err)
        self.assertIn("busy", err)
        self.assertTrue((self.box.cfg / "noxys/instance.env").exists())
        self.assertTrue((self.box.share / "noxys/db").exists())
        self.assertFalse((self.box.state / "opt-out.d/noxys").exists())
        self.assertNotIn("systemctl", self.box.calls_text())
        self.kill_group(p)
        rc, _, err = self.box.uninstall("--instance", "noxys", "--purge", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertFalse((self.box.cfg / "noxys").exists())

    def test_payload_is_kept_while_any_instance_is_locked(self):
        self.box.ready("noxys", "jsoyer")
        p, lock = self.hold("jsoyer")
        rc, _, err = self.box.uninstall("--all")
        self.assertEqual(rc, 3, err)
        self.assertTrue(self.box.lib.exists())
        self.assertFalse((self.box.state / "opt-out").exists())
        # removing the other vault is fine: the payload is not removed
        self.assertEqual(self.box.uninstall("--instance", "noxys")[0], 0)
        self.assertTrue(self.box.lib.exists())
        # but as the last vault (jsoyer is purged from the list) it is refused
        shutil.rmtree(str(self.box.cfg / "jsoyer"))
        rc, _, err = self.box.uninstall("--instance", "noxys")
        self.assertEqual(rc, 3, err)
        self.assertTrue(self.box.lib.exists())
        self.kill_group(p)
        self.assertEqual(self.box.uninstall("--all")[0], 0)
        self.assertFalse(self.box.lib.exists())

    def test_purge_removes_the_lock_and_alerted_state_of_the_instance(self):
        self.box.ready("noxys", "jsoyer")
        dead = subprocess.Popen(["true"])
        dead.wait()
        lock = self.box.state / "noxys.lock"
        lock.mkdir(parents=True)
        (lock / "pid").write_text("%d\n" % dead.pid)
        (self.box.state / "noxys.alerted").write_text("x")
        (self.box.state / "jsoyer.alerted").write_text("x")
        rc, _, err = self.box.uninstall("--instance", "noxys", "--purge", "--yes")
        self.assertEqual(rc, 0, err)
        self.assertFalse(lock.exists())
        self.assertFalse((self.box.state / "noxys.alerted").exists())
        self.assertTrue((self.box.state / "jsoyer.alerted").exists())
        self.assertFalse((self.box.state / "noxys.lock.reap").exists())


# =================================================================== sources
SCRIPTS = (SETUP, WRAP, UNINSTALL)
FLEET_HOSTS = (
    "REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|REDACTED-HOST|openbot|orcadev|"
    "REDACTED-HOST|REDACTED-HOST|REDACTED-HOST"
)


class SourceTest(unittest.TestCase):
    def test_no_fleet_hostname_in_the_sprint_scripts(self):
        for f in SCRIPTS + (SETTINGS, SHARE_SRC / "settings.base.json"):
            self.assertIsNone(re.search(FLEET_HOSTS, f.read_text()), f.name)

    def test_bash_3_2_portability(self):
        bad = (
            r"declare -A|mapfile|readarray|[$][{][A-Za-z_]+(,,|\^\^)[}]|&>>|[|]&|\[\[ -v|mv -T|sort -V|"
            r"readlink -f"
        )
        for f in SCRIPTS:
            self.assertIsNone(re.search(bad, f.read_text()), f.name)
            subprocess.check_call(["bash", "-n", str(f)])

    def test_setup_never_builds(self):
        pattern = r"(^|[^-])(npm (ci|install)|git clone)"
        for f in (SETUP, WRAP):
            self.assertIsNone(re.search(pattern, f.read_text(), re.M), f.name)

    def test_setup_lists_every_workstation_profile_and_modes(self):
        text = SETUP.read_text()
        for p in (
            "mac-personal",
            "mac-pro",
            "fedora-desktop",
            "fedora-atomic",
            "toolbox",
            "ubuntu-desktop",
            "arch-desktop",
            "omarchy",
        ):
            self.assertIn(p, text)
        for token in (
            "cli",
            "daemon",
            "livesync-cli/deny",
            "opt-out.d",
            "--clear-host-opt-out",
        ):
            self.assertIn(token, text)

    def test_wrapper_contract_tokens(self):
        text = WRAP.read_text()
        for token in ("pull-rev", "LIVESYNC_WRITE_PREFIXES", ".lock", "node-path"):
            self.assertIn(token, text)
        # INVARIANTS.md "Commandes destructrices bloquées" greps for the word rebuild
        self.assertRegex(text, r"\brebuild\b")

    def test_help_is_in_the_header_of_every_script(self):
        for f in SCRIPTS:
            out = subprocess.run(
                ["bash", str(f), "--help"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                env={"PATH": os.environ["PATH"], "HOME": "/nonexistent"},
            )
            self.assertEqual(out.returncode, 0, f.name)
            self.assertIn("Usage", out.stdout, f.name)
            self.assertNotRegex(out.stdout, r"op://|TEST-|password=")

    def test_setup_help_documents_its_environment_variables(self):
        out = subprocess.run(
            ["bash", str(SETUP), "--help"],
            stdout=subprocess.PIPE,
            universal_newlines=True,
            env={"PATH": os.environ["PATH"], "HOME": "/nonexistent"},
        ).stdout
        self.assertIn("LIVESYNC_SHARE", out)
        self.assertIn("LIVESYNC_SYSTEM_UPDATER", out)

    def test_validate_yml_runs_the_new_tests(self):
        self.assertIn("python3 scripts/test_livesync_settings.py", VALIDATE)
        self.assertIn("python3 scripts/test_livesync_cli.py", VALIDATE)


if __name__ == "__main__":
    unittest.main()
