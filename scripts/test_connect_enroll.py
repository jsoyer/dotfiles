#!/usr/bin/env python3
"""connect-enroll against fake `op`, `ssh`, `chezmoi` and a fake remote secret-read.

The fake ssh runs the remote command in a per-host fake HOME (sh -c), so the real remote
chezmoi.toml edit snippet is exercised end to end. argv of every fake call is recorded;
the token must never appear in argv, stdout or stderr, only in the host's token file
(proof that it travelled through the pipe).

Python 3.9 compatible, stdlib only.
"""

import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_connect-enroll"
TOKEN = "FAKE-TOKEN-ABC123-DO-NOT-LEAK"
URL = "https://connect-box.example-net.ts.net:8443"

FAKE_OP = """#!/bin/sh
echo "op $*" >> "$FAKE_ROOT/argv.log"
case "$1" in
  whoami) [ -f "$FAKE_ROOT/signed-out" ] && exit 1; exit 0 ;;
  connect) [ -n "$FAKE_OP_FAIL" ] && exit 1; echo "created $3" >> "$FAKE_ROOT/created.log"
           printf '%s\\n' "{token}"; exit 0 ;;
esac
exit 1
""".format(token=TOKEN)

FAKE_SSH = """#!/bin/sh
echo "ssh $*" >> "$FAKE_ROOT/argv.log"
while [ "$1" = "-o" ]; do shift 2; done
target="$1"; shift
host="${target#*@}"
export HOME="$FAKE_ROOT/$host/home"
mkdir -p "$HOME"
[ -f "$FAKE_ROOT/$host/down" ] && { echo "ssh: connect to host $host port 22: Connection timed out" >&2; exit 255; }
[ -f "$FAKE_ROOT/$host/unknownkey" ] && { echo "Host key verification failed." >&2; exit 255; }
[ -f "$FAKE_ROOT/$host/toomany" ] && { echo "Received disconnect from 100.64.0.9 port 22:2: Too many authentication failures" >&2; exit 255; }
[ -f "$FAKE_ROOT/$host/denied" ] && { echo "$host: Permission denied (publickey)." >&2; exit 255; }
case "$*" in
  *install-token*) [ "$FAKE_FAIL_INSTALL" = "$host" ] && { cat >/dev/null; exit 1; } ;;
esac
exec sh -c "$*"
"""

FAKE_CHEZMOI = """#!/bin/sh
echo "chezmoi $*" >> "$FAKE_ROOT/argv.log"
toml="$HOME/.config/chezmoi/chezmoi.toml"
mkdir -p "$HOME/.config/secret-read"
host=$(sed -n 's/^op_connect_host *= *"\\(.*\\)"/\\1/p' "$toml" 2>/dev/null | head -1)
printf 'OP_CONNECT_HOST=%s\\n' "$host" > "$HOME/.config/secret-read/config"
"""

FAKE_SECRET_READ = """#!/usr/bin/env python3
import os, sys
home = os.path.expanduser("~")
cfg = os.path.join(home, ".config/secret-read")
tok = os.path.join(cfg, "connect-token")
if "--install-token" in sys.argv:
    os.makedirs(cfg, exist_ok=True)
    data = sys.stdin.read().strip()
    if not data:
        sys.exit(2)
    open(tok, "w").write(data)
    sys.exit(0)
present = os.path.exists(tok)
host = ""
try:
    for line in open(os.path.join(cfg, "config")):
        if line.startswith("OP_CONNECT_HOST="):
            host = line.split("=", 1)[1].strip()
except OSError:
    pass
print("backend=connect")
print("connect_host=" + host)
print("connect=" + ("ok" if present and host else "unconfigured"))
print("token_connect=" + ("present" if present else "missing"))
"""

INVENTORY = """version: 1
hosts:
  alpha:
    tailnet_name: alpha
    site: dijon
    kind: chezmoi-linux
    critical: false
    ssh_user: pi
  bravo:
    tailnet_name: bravo
    site: dijon
    kind: chezmoi-macos
    critical: false
  charlie:
    tailnet_name: charlie
    site: nice
    kind: chezmoi-linux
    critical: false
    tags: [excluded]
  delta:
    tailnet_name: delta
    site: nice
    kind: windows
    critical: false
  echo:
    tailnet_name: echo
    site: nice
    kind: homeassistant
    critical: false
  foxtrot:
    tailnet_name: foxtrot
    site: nice
    kind: omv
    critical: false
"""


def write_exec(path, text):
    Path(path).write_text(text)
    os.chmod(str(path), os.stat(str(path)).st_mode | stat.S_IXUSR)


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        bindir = self.root / "bin"
        bindir.mkdir()
        write_exec(bindir / "op", FAKE_OP)
        write_exec(bindir / "ssh", FAKE_SSH)
        write_exec(bindir / "chezmoi", FAKE_CHEZMOI)
        (self.root / "fleet.yml").write_text(INVENTORY)
        self.bindir = bindir

    def home(self, host):
        return self.root / host / "home"

    def install_remote(self, host, token=False, toml=None):
        home = self.home(host)
        (home / ".local/bin").mkdir(parents=True, exist_ok=True)
        write_exec(home / ".local/bin/secret-read", FAKE_SECRET_READ)
        if token:
            (home / ".config/secret-read").mkdir(parents=True, exist_ok=True)
            (home / ".config/secret-read/connect-token").write_text(TOKEN)
        if toml is not None:
            (home / ".config/chezmoi").mkdir(parents=True, exist_ok=True)
            (home / ".config/chezmoi/chezmoi.toml").write_text(toml)

    def toml(self, host):
        return (self.home(host) / ".config/chezmoi/chezmoi.toml").read_text()

    def run_cmd(self, *args, env=None):
        full = dict(os.environ)
        full.update(
            PATH="%s:%s" % (self.bindir, full["PATH"]),
            FAKE_ROOT=str(self.root),
            FLEET_YML=str(self.root / "fleet.yml"),
            PYTHONDONTWRITEBYTECODE="1",
        )
        for key in ("CONNECT_SERVER", "CONNECT_URL"):
            full.pop(key, None)
        full.update(env or {})
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args), env=full,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
        )
        return proc

    def enroll(self, *hosts, extra=(), env=None):
        return self.run_cmd("--server", "box", "--url", URL, *(list(extra) + list(hosts)), env=env)

    def argv_log(self):
        path = self.root / "argv.log"
        return path.read_text() if path.exists() else ""

    def created(self):
        path = self.root / "created.log"
        return path.read_text() if path.exists() else ""


class EnrollTests(Case):
    def assert_no_leak(self, proc):
        for text in (self.argv_log(), proc.stdout, proc.stderr):
            self.assertNotIn(TOKEN, text)

    def test_already_enrolled_creates_no_token(self):
        self.install_remote("alpha", token=True, toml='[data]\nop_connect_host = "%s"\n' % URL)
        (self.home("alpha") / ".config/secret-read").mkdir(parents=True, exist_ok=True)
        (self.home("alpha") / ".config/secret-read/config").write_text("OP_CONNECT_HOST=%s\n" % URL)
        proc = self.enroll("alpha")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("alpha: already enrolled", proc.stdout)
        self.assertEqual(self.created(), "")
        self.assertNotIn("connect token create", self.argv_log())

    def test_full_enrollment_pipes_token_via_stdin(self):
        self.install_remote("alpha", toml="[other]\nx = 1\n")
        proc = self.enroll("alpha")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("alpha: enrolled", proc.stdout)
        self.assertEqual((self.home("alpha") / ".config/secret-read/connect-token").read_text(), TOKEN)
        self.assert_no_leak(proc)
        self.assertIn('op_connect_host = "%s"' % URL, self.toml("alpha"))
        self.assertIn("--vault Infra,r", self.argv_log())
        self.assertIn("ssh -o BatchMode=yes -o ConnectTimeout=10 pi@alpha", self.argv_log())

    def test_token_present_but_connect_not_ok_only_fixes_url(self):
        self.install_remote("alpha", token=True, toml='[data]\nname = "x"\n')
        proc = self.enroll("alpha")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("alpha: url fixed", proc.stdout)
        self.assertEqual(self.created(), "")

    def test_bad_urls_refused(self):
        for url in ("https://100.64.0.5:8443", "http://box.example-net.ts.net", "https://example.com"):
            proc = self.run_cmd("--server", "box", "--url", url, "alpha")
            self.assertEqual(proc.returncode, 2, url)
            self.assertIn("invalid --url", proc.stderr)
        self.assertEqual(self.created(), "")

    def test_missing_server_and_url(self):
        self.assertEqual(self.run_cmd("--url", URL, "alpha").returncode, 2)
        self.assertEqual(self.run_cmd("--server", "box", "alpha").returncode, 2)

    def test_env_settings(self):
        self.install_remote("alpha")
        proc = self.run_cmd("alpha", env={"CONNECT_SERVER": "box", "CONNECT_URL": URL})
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_dry_run_touches_nothing(self):
        self.install_remote("alpha")
        proc = self.enroll("alpha", extra=("--dry-run",))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("dry run", proc.stdout)
        self.assertEqual(self.argv_log(), "")
        self.assertFalse((self.home("alpha") / ".config").exists())

    def test_signed_out_exits_2_with_command(self):
        self.install_remote("alpha")
        (self.root / "signed-out").write_text("")
        proc = self.enroll("alpha")
        self.assertEqual(proc.returncode, 2)
        self.assertIn("op signin", proc.stderr)
        self.assertEqual(self.created(), "")

    def test_failure_after_creation_mentions_revoke(self):
        self.install_remote("alpha")
        proc = self.enroll("alpha", env={"FAKE_FAIL_INSTALL": "alpha"})
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FAILED (install token)", proc.stdout)
        self.assertIn("revoke it in 1Password", proc.stdout)
        self.assert_no_leak(proc)

    def test_token_create_failure(self):
        self.install_remote("alpha")
        proc = self.enroll("alpha", env={"FAKE_OP_FAIL": "1"})
        self.assertEqual(proc.returncode, 1)
        self.assertIn("FAILED (token create)", proc.stdout)
        self.assertNotIn("revoke", proc.stdout)
        self.assertFalse((self.home("alpha") / ".config/secret-read/connect-token").exists())

    def test_unreachable_host_failed_and_others_continue(self):
        self.install_remote("alpha")
        (self.root / "bravo").mkdir()
        (self.root / "bravo/down").write_text("")
        proc = self.enroll("bravo", "alpha")
        self.assertEqual(proc.returncode, 1)
        self.assertIn("bravo: FAILED (offline or unreachable)", proc.stdout)
        self.assertIn("alpha: enrolled", proc.stdout)

    def test_refused_key_is_named(self):
        (self.root / "bravo").mkdir()
        (self.root / "bravo/denied").write_text("")
        proc = self.enroll("bravo")
        self.assertIn("bravo: FAILED (ssh key refused)", proc.stdout)

    def test_unknown_host_key_is_named(self):
        (self.root / "bravo").mkdir()
        (self.root / "bravo/unknownkey").write_text("")
        proc = self.enroll("bravo")
        self.assertIn("bravo: FAILED (host key unknown: ssh bravo once to accept it)", proc.stdout)

    def test_too_many_keys_offered_is_named(self):
        (self.root / "bravo").mkdir()
        (self.root / "bravo/toomany").write_text("")
        proc = self.enroll("bravo")
        self.assertIn(
            "bravo: FAILED (ssh key refused (too many keys offered: set IdentitiesOnly))",
            proc.stdout,
        )

    def test_missing_secret_read_is_named(self):
        (self.root / "bravo").mkdir()
        proc = self.enroll("bravo")
        self.assertIn("bravo: FAILED (secret-read missing or broken; run chezmoi update there)", proc.stdout)

    def test_all_filters_windows_appliances_excluded(self):
        self.install_remote("alpha")
        self.install_remote("bravo")
        self.install_remote("foxtrot")
        proc = self.enroll(extra=("--all",))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("alpha: enrolled", proc.stdout)
        self.assertIn("bravo: enrolled", proc.stdout)
        self.assertIn("charlie: skipped (excluded)", proc.stdout)
        self.assertIn("delta: skipped (unsupported)", proc.stdout)
        self.assertIn("echo: skipped (unsupported)", proc.stdout)
        self.assertIn("foxtrot: enrolled", proc.stdout)
        self.assertEqual(self.created().count("created"), 3)
        self.assert_no_leak(proc)


class RemoteEditTests(unittest.TestCase):
    """The shipped remote snippet, run locally against a temp HOME."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        src = SCRIPT.read_text()
        start = src.index("REMOTE_EDIT = r'''") + len("REMOTE_EDIT = r'''")
        self.snippet = src[start:src.index("'''", start)]

    def edit(self, url=URL, force="0"):
        env = dict(os.environ, HOME=str(self.home))
        proc = subprocess.run([sys.executable, "-c", self.snippet, url, force], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    @property
    def path(self):
        return self.home / ".config/chezmoi/chezmoi.toml"

    def put(self, text):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(text)

    def test_creates_file_and_is_idempotent(self):
        self.assertEqual(self.edit(), "updated")
        self.assertEqual(self.edit(), "unchanged")
        self.assertEqual(self.path.read_text().count("op_connect_host"), 1)

    def test_inserts_under_existing_data_with_backup(self):
        self.put('[git]\nautoCommit = true\n\n[data]\nname = "x"\n\n[edit]\ncommand = "vi"\n')
        self.assertEqual(self.edit(), "updated")
        text = self.path.read_text()
        self.assertLess(text.index("[data]"), text.index("op_connect_host"))
        self.assertLess(text.index("op_connect_host"), text.index("[edit]"))
        self.assertEqual(len(list(self.path.parent.glob("chezmoi.toml.bak-enroll-*"))), 1)
        self.assertEqual(self.edit(), "unchanged")

    def test_existing_value_kept_unless_forced(self):
        other = "https://other.example-net.ts.net"
        self.put('[data]\nop_connect_host = "%s"\n' % other)
        self.assertEqual(self.edit(), "unchanged")
        self.assertIn(other, self.path.read_text())
        self.assertEqual(self.edit(force="1"), "updated")
        self.assertEqual(self.path.read_text().count("op_connect_host"), 1)
        self.assertIn(URL, self.path.read_text())

    def test_empty_value_is_replaced_in_place(self):
        self.put('[data]\nop_connect_host = ""\nname = "x"\n')
        self.assertEqual(self.edit(), "updated")
        text = self.path.read_text()
        self.assertEqual(text.count("op_connect_host"), 1)
        self.assertIn('name = "x"', text)

    def test_key_in_other_section_is_not_data(self):
        self.put('[other]\nop_connect_host = "x"\n')
        self.assertEqual(self.edit(), "updated")
        self.assertIn("[data]", self.path.read_text())


if __name__ == "__main__":
    unittest.main(verbosity=1)
