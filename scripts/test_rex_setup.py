#!/usr/bin/env python3
"""Tests for rex-setup / rex-uninstall: fake binaries, temp HOME, no network."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "dot_local" / "bin"
SETUP = BIN / "executable_rex-setup"
UNINSTALL = BIN / "executable_rex-uninstall"
BASH = shutil.which("bash")
TOOLS = ("bash sh cat chmod cp dirname grep head id ln mkdir mktemp rm rmdir sed tr "
         "tail uname env touch awk readlink").split()
FLAG = "--extra-listen tailnet://:7297"
ADDRESS = "http://box.example.ts.net:7297"

REX = r'''#!/bin/sh
echo "rex $*" >> "$LOG"
d="$HOME/.config/systemd/user"
case "$*" in
  version) echo "rex 1.2.3" ;;
  "server install")
    if [ -z "$PACKAGED" ]; then
      mkdir -p "$d"; printf '[Service]\nExecStart=%s server run\n' "$0" > "$d/rex.service"
    fi ;;
  "server install "*) echo "server flags are not supported on Linux" >&2; exit 1 ;;
  "server uninstall") rm -f "$d/rex.service" ;;
esac
'''
PERL_REX = '#!/usr/bin/perl\n# (R)?ex\n'
# What curl "downloads": behaves like the real installer for --user.
INSTALLER = r'''echo "installer $*" >> "$LOG"
mkdir -p "$HOME/.local/bin"
cp "$FAKE_REX" "$HOME/.local/bin/rex"; chmod +x "$HOME/.local/bin/rex"
case " $* " in *" --user "*) "$HOME/.local/bin/rex" server install ;; esac
'''


class Base(unittest.TestCase):
    os_name = "Linux"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.home = self.tmp / "home"
        self.fake = self.tmp / "fake"
        self.sys = self.tmp / "sysbin"
        self.apps = self.tmp / "Applications"
        self.log = self.tmp / "log"
        for d in (self.home, self.fake, self.sys, self.apps):
            d.mkdir()
        self.log.touch()
        for tool in TOOLS:
            real = shutil.which(tool)
            if real:
                (self.fake / tool).symlink_to(real)
        self.tool("uname", 'case "$1" in -m) echo x86_64 ;; *) echo %s ;; esac' % self.os_name)
        self.tool("id", 'case "$1" in -u) echo "${FAKE_UID:-1000}" ;; *) echo tester ;; esac')
        (self.tmp / "installer.sh").write_text(INSTALLER)
        (self.tmp / "rex.fake").write_text(REX)
        self.tool("curl", '''echo "curl $*" >> "$LOG"
while [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done
cp "$FAKE_INSTALLER" "$out"''')
        self.proc = self.tmp / "proc"
        (self.proc / "4242").mkdir(parents=True)
        self.tool("systemctl", r'''u="$HOME/.config/systemd/user/rex.service"
[ -f "$u" ] || u="$PACKAGED"
cmd() { cat "$u" "$HOME"/.config/systemd/user/rex.service.d/*.conf 2>/dev/null | sed -n 's/^ExecStart=\(..*\)/\1/p' | tail -n 1; }
case "$*" in
  *is-enabled*) echo "${ENABLED:-enabled}" ;;
  *"show -p FragmentPath"*) echo "$u" ;;
  *"show -p ExecStart"*) echo "{ path=rex ; argv[]=$(cmd) ; ignore_errors=no ; }" ;;
  *"show -p MainPID"*) if [ -f "$REX_PROC_DIR/4242/cmdline" ]; then echo 4242; else echo 0; fi ;;
  *daemon-reload*) echo "systemctl $*" >> "$LOG"; [ -z "$FAIL_RELOAD" ] ;;
  *"restart rex.service"*) echo "systemctl $*" >> "$LOG"; cmd | tr ' ' '\0' > "$REX_PROC_DIR/4242/cmdline" ;;
  *) echo "systemctl $*" >> "$LOG" ;;
esac''')
        self.tool("loginctl", 'echo "loginctl $*" >> "$LOG"; echo Linger=yes')
        self.tool("sudo", 'echo "sudo $*" >> "$LOG"; "$@"')
        self.tool("sleep", "exit 0")
        self.tailscale()
        # The port is "open" once a unit or drop-in asks for it.
        self.tool("ss", '''grep -qs 7297 "$REX_PROC_DIR/4242/cmdline" && \
echo 'LISTEN 0 128 100.64.0.1:7297 0.0.0.0:* users:(("rex",pid=4242,fd=3))'
exit 0''')

    def tailscale(self, tags=False, up=True):
        extra = '"Tags": ["tag:server"],' if tags else ""
        self.tool("tailscale", '''case "$*" in
  *--json*) cat <<'JSON'
{"Self": {%s "DNSName": "box.example.ts.net."}}
JSON
  ;;
  status*) exit %d ;;
  ip) echo 100.64.0.1 ;;
esac''' % (extra, 0 if up else 1))

    def tool(self, name, body, where=None):
        path = (where or self.fake) / name
        if path.is_symlink() or path.exists():
            path.unlink()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body if body.startswith("#!") else "#!/bin/sh\n" + body + "\n")
        path.chmod(0o755)
        return path

    def run_script(self, script, *args, **env):
        environ = {
            "HOME": str(self.home), "LOG": str(self.log),
            "PATH": "%s:%s" % (self.fake, self.sys),
            "FAKE_INSTALLER": str(self.tmp / "installer.sh"),
            "FAKE_REX": str(self.tmp / "rex.fake"), "PACKAGED": "",
            "FAIL_RELOAD": "", "REX_PROC_DIR": str(self.proc),
            "REX_APP_DIR": str(self.apps), "TMPDIR": str(self.tmp),
        }
        environ.update(env)
        return subprocess.run([BASH, str(script)] + list(args), env=environ,
                              stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, timeout=60)

    def setup_rex(self, *args, **env):
        return self.run_script(SETUP, *args, **env)

    def ok(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def calls(self):
        return self.log.read_text()

    @property
    def local_rex(self):
        return self.home / ".local/bin/rex"

    @property
    def unit(self):
        return self.home / ".config/systemd/user/rex.service"

    @property
    def dropin(self):
        return self.home / ".config/systemd/user/rex.service.d/10-rex-setup-tailscale.conf"


class LinuxSetup(Base):
    def test_gui_rejected(self):
        r = self.setup_rex("--gui")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Linux", r.stderr)

    def test_root_refused(self):
        r = self.setup_rex(FAKE_UID="0")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("root", r.stderr)
        self.assertNotIn("curl", self.calls())

    def test_bad_options(self):
        for args in (["--channel", "nightly"], ["--channel"], ["--allow-anonymous"],
                     ["--no-tailscale", "--allow-identified"]):
            self.assertNotEqual(self.setup_rex(*args).returncode, 0, args)

    def test_full_install_serves_tailnet(self):
        r = self.ok(self.setup_rex("--user", "--channel", "preview"))
        calls = self.calls()
        self.assertIn("installer --channel preview --user", calls)
        self.assertIn("rex server install\n", calls)
        self.assertIn("rex skill setup", calls)
        self.assertIn("systemctl --user restart rex.service", calls)
        self.assertNotIn("allow-anonymous", calls)
        self.assertNotIn("--tailscale", calls)
        self.assertNotIn("allow-identified", calls)
        text = self.dropin.read_text()
        self.assertIn("ExecStart=\nExecStart=%s server run %s\n" % (self.local_rex, FLAG), text)
        self.assertIn(ADDRESS, r.stdout)

    def packaged_unit(self):
        unit = self.tmp / "usr" / "rex.service"
        unit.parent.mkdir()
        self.tool("rex", REX, self.sys)
        unit.write_text("[Service]\nExecStart=%s server run\n" % (self.sys / "rex"))
        return str(unit)

    def test_packaged_unit(self):
        self.ok(self.setup_rex("--no-install", PACKAGED=self.packaged_unit()))
        self.assertIn("server run " + FLAG, self.dropin.read_text())
        self.assertFalse(self.unit.exists())

    def test_failed_reload_does_not_leave_access_open(self):
        self.ok(self.setup_rex("--allow-identified"))
        r = self.setup_rex("--no-allow-identified", FAIL_RELOAD="1")
        self.assertNotEqual(r.returncode, 0)
        self.log.write_text("")
        self.ok(self.setup_rex("--no-install"))
        self.assertIn("restart rex.service", self.calls())
        self.assertNotIn("allow-identified", (self.proc / "4242/cmdline").read_text())

    def test_no_tailscale_strips_flags_from_unit(self):
        self.ok(self.setup_rex())
        self.unit.write_text("[Service]\nExecStart=%s server run %s --tailnet-allow-identified\n"
                             % (self.local_rex, FLAG))
        self.tool("rex", REX.replace('"server install")', '"server-install-noop")'), self.local_rex.parent)
        self.ok(self.setup_rex("--no-tailscale", "--no-install"))
        self.assertNotIn("tailnet", (self.proc / "4242/cmdline").read_text())

    def test_foreign_override_is_rejected(self):
        d = self.dropin.parent
        d.mkdir(parents=True)
        (d / "99-mine.conf").write_text(
            "[Service]\nExecStart=\nExecStart=/x server run --extra-listen tcp://0.0.0.0:9\n")
        r = self.setup_rex()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("requested access", r.stderr)

    def test_port_held_by_someone_else(self):
        self.tool("ss", 'echo "LISTEN 0 128 0.0.0.0:7297 0.0.0.0:* users:((x,pid=7,fd=3))"')
        self.assertNotEqual(self.setup_rex().returncode, 0)

    def test_no_user_manager_over_existing_server_fails(self):
        self.ok(self.setup_rex("--allow-identified"))
        self.tool("systemctl", "exit 1")
        r = self.setup_rex("--no-allow-identified", "--no-install")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NOT reconfigured", r.stderr)

    def test_embedded_node_turned_off(self):
        self.ok(self.setup_rex())
        self.log.write_text("")
        self.ok(self.setup_rex("--no-install"))
        self.assertIn("rex server tailscale off", self.calls())
        self.assertNotIn("restart", self.calls())

    def test_listener_without_owner_info_keeps_sessions(self):
        self.ok(self.setup_rex())
        self.tool("ss", 'echo "LISTEN 0 128 100.64.0.1:7297 0.0.0.0:*"')
        self.log.write_text("")
        r = self.ok(self.setup_rex("--no-install"))
        self.assertNotIn("restart", self.calls())
        self.assertNotIn("server stop", self.calls())
        self.assertEqual(r.returncode, 0)

    def test_listener_on_lan_address_fails(self):
        self.tool("ss", 'echo \'LISTEN 0 128 192.168.1.5:7297 0.0.0.0:* users:(("rex",pid=4242,fd=3))\'')
        self.assertNotEqual(self.setup_rex().returncode, 0)

    def test_update_keeps_disabled_service_and_linger(self):
        self.ok(self.setup_rex("--user"))
        self.tool("loginctl", 'echo "loginctl $*" >> "$LOG"; echo Linger=no')
        self.log.write_text("")
        self.ok(self.setup_rex("--update", ENABLED="disabled"))
        self.assertIn("systemctl --user disable rex.service", self.calls())
        self.assertIn("loginctl disable-linger tester", self.calls())

    def test_update_refused_from_inside_rex(self):
        self.ok(self.setup_rex("--user"))
        self.log.write_text("")
        r = self.setup_rex("--update", REX_BLOCK="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("installer", self.calls())

    def test_rerun_does_not_restart(self):
        self.ok(self.setup_rex("--user"))
        self.log.write_text("")
        self.ok(self.setup_rex("--user"))
        self.assertNotIn("installer ", self.calls())
        self.assertNotIn("restart", self.calls())
        self.assertEqual(self.dropin.read_text().count(FLAG), 1)

    def test_listener_missing_fails(self):
        self.tool("ss", "exit 0")
        r = self.setup_rex("--user")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("7297", r.stderr)

    def test_requires_tailscale_before_installing(self):
        self.tailscale(up=False)
        r = self.setup_rex()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("Tailscale", r.stderr)
        (self.fake / "tailscale").unlink()
        self.assertNotEqual(self.setup_rex().returncode, 0)
        self.assertNotIn("curl", self.calls())
        # Not needed when no server is configured.
        self.ok(self.setup_rex("--user", "--no-service"))

    def test_no_tailscale(self):
        (self.fake / "tailscale").unlink()
        r = self.ok(self.setup_rex("--user", "--no-tailscale"))
        self.assertNotIn("tailnet", self.calls())
        self.assertFalse(self.dropin.exists())
        self.assertNotIn("7297", r.stdout)

    def test_no_tailscale_reconfigures(self):
        self.ok(self.setup_rex("--user"))
        self.log.write_text("")
        self.ok(self.setup_rex("--no-tailscale"))
        self.assertFalse(self.dropin.exists())
        self.assertIn("restart rex.service", self.calls())

    def test_tagged_machine_warns(self):
        self.tailscale(tags=True)
        r = self.ok(self.setup_rex())
        self.assertIn("--allow-identified", r.stderr)
        self.assertNotIn("tailnet-allow-identified", self.calls())
        r = self.ok(self.setup_rex("--allow-identified"))
        self.assertIn(FLAG + " --tailnet-allow-identified", self.dropin.read_text())

    def test_no_service_undoes_installer_server(self):
        self.ok(self.setup_rex("--user", "--no-service"))
        self.assertTrue(self.local_rex.exists())
        self.assertFalse(self.unit.exists())
        self.assertNotIn("rex skill", self.calls())

    def test_no_service_keeps_existing_server(self):
        self.ok(self.setup_rex("--user"))
        self.ok(self.setup_rex("--user", "--no-service", "--channel", "stable"))
        self.assertTrue(self.unit.exists())

    def test_no_skill(self):
        self.ok(self.setup_rex("--no-skill"))
        self.assertNotIn("rex skill", self.calls())

    def test_no_install_requires_rex(self):
        r = self.setup_rex("--no-install")
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("curl", self.calls())

    def test_no_install_configures(self):
        self.tool("rex", REX, self.sys)
        self.ok(self.setup_rex("--no-install"))
        self.assertNotIn("curl", self.calls())
        self.assertIn("rex server install", self.calls())
        self.assertIn("rex skill setup", self.calls())

    def test_perl_rex_is_not_rex(self):
        self.tool("rex", PERL_REX, self.sys)
        self.assertNotEqual(self.setup_rex("--no-install").returncode, 0)
        # A package install would replace (R)?ex: refused.
        r = self.setup_rex()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("--user", r.stderr)
        self.assertNotIn("curl", self.calls())
        self.ok(self.setup_rex("--user"))

    def test_without_systemd(self):
        self.tool("systemctl", "exit 1")
        r = self.ok(self.setup_rex())
        self.assertIn("rex server start " + FLAG, r.stderr)
        self.assertNotIn("rex server install", self.calls())

    def test_download_failure_runs_nothing(self):
        self.tool("curl", "exit 22")
        self.assertNotEqual(self.setup_rex().returncode, 0)
        self.assertNotIn("installer", self.calls())

    def test_dry_run(self):
        r = self.ok(self.setup_rex("--dry-run", "--user"))
        self.assertIn(FLAG, r.stdout)
        # Only read-only probes may run.
        for line in self.calls().splitlines():
            self.assertTrue(line.startswith("loginctl show-user"), line)
        self.assertFalse(self.local_rex.exists())
        self.assertFalse(self.dropin.exists())

    def test_update(self):
        self.ok(self.setup_rex("--user"))
        self.log.write_text("")
        self.ok(self.setup_rex("--update"))
        self.assertIn("installer --user", self.calls())
        self.assertNotIn("rex skill", self.calls())
        self.assertTrue(self.dropin.exists())

    def test_status(self):
        self.ok(self.setup_rex("--status"))
        self.ok(self.setup_rex("--user"))
        r = self.ok(self.setup_rex("--status"))
        self.assertIn("1.2.3", r.stdout)
        self.assertIn(ADDRESS, r.stdout)

    def test_refuses_to_restart_from_inside_rex(self):
        r = self.setup_rex(REX_SERVER="/run/user/1000/rex")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("outside Rex", r.stderr)
        self.assertNotIn("server", self.calls())

    def test_rerun_keeps_no_tailscale(self):
        self.ok(self.setup_rex("--no-tailscale"))
        self.ok(self.setup_rex("--no-install"))
        self.assertNotIn("7297", self.unit.read_text())
        self.assertFalse(self.dropin.exists())

    def test_rerun_keeps_allow_identified(self):
        self.ok(self.setup_rex("--allow-identified"))
        self.ok(self.setup_rex("--no-install"))
        self.assertIn("--tailnet-allow-identified", self.dropin.read_text())
        self.ok(self.setup_rex("--no-install", "--no-allow-identified"))
        self.assertNotIn("--tailnet-allow-identified", self.dropin.read_text())

    def test_no_ss_does_not_restart_on_rerun(self):
        self.ok(self.setup_rex())
        (self.fake / "ss").unlink()
        self.log.write_text("")
        self.ok(self.setup_rex("--no-install"))
        self.assertNotIn("restart", self.calls())

    def test_uninstall_refused_from_inside_rex(self):
        self.ok(self.setup_rex())
        r = self.run_script(UNINSTALL, "-y", REX_BLOCK="1")
        self.assertNotEqual(r.returncode, 0)
        self.assertTrue(self.local_rex.exists() or self.unit.exists())

    def test_help(self):
        out = self.ok(self.setup_rex("--help")).stdout
        self.assertIn("--no-tailscale", out)
        self.assertNotIn("set -euo", out)


class LinuxUninstall(Base):
    def install_user(self):
        self.ok(self.setup_rex("--user"))
        for name in ("rex-net-tailscale", "rex-net-pair", "rex-net-mine"):
            self.tool(name, "true", self.local_rex.parent)
        (self.local_rex.parent / "rex-open").symlink_to("rex")
        self.tool("plutil", 'cat "$6"')
        for d in (".config/rex", ".local/state/rex"):
            (self.home / d).mkdir(parents=True)
        self.log.write_text("")

    def test_user_install(self):
        self.install_user()
        self.ok(self.run_script(UNINSTALL, "-y"))
        calls = self.calls()
        self.assertLess(calls.index("rex skill remove"), calls.index("rex server uninstall"))
        self.assertEqual([p.name for p in self.local_rex.parent.iterdir()], ["rex-net-mine"])
        self.assertFalse(self.dropin.exists())
        self.assertTrue((self.home / ".config/rex").exists())
        self.assertTrue((self.home / ".local/state/rex").exists())

    def test_purge_via_setup_dry_run_then_real(self):
        self.install_user()
        self.ok(self.setup_rex("--uninstall", "--dry-run"))
        self.assertTrue(self.local_rex.exists())
        self.assertTrue(self.dropin.exists())
        self.ok(self.run_script(UNINSTALL, "-y", "--purge"))
        self.assertFalse((self.home / ".config/rex").exists())
        self.assertFalse((self.home / ".local/state/rex").exists())

    def test_needs_confirmation(self):
        self.install_user()
        self.ok(self.run_script(UNINSTALL))
        self.assertTrue(self.local_rex.exists())

    def test_package(self):
        self.tool("rex", REX, self.sys)
        self.tool("dpkg", 'echo "rex: $2"')
        self.tool("apt-get", 'echo "apt-get $*" >> "$LOG"')
        self.ok(self.run_script(UNINSTALL, "-y"))
        self.assertIn("sudo apt-get remove -y rex", self.calls())

    def test_perl_rex_kept(self):
        perl = self.tool("rex", PERL_REX, self.sys)
        self.tool("dpkg", 'echo "rex: $2"')
        self.tool("apt-get", 'echo "apt-get $*" >> "$LOG"')
        self.ok(self.run_script(UNINSTALL, "-y"))
        self.assertTrue(perl.exists())
        self.assertNotIn("apt-get", self.calls())


class MacOS(Base):
    os_name = "Darwin"

    def setUp(self):
        super().setUp()
        self.tool("sw_vers", "echo 15.1")
        self.tool("plutil", 'case "$6" in */mnt/*) echo com.superlogical.rex ;; *) cat "$6" ;; esac')
        self.tool("hdiutil", '''echo "hdiutil $*" >> "$LOG"
if [ "$1" = attach ]; then
  while [ $# -gt 0 ]; do [ "$1" = -mountpoint ] && mkdir -p "$2/Rex.app"; shift; done
fi''')
        self.tool("codesign", 'echo "codesign $*" >> "$LOG"')
        self.tool("spctl", 'echo "spctl $*" >> "$LOG"')
        self.tool("ditto", 'echo "ditto $*" >> "$LOG"; mkdir -p "$2"')

    def test_headless_rejected(self):
        r = self.setup_rex("--headless")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("macOS", r.stderr)

    def test_install_verifies_before_copy(self):
        r = self.ok(self.setup_rex())
        calls = self.calls()
        self.assertIn("latest.dmg", calls)
        self.assertIn("-q -fsSL --proto =https --proto-redir =https", calls)
        self.assertLess(calls.index("codesign --verify --deep --strict"), calls.index("ditto"))
        self.assertLess(calls.index("spctl --assess"), calls.index("ditto"))
        self.assertIn("hdiutil detach", calls)
        self.assertTrue((self.apps / "Rex.app").is_dir())
        self.assertIn(":7297", r.stdout)

    def test_missing_tailscale_only_warns(self):
        (self.fake / "tailscale").unlink()
        r = self.ok(self.setup_rex())
        self.assertIn("Tailscale", r.stderr)

    def test_bad_signature_aborts(self):
        for name in ("codesign", "spctl"):
            with self.subTest(name):
                saved = (self.fake / name).read_text()
                self.tool(name, "exit 1")
                self.assertNotEqual(self.setup_rex().returncode, 0)
                self.assertFalse((self.apps / "Rex.app").exists())
                self.assertIn("hdiutil detach", self.calls())
                self.tool(name, saved)

    def test_old_macos(self):
        self.tool("sw_vers", "echo 14.6")
        self.assertNotEqual(self.setup_rex().returncode, 0)
        self.assertNotIn("curl", self.calls())

    def test_skill_with_cli_no_server(self):
        (self.apps / "Rex.app").mkdir()
        self.tool("rex", REX, self.sys)
        self.ok(self.setup_rex())
        self.assertIn("rex skill setup", self.calls())
        self.assertNotIn("rex server", self.calls())
        self.assertNotIn("curl", self.calls())

    def vendor_app(self):
        plist = self.apps / "Rex.app/Contents/Info.plist"
        plist.parent.mkdir(parents=True)
        plist.write_text("com.superlogical.rex")

    def test_wrong_bundle_identifier_not_installed(self):
        self.tool("plutil", "echo org.other.rex")
        self.assertNotEqual(self.setup_rex().returncode, 0)
        self.assertFalse((self.apps / "Rex.app").exists())

    def test_foreign_rex_open_kept(self):
        self.tool("rex", REX, self.home / ".local/bin")
        link = self.home / ".local/bin/rex-open"
        link.symlink_to("/usr/bin/xdg-open")
        self.ok(self.run_script(UNINSTALL, "-y"))
        self.assertTrue(link.is_symlink())

    def test_uninstall_keeps_unknown_app(self):
        (self.apps / "Rex.app").mkdir()
        self.ok(self.run_script(UNINSTALL, "-y"))
        self.assertTrue((self.apps / "Rex.app").exists())

    def test_uninstall(self):
        self.vendor_app()
        data = self.home / "Library/Application Support/rex"
        data.mkdir(parents=True)
        self.ok(self.run_script(UNINSTALL, "-y"))
        self.assertFalse((self.apps / "Rex.app").exists())
        self.assertTrue(data.exists())
        self.ok(self.run_script(UNINSTALL, "-y", "--purge"))
        self.assertFalse(data.exists())


if __name__ == "__main__":
    unittest.main()
