#!/usr/bin/env python3
"""livesync-update: pinned build, lockfile install, atomic switch, rollback, push/activate, node chain.

Every external command is a fake binary in a sandbox PATH that logs argv (and stdin);
nothing here needs the network, a real LiveSync build, CouchDB or systemd.
Python 3.9 compatible.
"""

import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_livesync-update"
TEXT = SCRIPT.read_text()
UPDATE = (ROOT / "dot_local/bin/executable_agents-update").read_text()
SHARE_SRC = ROOT / "dot_local/share/livesync-cli"
VALIDATE = (ROOT / ".github/workflows/validate.yml").read_text()

COMMIT = "43cc575f90106cc301e2a3264356bef7b531311c"
TAG = "1.0.53-cli"
REL = TAG + "-" + COMMIT[:12]
PKG = '{"name": "self-hosted-livesync-cli", "version": "1.0.53"}\n'
PKG_SHA = hashlib.sha256(PKG.encode()).hexdigest()

SYSTEM_TOOLS = ("bash sh env cat grep sed awk date mkdir rm cp mv ln ls touch tr sort head tail cut wc "
                "sleep dirname basename mktemp python3 kill chmod cmp readlink tar install sha256sum "
                "rmdir tee uniq expr true false test find gzip").split()

FAKES = {
    "git": r"""#!/bin/bash
echo "git $*" >> "$CALLS"
case "$*" in
  *ls-remote*) printf 'x\trefs/tags/%s\n' ${FAKE_LATEST:-1.0.53-cli} 1.0.9-cli 1.0.54-rc1-cli 1.0.99 ;;
  *"rev-parse HEAD"*) echo "${FAKE_HEAD:-43cc575f90106cc301e2a3264356bef7b531311c}" ;;
  clone*) dest="${@: -1}"; mkdir -p "$dest/.git" "$dest/src/apps/cli"; cp "$ASSETS/upstream-package.json" "$dest/src/apps/cli/package.json" ;;
esac
""",
    "npm": r"""#!/bin/bash
echo "npm $*" >> "$CALLS"
[ -n "${FAKE_NPM_MSG:-}" ] && echo "$FAKE_NPM_MSG" >&2
[ -n "${FAKE_NPM_FAIL:-}" ] && case "$*" in *"$FAKE_NPM_FAIL"*) exit 1 ;; esac
case "$*" in
  "run build"*) sleep "${FAKE_BUILD_SLEEP:-0}"; mkdir -p src/apps/cli/dist; echo js > src/apps/cli/dist/index.cjs ;;
  *"--prefix "*) p="$*"; p="${p##*--prefix }"; mkdir -p "$p/node_modules/leveldown" ;;
  *"--package-lock-only"*) echo '{"lockfileVersion": 3}' > package-lock.json ;;
esac
""",
    "node": r"""#!/bin/bash
[ "$1" = "--version" ] && { echo "v${FAKE_NODE_VERSION:-22.22.1}"; exit 0; }
echo "node $*" >> "$CALLS"
[ -n "${FAKE_NODE_SLEEP:-}" ] && sleep "$FAKE_NODE_SLEEP"
[ -n "${FAKE_NODE_FAIL:-}" ] && case "$*" in *"$FAKE_NODE_FAIL"*) exit 1 ;; esac
exit 0
""",
    "uname": r"""#!/bin/sh
case "$1" in -s) echo "${FAKE_OS:-Linux}" ;; -m) echo "${FAKE_ARCH:-x86_64}" ;; *) echo Linux ;; esac
""",
    "hostname": "#!/bin/sh\necho testhost\n",
    "id": "#!/bin/sh\necho 1000\n",
}
OPTIONAL_FAKES = {
    "agent-alert": '#!/bin/sh\necho "agent-alert $*" >> "$CALLS"\n',
    "systemctl": r"""#!/bin/bash
echo "systemctl $*" >> "$CALLS"
case "$*" in
  *list-units*) printf '%b' "${FAKE_UNITS:-}" ;;
  *is-active*) [ -n "${FAKE_INACTIVE:-}" ] && case "$*" in *"$FAKE_INACTIVE"*) exit 3 ;; esac ;;
esac
exit 0
""",
    "nice": '#!/bin/sh\necho "nice $*" >> "$CALLS"\nshift 2\nexec "$@"\n',
    "ionice": '#!/bin/sh\necho "ionice $*" >> "$CALLS"\nshift 2\nexec "$@"\n',
    "ssh": '#!/bin/sh\necho "ssh $*" >> "$CALLS"\n',
    "rsync": r"""#!/bin/bash
echo "rsync $*" >> "$CALLS"
e=""; prev=""; last=""
for a in "$@"; do
  [ "$prev" = "-e" ] && e="$a"
  prev="$a"; src="$last"; last="$a"
done
host="${last%%:*}"
[ "$host" = "${FAKE_RSYNC_FAIL_HOST:-none}" ] && { echo "rsync error: connection unexpectedly closed (https://u:TEST-pw@h/x)" >&2; exit 1; }
case "$last" in *.ready) cp "$src" "$ASSETS/last.ready" ;; esac
sh -c "$e $host rsync --server -logDtpre.iLsfxC . dest"
""",
    "sudo": r"""#!/bin/bash
echo "sudo $*" >> "$CALLS"
[ -n "${FAKE_SUDO_FAIL:-}" ] && exit 1
shift
exec "$@"
""",
    "sysctl": '#!/bin/sh\necho "sysctl $*" >> "$CALLS"\necho "${FAKE_MEMSIZE:-8589934592}"\n',
    "curl": r"""#!/bin/bash
out=""; url=""
while [ $# -gt 0 ]; do
  case "$1" in -o) out="$2"; shift ;; -w) shift ;; -fsSL) ;; *) url="$1" ;; esac
  shift
done
echo "curl $url" >> "$CALLS"
if [ "$out" = /dev/null ]; then printf 'https://github.com/jdx/mise/releases/tag/v2026.1.1'; exit 0; fi
cp "$ASSETS/${url##*/}" "$out"
""",
    "mise": r"""#!/bin/bash
echo "mise $*" >> "$CALLS"
case "$1" in where) echo "$MISEROOT" ;; esac
exit 0
""",
}


class Box:
    """A sandbox: temporary HOME, PATH made only of symlinked system tools plus fakes."""

    def __init__(self, tmp, node=True, fakes=(), pin_extra=""):
        self.root = Path(tmp)
        self.home = self.root / "home"
        self.tools = self.root / "tools"
        self.assets = self.root / "assets"
        self.stash = self.root / "stash"
        self.calls = self.root / "calls"
        for d in (self.home, self.tools, self.assets, self.stash, self.root / "tmp"):
            d.mkdir(parents=True, exist_ok=True)
        self.calls.write_text("")
        for name in SYSTEM_TOOLS:
            found = shutil.which(name)
            if found:
                os.symlink(found, self.tools / name)
        for name, body in FAKES.items():
            if name == "node" and not node:
                self.write_exe(self.stash / "node", body)
            else:
                self.write_exe(self.tools / name, body)
        for name in fakes:
            self.write_exe(self.tools / name, OPTIONAL_FAKES[name])
        self.share = self.home / ".local/share/livesync-cli"
        (self.share / "runtime").mkdir(parents=True)
        (self.share / "runtime/package.json").write_text(PKG)
        (self.share / "runtime/package-lock.json").write_text('{"lockfileVersion": 3}\n')
        for unit in ("livesync-incoming.path", "livesync-incoming.service"):
            shutil.copy(SHARE_SRC / unit, self.share / unit)
        self.write_pin(TAG, COMMIT, pin_extra)
        (self.assets / "upstream-package.json").write_text(PKG)
        (self.assets / "package.json").write_text(PKG)
        (self.root / "meminfo").write_text("MemTotal:       8000000 kB\n")
        self.lib = self.home / ".local/lib/livesync-cli"
        self.state = self.home / ".local/state/livesync-cli"
        self.incoming = self.share / "incoming"
        self.miseroot = self.root / "miseroot"
        (self.miseroot / "bin").mkdir(parents=True)
        shutil.copy(self.stash / "node" if not node else self.tools / "node", self.miseroot / "bin/node")

    @staticmethod
    def write_exe(path, body):
        path.write_text(body)
        path.chmod(0o755)

    def write_pin(self, tag, commit, extra=""):
        (self.share / "pin.env").write_text(
            "LIVESYNC_REPO=https://github.com/vrtmrz/obsidian-livesync\n"
            "LIVESYNC_TAG=%s\nLIVESYNC_COMMIT=%s\nLIVESYNC_RUNTIME_PKG_SHA256=%s\nNODE_MIN=22.22.0\n%s"
            % (tag, commit, PKG_SHA, extra))

    def env(self, **extra):
        e = {"HOME": str(self.home), "PATH": str(self.tools), "TMPDIR": str(self.root / "tmp"),
             "LIVESYNC_MEMINFO": str(self.root / "meminfo"), "LIVESYNC_SHARE": str(self.share),
             "CALLS": str(self.calls), "ASSETS": str(self.assets), "MISEROOT": str(self.miseroot),
             "LIVESYNC_RESTART_WAIT": "0", "LIVESYNC_LOCK_WAIT": "2"}
        e.update(extra)
        return e

    def run(self, *args, **extra):
        return subprocess.run(["bash", str(SCRIPT), *args], env=self.env(**extra),
                              capture_output=True, text=True, check=False)

    def popen(self, *args, **extra):
        return subprocess.Popen(["bash", str(SCRIPT), *args], env=self.env(**extra),
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def log(self):
        return self.calls.read_text()

    def make_release(self, rel, commit=COMMIT):
        d = self.lib / "releases" / rel
        (d / "dist").mkdir(parents=True)
        (d / "dist/index.cjs").write_text("js")
        (d / "COMMIT").write_text(commit + "\n")
        (d / "node-path").write_text(str(self.tools / "node") + "\n")
        return d

    def link(self, name, rel):
        os.symlink("releases/" + rel, self.lib / name)

    def current(self):
        p = self.lib / "current"
        return os.readlink(p).split("/")[-1] if p.is_symlink() else None

    def previous(self):
        p = self.lib / "previous"
        return os.readlink(p).split("/")[-1] if p.is_symlink() else None

    def add_incoming(self, rel=REL, commit=COMMIT, os_="Linux", arch="x86_64", nmaj="22", ready_extra="",
                     push_commit=None):
        push = self.incoming / (rel + ".push")
        (push / "dist").mkdir(parents=True)
        (push / "dist/index.cjs").write_text("js")
        (push / "COMMIT").write_text((push_commit or commit) + "\n")
        (push / "node-path").write_text("/builder/node\n")
        self.incoming.mkdir(exist_ok=True)
        (self.incoming / (rel + ".ready")).write_text(
            "RELEASE=%s\nCOMMIT=%s\nOS=%s\nARCH=%s\nNODE_MAJOR=%s\n%s" % (rel, commit, os_, arch, nmaj, ready_extra))
        return push

    def snapshot(self):
        out = []
        for p in sorted(self.home.rglob("*")):
            out.append((str(p.relative_to(self.home)), p.is_symlink(), p.stat().st_mtime_ns if p.exists() else 0))
        return out


class Base(unittest.TestCase):
    def box(self, **kw):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        return Box(tmp.name, **kw)

    def ok(self, r, code=0):
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)


class Static(Base):
    def test_parses(self):
        subprocess.run(["bash", "-n", str(SCRIPT)], check=True)

    def test_no_non_portable_constructs(self):
        bad = [r"declare -A", r"mapfile", r"readarray", r"\$\{[A-Za-z_]+(,,|\^\^)\}", r"&>>", r"\|&",
               r"\[\[ -v", r"mv -T", r"sort -V", r"\bflock\b", r"readlink -f"]
        code = "\n".join(ln for ln in TEXT.splitlines() if not ln.lstrip().startswith("#"))
        for pat in bad:
            self.assertIsNone(re.search(pat, code), pat)
        self.assertNotIn("/proc", code.replace('${LIVESYNC_MEMINFO:-/proc/meminfo}', ""))

    def test_no_fleet_hostnames(self):
        names = "zz-host-1 zz-host-2 zz-host-3 zz-host-4 zz-host-5 zz-host-6 zz-host-7 openbot orcadev zz-host-8 zz-host-9 zz-host-10"
        for n in names.split():
            self.assertNotIn(n, TEXT)

    def test_no_forbidden_push_mechanisms(self):
        for pat in ("--activate-pushed", "--rsync-path", "--copy-dest"):
            self.assertNotIn(pat, TEXT)
        self.assertIn("--activate-incoming", TEXT)
        self.assertNotRegex(TEXT, r'(^|\n)\s*(\.|source) +"?\$INCOMING')

    def test_pin_env_format(self):
        lines = (SHARE_SRC / "pin.env").read_text().splitlines()
        self.assertTrue(lines)
        for ln in lines:
            self.assertRegex(ln, r"^[A-Z0-9_]+=[^ $`]*$")
        d = dict(ln.split("=", 1) for ln in lines)
        self.assertRegex(d["LIVESYNC_COMMIT"], r"^[0-9a-f]{40}$")
        self.assertRegex(d["LIVESYNC_TAG"], r"^[0-9]+\.[0-9]+\.[0-9]+(-patch[0-9]+)?-cli$")
        self.assertRegex(d["NODE_MIN"], r"^22\.(2[2-9]|[3-9][0-9])\.[0-9]+$")

    @unittest.skipUnless((SHARE_SRC / "runtime/package.json").exists(),
                         "BLOCKED: upstream package.json not fetched (no network access to the upstream repo)")
    def test_runtime_package_matches_pin(self):
        pin = dict(ln.split("=", 1) for ln in (SHARE_SRC / "pin.env").read_text().splitlines())
        got = hashlib.sha256((SHARE_SRC / "runtime/package.json").read_bytes()).hexdigest()
        self.assertEqual(got, pin["LIVESYNC_RUNTIME_PKG_SHA256"])

    @unittest.skipUnless((SHARE_SRC / "runtime/package-lock.json").exists(),
                         "BLOCKED: package-lock.json not generated (no network access)")
    def test_runtime_lock_is_valid_and_pinned(self):
        lock = json.loads((SHARE_SRC / "runtime/package-lock.json").read_text())
        self.assertGreaterEqual(lock["lockfileVersion"], 3)
        for name, ent in lock["packages"].items():
            if name == "":
                continue
            self.assertTrue(ent["resolved"].startswith("https://registry.npmjs.org/"), name)
            self.assertTrue(ent["integrity"].startswith("sha512-"), name)

    def test_receiver_units(self):
        path = (SHARE_SRC / "livesync-incoming.path").read_text()
        svc = (SHARE_SRC / "livesync-incoming.service").read_text()
        self.assertIn("PathExistsGlob=%h/.local/share/livesync-cli/incoming/*.ready", path)
        self.assertIn("ExecStart=%h/.local/bin/livesync-update --activate-incoming", svc)
        self.assertIn("Nice=19", svc)
        self.assertIn("IOSchedulingClass=idle", svc)
        self.assertIn("Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin", svc)
        self.assertIn("TimeoutStartSec=30min", svc)

    def test_agents_update_installs_and_runs_both_hooks(self):
        self.assertIn("for hook in obsidian-update livesync-update; do", UPDATE)
        self.assertIn('SYSTEM_BIN="${AGENTS_UPDATE_SYSTEM_BIN:-/usr/local/bin}"', UPDATE)
        self.assertIn('post+="ExecStopPost=-${SYSTEM_BIN}/${hook}"', UPDATE)

    def test_hooks_get_a_stop_timeout(self):  # ExecStopPost runs under TimeoutStopSec
        self.assertIn("TimeoutStopSec=30min", UPDATE)

    def test_obsidian_dropin_removed_only_when_replaced(self):
        self.assertIn('if [[ "$post" == *"${SYSTEM_BIN}/obsidian-update"* ]]; then', UPDATE)

    def test_ci_runs_this_file(self):
        self.assertIn("python3 scripts/test_livesync_update.py", VALIDATE)

    def test_help_header_documents_pin_layout_codes(self):
        r = subprocess.run(["bash", str(SCRIPT), "--help"], capture_output=True, text=True,
                           env={"HOME": "/nonexistent", "PATH": os.environ["PATH"]})
        self.assertEqual(r.returncode, 0)
        for word in ("pin.env", "releases/<release>", "Exit codes", "LIVESYNC_BUILD", "--activate-incoming"):
            self.assertIn(word, r.stdout)


class Guards(Base):
    def test_unknown_option(self):
        self.ok(self.box().run("--bogus"), 2)

    def test_no_payload_without_install_does_nothing(self):
        b = self.box(fakes=("agent-alert",))
        r = b.run()
        self.ok(r)
        self.assertIn("nothing installed", r.stdout)
        self.assertEqual(b.log(), "")  # no git, no npm, no network
        self.assertFalse(b.lib.exists())

    def test_low_ram_builds_nothing(self):  # Pi Zero 2 W: 512 MiB
        b = self.box()
        (b.root / "meminfo").write_text("MemTotal: 500000 kB\n")
        self.ok(b.run())
        r = b.run("--install")
        self.ok(r, 1)
        self.assertIn("LIVESYNC_BUILD=0", r.stderr)
        self.assertNotIn("git", b.log())

    def test_low_ram_still_accepts_incoming(self):
        b = self.box()
        (b.root / "meminfo").write_text("MemTotal: 500000 kB\n")
        b.add_incoming()
        self.ok(b.run("--activate-incoming"))
        self.assertEqual(b.current(), REL)

    def test_unsupported_architecture(self):
        b = self.box()
        self.ok(b.run(FAKE_ARCH="armv7l"))
        self.ok(b.run("--install", FAKE_ARCH="armv7l"), 1)
        self.assertEqual(b.log(), "")

    def test_macos_uses_sysctl_not_proc(self):
        b = self.box(fakes=("sysctl",))
        (b.root / "meminfo").unlink()
        r = b.run("--check", FAKE_OS="Darwin", LIVESYNC_MEMINFO="/nonexistent/proc/meminfo", LIVESYNC_OFFLINE="1")
        self.ok(r)
        self.assertIn("build=yes", r.stdout)
        r = b.run("--check", FAKE_OS="Darwin", FAKE_MEMSIZE="1073741824", LIVESYNC_OFFLINE="1")
        self.assertIn("build=no-hardware", r.stdout)
        self.assertIn("sysctl -n hw.memsize", b.log())

    def test_opt_out_marker(self):
        b = self.box(fakes=("agent-alert",))
        b.state.mkdir(parents=True)
        (b.state / "opt-out").write_text("")
        r = b.run()
        self.ok(r)
        self.assertEqual((r.stdout + r.stderr).strip(), "")
        self.ok(b.run("--install"), 4)
        self.assertEqual(b.log(), "")

    def test_deny_marker_refuses_install_and_activation_and_drops_incoming(self):
        b = self.box()
        (b.home / ".config/livesync-cli").mkdir(parents=True)
        (b.home / ".config/livesync-cli/deny").write_text("")
        self.ok(b.run(), 0)
        self.ok(b.run("--install", FAKE_ARCH="x86_64"), 4)
        push = b.add_incoming()
        self.ok(b.run("--activate-incoming"), 4)
        self.assertFalse(push.exists())
        self.assertFalse((b.incoming / (REL + ".ready")).exists())

    def test_invalid_push_target_is_a_usage_error(self):
        self.ok(self.box().run("--install", LIVESYNC_PUSH_TO="ok-host bad;host"), 2)


class HostArgs(Base):
    def test_push_target_starting_with_a_dash_is_refused(self):
        b = self.box(fakes=("rsync", "ssh"))
        r = b.run("--install", LIVESYNC_PUSH_TO="-oProxyCommand=touch")
        self.ok(r, 2)
        self.assertEqual(b.log(), "")
        self.ok(b.run("--install", LIVESYNC_PUSH_TO="user@host-1.example"), 0)


class Check(Base):
    def test_check_lines_and_no_writes(self):
        b = self.box()
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        before = b.snapshot()
        r = b.run("--check", FAKE_LATEST="1.0.99-cli", LIVESYNC_PUSH_TO="h1 h2")
        self.ok(r)
        lines = dict(ln.split("=", 1) for ln in r.stdout.splitlines())
        self.assertEqual(lines["pinned"], REL)
        self.assertEqual(lines["installed"], "1.0.52-cli-aaaaaaaaaaaa")
        self.assertEqual(lines["previous"], "none")
        self.assertTrue(lines["node"].startswith(str(b.tools / "node")))
        self.assertEqual(lines["build"], "yes")
        self.assertEqual(lines["push_to"], "h1 h2")
        self.assertEqual(lines["upstream_latest"], "1.0.99-cli")
        self.assertEqual(before, b.snapshot())

    def test_check_offline_and_receiver(self):
        b = self.box()
        r = b.run("--check", LIVESYNC_OFFLINE="1", LIVESYNC_BUILD="0")
        self.assertIn("upstream_latest=unknown", r.stdout)
        self.assertIn("build=no-receiver", r.stdout)
        self.assertNotIn("ls-remote", b.log())

    def test_refresh_lock_dry_run_writes_and_fetches_nothing(self):
        b = self.box(fakes=("curl",))
        before = b.snapshot()
        pin = (b.share / "pin.env").read_text()
        r = b.run("--refresh-lock", "--dry-run")
        self.ok(r)
        self.assertIn("dry-run", r.stdout)
        self.assertEqual(before, b.snapshot())
        self.assertEqual((b.share / "pin.env").read_text(), pin)
        self.assertEqual(b.log(), "")

    def test_check_offline_does_not_query_package_managers(self):
        b = self.box()
        b.write_exe(b.tools / "dnf", '#!/bin/sh\necho "dnf $*" >> "$CALLS"\n')
        self.ok(b.run("--check", LIVESYNC_OFFLINE="1"))
        self.assertNotIn("dnf", b.log())
        self.ok(b.run("--check"))
        self.assertIn("dnf info nodejs", b.log())

    def test_dry_run_writes_nothing(self):
        b = self.box()
        before = b.snapshot()
        r = b.run("--install", "--dry-run", LIVESYNC_PUSH_TO="h1")
        self.ok(r)
        self.assertIn("would build", r.stdout)
        self.assertEqual(before, b.snapshot())
        self.assertEqual(b.log(), "")


class Build(Base):
    def test_builds_only_the_pinned_version(self):
        b = self.box()
        r = b.run("--install", FAKE_LATEST="1.0.99-cli")
        self.ok(r)
        log = b.log()
        self.assertIn("clone --depth 1 --branch 1.0.53-cli", log)
        self.assertNotIn("1.0.99", log)
        self.assertNotIn("ls-remote", log)
        self.assertEqual(b.current(), REL)

    def test_runtime_deps_from_our_lockfile(self):
        b = self.box()
        self.ok(b.run("--install"))
        npm = [ln for ln in b.log().splitlines() if ln.startswith("npm ")]
        self.assertTrue(any(ln.startswith("npm ci --no-audit") for ln in npm), npm)  # root
        self.assertTrue(any("run build -w self-hosted-livesync-cli" in ln for ln in npm), npm)
        self.assertTrue(any("ci --omit=dev" in ln and "--prefix" in ln for ln in npm), npm)
        self.assertFalse(any(" install" in ln for ln in npm), npm)
        self.assertFalse(any("--ignore-scripts" in ln for ln in npm), npm)
        rel = b.lib / "releases" / REL
        self.assertEqual((rel / "package-lock.json").read_text(), (b.share / "runtime/package-lock.json").read_text())
        self.assertTrue((rel / "node_modules/leveldown").is_dir())
        self.assertTrue((rel / "dist/index.cjs").is_file())
        self.assertEqual((rel / "COMMIT").read_text().strip(), COMMIT)
        self.assertEqual((rel / "node-path").read_text().strip(), str(b.tools / "node"))
        self.assertFalse([p for p in (b.lib / "releases").iterdir() if p.name.startswith(".staging")])

    def test_commit_mismatch_is_refused(self):
        b = self.box(fakes=("agent-alert",))
        r = b.run("--install", FAKE_HEAD="0" * 40)
        self.ok(r, 4)
        self.assertIsNone(b.current())
        self.assertNotIn("npm", b.log())
        self.assertFalse((b.lib / "releases" / REL).exists())

    def test_package_json_hash_mismatch_is_refused(self):
        b = self.box()
        (b.assets / "upstream-package.json").write_text(PKG + " ")
        self.ok(b.run("--install"), 4)
        self.assertIsNone(b.current())
        self.assertNotIn("npm ci", b.log())

    def test_missing_or_malformed_runtime_pin_is_refused_before_any_build(self):
        for extra_sha in ("", "LIVESYNC_RUNTIME_PKG_SHA256=\n", "LIVESYNC_RUNTIME_PKG_SHA256=ABC\n"):
            b = self.box()
            (b.share / "pin.env").write_text(
                "LIVESYNC_REPO=https://github.com/vrtmrz/obsidian-livesync\nLIVESYNC_TAG=%s\n"
                "LIVESYNC_COMMIT=%s\nNODE_MIN=22.22.0\n%s" % (TAG, COMMIT, extra_sha))
            (b.assets / "upstream-package.json").unlink()  # empty upstream hash == empty pin
            r = b.run("--install")
            self.ok(r, 4)
            self.assertIn("LIVESYNC_RUNTIME_PKG_SHA256", r.stderr)
            self.assertNotIn("npm", b.log())
            self.assertIsNone(b.current())
            self.assertFalse((b.lib / "releases").exists() and any((b.lib / "releases").iterdir()))

    def test_missing_pin_hash_does_not_break_check_or_no_payload(self):
        b = self.box()
        (b.share / "pin.env").write_text(
            "LIVESYNC_REPO=https://github.com/vrtmrz/obsidian-livesync\nLIVESYNC_TAG=%s\n"
            "LIVESYNC_COMMIT=%s\nNODE_MIN=22.22.0\n" % (TAG, COMMIT))
        self.ok(b.run("--check", LIVESYNC_OFFLINE="1"))
        self.ok(b.run())

    def test_tampered_runtime_package_json_is_refused_before_staging(self):
        b = self.box()
        (b.share / "runtime/package.json").write_text(PKG + " ")
        self.ok(b.run("--install"), 4)
        self.assertIsNone(b.current())
        self.assertNotIn("--prefix", b.log())
        self.assertFalse([p for p in (b.lib / "releases").iterdir()])

    def test_reused_release_gets_the_local_node_path_before_startup_test(self):
        b = self.box()
        d = b.make_release(REL)
        (d / "node-path").write_text("/builder/elsewhere/node\n")
        self.ok(b.run("--install"))
        self.assertEqual((d / "node-path").read_text().strip(), str(b.tools / "node"))

    def test_startup_test_runs_help_then_ls_on_a_temp_db(self):
        b = self.box()
        self.ok(b.run("--install"))
        nodes = [ln for ln in b.log().splitlines() if ln.startswith("node ")]
        self.assertEqual(len(nodes), 2, nodes)
        self.assertTrue(nodes[0].endswith("dist/index.cjs --help"))
        self.assertRegex(nodes[1], r"dist/index\.cjs \S+ ls$")

    def test_failed_startup_test_keeps_active_version_and_alerts(self):
        b = self.box(fakes=("agent-alert",))
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        r = b.run("--install", FAKE_NODE_FAIL=" ls")
        self.ok(r, 1)
        self.assertEqual(b.current(), "1.0.52-cli-aaaaaaaaaaaa")
        self.assertFalse((b.lib / "releases" / REL).exists())
        self.assertFalse([p for p in (b.lib / "releases").iterdir() if p.name.startswith(".staging")])
        self.assertIn("agent-alert --category livesync --title livesync-update testhost --priority high", b.log())

    def test_hanging_startup_test_times_out_and_fails_the_update(self):
        b = self.box(fakes=("agent-alert",))
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        t0 = time.time()
        r = b.run("--install", FAKE_NODE_SLEEP="30", LIVESYNC_STARTUP_TIMEOUT="1")
        self.assertLess(time.time() - t0, 20)
        self.ok(r, 1)
        self.assertEqual(b.current(), "1.0.52-cli-aaaaaaaaaaaa")
        self.assertFalse((b.lib / "releases" / REL).exists())
        self.assertFalse([p for p in (b.lib / "releases").iterdir() if p.name.startswith(".staging")])
        self.assertIn("agent-alert", b.log())

    def test_failed_build_keeps_active_version(self):
        b = self.box()
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        self.ok(b.run("--install", FAKE_NPM_FAIL="run build"), 1)
        self.assertEqual(b.current(), "1.0.52-cli-aaaaaaaaaaaa")

    def test_up_to_date_does_nothing(self):
        b = self.box()
        self.ok(b.run("--install"))
        b.calls.write_text("")
        r = b.run()
        self.ok(r)
        self.assertIn("up to date", r.stdout)
        self.assertEqual(b.log(), "")
        self.ok(b.run("--force"))
        self.assertIn("npm run build", b.log())

    def test_existing_release_with_good_commit_is_switched_without_rebuild(self):
        b = self.box()
        b.make_release(REL)
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        self.ok(b.run())
        self.assertEqual(b.current(), REL)
        self.assertEqual(b.previous(), "1.0.52-cli-aaaaaaaaaaaa")
        log = b.log()
        self.assertNotIn("git", log)
        self.assertNotIn("npm", log)
        self.assertIn("dist/index.cjs --help", log)  # still startup-tested

    def test_two_bumps_keep_previous_and_prune_the_rest(self):
        b = self.box()
        b.make_release("1.0.50-cli-cccccccccccc")
        b.link("current", "1.0.50-cli-cccccccccccc")
        self.ok(b.run())
        self.assertEqual((b.current(), b.previous()), (REL, "1.0.50-cli-cccccccccccc"))
        b.write_pin("1.0.54-cli", "1" * 40)
        self.ok(b.run(FAKE_HEAD="1" * 40))
        self.assertEqual(b.current(), "1.0.54-cli-" + "1" * 12)
        self.assertEqual(b.previous(), REL)
        self.assertTrue((b.lib / "releases" / REL).is_dir())
        names = sorted(p.name for p in (b.lib / "releases").iterdir())
        self.assertEqual(names, sorted([REL, "1.0.54-cli-" + "1" * 12]))
        self.assertEqual([p.name for p in (b.lib / "src").iterdir()], ["1.0.54-cli"])

    def test_cleanup_spares_an_in_flight_push(self):
        b = self.box()
        push = b.lib / "releases" / "1.0.53-cli-43cc575f9010.push"
        push.mkdir(parents=True)
        (push / "x").write_text("x")
        self.ok(b.run("--install"))
        self.assertTrue((push / "x").exists())

    def test_heavy_commands_run_at_low_priority(self):
        b = self.box(fakes=("nice", "ionice"))
        self.ok(b.run("--install"))
        lines = b.log().splitlines()
        first_ci = next(i for i, ln in enumerate(lines) if ln.startswith("npm ci"))
        self.assertTrue(any(ln.startswith("nice -n 19") for ln in lines[:first_ci]))
        self.assertTrue(any(ln.startswith("ionice -c 3") for ln in lines[:first_ci]))

    def test_macos_has_nice_without_ionice(self):
        b = self.box(fakes=("nice", "sysctl"))
        self.ok(b.run("--install", FAKE_OS="Darwin", FAKE_MEMSIZE="8589934592"))
        self.assertIn("nice -n 19", b.log())
        self.assertNotIn("ionice", b.log())

    def test_failed_npm_tail_is_logged_without_credentials(self):
        b = self.box()
        msg = "l1\nl2\nnpm ERR! 404 fetching https://user:TEST-pw@registry.example/x\nnpm ERR! final"
        self.ok(b.run("--install", FAKE_NPM_FAIL="run build", FAKE_NPM_MSG=msg), 1)
        log = (b.state / "update.log").read_text()
        self.assertIn("npm ERR! final", log)
        self.assertIn("404 fetching", log)
        self.assertNotIn("l1", log)  # only the last 3 lines
        self.assertNotIn("TEST-pw", log)

    def test_failed_switch_alerts(self):
        b = self.box(fakes=("agent-alert",))
        (b.lib / "releases").mkdir(parents=True)
        (b.lib / "current").mkdir()
        (b.lib / "current/keep").write_text("x")  # a non-empty directory cannot be replaced by the symlink
        self.ok(b.run("--install"), 1)
        self.assertIn("agent-alert", b.log())
        self.assertFalse([p for p in b.lib.iterdir() if p.name.startswith(".current.")])

    def test_log_has_release_and_no_credentials(self):
        b = self.box()
        self.ok(b.run("--install"))
        log = (b.state / "update.log").read_text()
        self.assertIn(REL, log)
        self.assertNotRegex(log, r"://[^/\s]*:[^/\s]*@")


class Lock(Base):
    def test_busy_lock_exits_3(self):
        b = self.box()
        holder = subprocess.Popen(["sleep", "30"])
        self.addCleanup(holder.kill)
        (b.state / "update.lock").mkdir(parents=True)
        (b.state / "update.lock/pid").write_text(str(holder.pid))
        r = b.run("--install", LIVESYNC_LOCK_WAIT="1")
        self.ok(r, 3)
        self.assertEqual(b.log(), "")

    def test_dead_pid_lock_is_taken_over(self):
        b = self.box()
        dead = subprocess.Popen(["true"])
        dead.wait()
        (b.state / "update.lock").mkdir(parents=True)
        (b.state / "update.lock/pid").write_text(str(dead.pid))
        self.ok(b.run("--install"))
        self.assertFalse((b.state / "update.lock").exists())

    def test_lock_without_pid_is_stale_only_after_60_seconds(self):
        b = self.box()
        lock = b.state / "update.lock"
        lock.mkdir(parents=True)
        self.ok(b.run("--install", LIVESYNC_LOCK_WAIT="1"), 3)  # fresh, pid not written yet
        old = time.time() - 120
        os.utime(lock, (old, old))
        self.ok(b.run("--install"))
        self.assertFalse(lock.exists())
        self.assertEqual([p.name for p in b.state.iterdir() if "stale" in p.name], [])

    def test_two_runs_racing_for_a_dead_lock_build_once(self):
        b = self.box()
        dead = subprocess.Popen(["true"])
        dead.wait()
        (b.state / "update.lock").mkdir(parents=True)
        (b.state / "update.lock/pid").write_text(str(dead.pid))
        ps = [b.popen("--install", FAKE_BUILD_SLEEP="1", LIVESYNC_LOCK_WAIT="30") for _ in range(2)]
        for p in ps:
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, out + err)
        self.assertEqual(b.log().count("npm run build"), 1)

    def test_takeover_moves_the_stale_lock_aside_instead_of_rm_rf_on_the_live_path(self):
        self.assertIn('mv "$LOCK" "$LOCK.stale.$$"', TEXT)

    def test_concurrent_runs_build_once(self):
        b = self.box()
        p1 = b.popen("--install", FAKE_BUILD_SLEEP="1")
        time.sleep(0.3)
        p2 = b.popen("--install", FAKE_BUILD_SLEEP="1", LIVESYNC_LOCK_WAIT="20")
        for p in (p1, p2):
            out, err = p.communicate(timeout=60)
            self.assertEqual(p.returncode, 0, out + err)
        self.assertEqual(b.log().count("npm run build"), 1)


class Restart(Base):
    UNITS = "livesync-mirror@vaultA.service loaded active running x\\nlivesync-mirror@vaultB.service loaded active running y\\n"

    def test_active_instances_restarted_except_opt_out(self):
        b = self.box(fakes=("systemctl",))
        (b.state / "opt-out.d").mkdir(parents=True)
        (b.state / "opt-out.d/vaultB").write_text("")
        self.ok(b.run("--install", FAKE_UNITS=self.UNITS))
        log = b.log()
        self.assertIn("systemctl --user restart livesync-mirror@vaultA.service", log)
        self.assertNotIn("restart livesync-mirror@vaultB.service", log)
        self.assertIn("list-units --state=active --plain --no-legend livesync-mirror@*", log)

    def test_no_instance_no_restart(self):
        b = self.box(fakes=("systemctl",))
        self.ok(b.run("--install"))
        self.assertNotIn(" restart ", b.log())

    def test_inactive_instance_rolls_back(self):
        b = self.box(fakes=("systemctl", "agent-alert"))
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        r = b.run("--install", FAKE_UNITS=self.UNITS, FAKE_INACTIVE="vaultA")
        self.ok(r, 1)
        self.assertEqual(b.current(), "1.0.52-cli-aaaaaaaaaaaa")
        self.assertEqual(b.log().count("restart livesync-mirror@vaultA.service"), 2)
        self.assertIn("agent-alert", b.log())

    def test_force_on_the_current_release_never_removes_the_active_tree(self):
        b = self.box(fakes=("systemctl", "agent-alert"))
        self.ok(b.run("--install"))
        rel = b.lib / "releases" / REL
        (rel / "old-marker").write_text("old")
        # during the rebuild the active tree must stay intact (checked from the fake build)
        probe = b.root / "probe"
        b.write_exe(b.tools / "npm", FAKES["npm"].replace(
            'case "$*" in\n',
            'case "$*" in\n  "run build"*) [ -f "$HOME/.local/lib/livesync-cli/current/dist/index.cjs" ] && echo ok >> "$PROBE" ;;&\n', 1))
        self.ok(b.run("--force", PROBE=str(probe)))
        self.assertEqual(probe.read_text().strip(), "ok")
        self.assertEqual(b.current(), REL)
        self.assertTrue((rel / "dist/index.cjs").is_file())
        self.assertFalse((rel / "old-marker").exists())  # replaced by the new tree
        self.assertEqual([p.name for p in (b.lib / "releases").iterdir()], [REL])

    def test_force_restart_failure_on_current_release_does_not_claim_a_rollback(self):
        b = self.box(fakes=("systemctl", "agent-alert"))
        self.ok(b.run("--install"))
        b.calls.write_text("")
        r = b.run("--force", FAKE_UNITS=self.UNITS, FAKE_INACTIVE="vaultA")
        self.ok(r, 1)
        self.assertEqual(b.current(), REL)
        self.assertTrue((b.lib / "releases" / REL / "dist/index.cjs").is_file())
        self.assertNotIn("rolled back", r.stderr + b.log())
        self.assertIn("unchanged", r.stderr)

    def test_alert_rate_limited_to_one_per_six_hours(self):
        b = self.box(fakes=("agent-alert",))
        self.ok(b.run("--install", FAKE_NPM_FAIL="run build"), 1)
        self.ok(b.run("--install", FAKE_NPM_FAIL="run build"), 1)
        self.assertEqual(b.log().count("agent-alert"), 1)


class Push(Base):
    HOSTS = dict(LIVESYNC_PUSH_TO="recv1")

    def test_push_uses_only_rsync_server_and_writes_ready_last(self):
        b = self.box(fakes=("rsync", "ssh", "nice", "ionice"))
        self.ok(b.run("--install", **self.HOSTS))
        log = b.log().splitlines()
        rs = [ln for ln in log if ln.startswith("rsync ")]
        self.assertEqual(len(rs), 2)
        self.assertIn("--bwlimit=4000", rs[0])
        self.assertIn("-e ssh -o BatchMode=yes -o ConnectTimeout=15", rs[0])
        self.assertTrue(rs[0].endswith("recv1:%s.push/" % REL))
        self.assertTrue(rs[1].endswith("recv1:%s.ready" % REL))
        self.assertTrue(any(ln.startswith("nice -n 19") for ln in log))
        ssh = [ln for ln in log if ln.startswith("ssh ")]
        self.assertEqual(len(ssh), 2)
        for ln in ssh:
            self.assertIn("BatchMode=yes", ln)
            self.assertRegex(ln, r"recv1 rsync --server")
        for pat in ("livesync-update", "--rsync-path", "--copy-dest"):
            self.assertTrue(all(pat not in ln for ln in rs + ssh), pat)
        ready = dict(ln.split("=", 1) for ln in (b.assets / "last.ready").read_text().splitlines())
        self.assertEqual(ready, {"RELEASE": REL, "COMMIT": COMMIT, "OS": "Linux", "ARCH": "x86_64", "NODE_MAJOR": "22"})
        self.assertEqual((b.state / "pushed/recv1").read_text().strip(), REL)

    def test_already_pushed_means_no_rsync_until_forced(self):
        b = self.box(fakes=("rsync", "ssh"))
        self.ok(b.run("--install", **self.HOSTS))
        b.calls.write_text("")
        r = b.run(**self.HOSTS)
        self.ok(r)
        self.assertIn("recv1 already has %s: no transfer" % REL, r.stdout)
        self.assertNotIn("rsync", b.log())
        self.ok(b.run("--force", **self.HOSTS))
        self.assertEqual(sum(1 for ln in b.log().splitlines() if ln.startswith("rsync ")), 2)

    def test_failed_host_is_reported_others_still_pushed(self):
        b = self.box(fakes=("rsync", "ssh", "agent-alert"))
        r = b.run("--install", LIVESYNC_PUSH_TO="bad1 good2", FAKE_RSYNC_FAIL_HOST="bad1")
        self.ok(r, 1)
        self.assertFalse((b.state / "pushed/bad1").exists())
        self.assertTrue((b.state / "pushed/good2").exists())
        self.assertEqual(b.current(), REL)  # local install is kept
        self.assertIn("agent-alert", b.log())

    def test_failed_rsync_tail_is_logged_without_credentials(self):
        b = self.box(fakes=("rsync", "ssh"))
        self.ok(b.run("--install", LIVESYNC_PUSH_TO="bad1", FAKE_RSYNC_FAIL_HOST="bad1"), 1)
        log = (b.state / "update.log").read_text()
        self.assertIn("connection unexpectedly closed", log)
        self.assertNotIn("TEST-pw", log)

    def test_push_target_from_update_env_and_env_wins(self):
        b = self.box(fakes=("rsync", "ssh"))
        (b.home / ".config/livesync-cli").mkdir(parents=True)
        (b.home / ".config/livesync-cli/update.env").write_text('LIVESYNC_PUSH_TO="fromconf"\n$(touch pwned)\n')
        self.ok(b.run("--install"))
        self.assertIn("fromconf:%s.push/" % REL, b.log())
        self.assertFalse((b.root / "pwned").exists())
        b.calls.write_text("")
        self.ok(b.run("--force", LIVESYNC_PUSH_TO="fromenv"))
        self.assertIn("fromenv:", b.log())
        self.assertNotIn("fromconf:", b.log())


class Receiver(Base):
    def test_receiver_never_builds(self):
        b = self.box(fakes=("systemctl",))
        r = b.run("--install", LIVESYNC_BUILD="0")
        self.ok(r)
        self.assertIn("en attente de la poussée d'un constructeur", r.stdout)
        self.assertNotIn("git", b.log())
        self.assertNotIn("npm", b.log())

    def test_receiver_units_installed_and_enabled(self):
        b = self.box(fakes=("systemctl",))
        self.ok(b.run(LIVESYNC_BUILD="0"))
        udir = b.home / ".config/systemd/user"
        self.assertTrue((udir / "livesync-incoming.path").is_file())
        self.assertTrue((udir / "livesync-incoming.service").is_file())
        self.assertEqual(oct(b.incoming.stat().st_mode & 0o777), "0o700")
        log = b.log()
        self.assertIn("systemctl --user daemon-reload", log)
        self.assertIn("systemctl --user enable --now livesync-incoming.path", log)

    def test_builder_gets_no_receiver_units(self):
        b = self.box(fakes=("systemctl",))
        self.ok(b.run("--install"))
        self.assertFalse((b.home / ".config/systemd/user/livesync-incoming.path").exists())
        self.assertFalse(b.incoming.exists())

    def test_macos_receiver_gets_no_units(self):
        b = self.box(fakes=("systemctl", "sysctl"))
        self.ok(b.run(LIVESYNC_BUILD="0", FAKE_OS="Darwin"))
        self.assertFalse((b.home / ".config/systemd").exists())

    def test_plain_run_on_receiver_processes_incoming(self):
        b = self.box()
        b.add_incoming()
        self.ok(b.run(LIVESYNC_BUILD="0"))
        self.assertEqual(b.current(), REL)


class Activate(Base):
    def test_valid_push_activated_with_local_node_path(self):
        b = self.box()
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        b.add_incoming()
        self.ok(b.run("--activate-incoming"))
        self.assertEqual(b.current(), REL)
        self.assertEqual(b.previous(), "1.0.52-cli-aaaaaaaaaaaa")
        self.assertEqual((b.lib / "releases" / REL / "node-path").read_text().strip(), str(b.tools / "node"))
        self.assertFalse((b.incoming / (REL + ".ready")).exists())
        self.assertFalse((b.incoming / (REL + ".push")).exists())

    def test_symlink_switch_is_relative_and_atomic(self):
        b = self.box()
        b.add_incoming()
        self.ok(b.run("--activate-incoming"))
        self.assertEqual(os.readlink(b.lib / "current"), "releases/" + REL)
        self.assertFalse([p for p in b.lib.iterdir() if p.name.startswith(".current.")])

    def test_broken_push_keeps_active_version(self):
        b = self.box(fakes=("agent-alert",))
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        b.add_incoming()
        self.ok(b.run("--activate-incoming", FAKE_NODE_FAIL="--help"), 1)
        self.assertEqual(b.current(), "1.0.52-cli-aaaaaaaaaaaa")
        self.assertFalse((b.incoming / (REL + ".push")).exists())
        self.assertFalse((b.incoming / (REL + ".ready")).exists())
        self.assertIn("livesync-update --force", b.log())

    def test_release_of_another_pin_is_refused(self):
        b = self.box()
        other = "1.0.54-cli-" + "2" * 12
        b.add_incoming(rel=other, commit="2" * 40)
        self.ok(b.run("--activate-incoming"), 4)
        self.assertIsNone(b.current())
        self.assertEqual(list(b.incoming.iterdir()), [])

    def test_commit_mismatch_in_payload_is_refused(self):
        b = self.box()
        b.add_incoming(push_commit="3" * 40)
        self.ok(b.run("--activate-incoming"), 4)
        self.assertIsNone(b.current())
        self.assertEqual(list(b.incoming.iterdir()), [])

    def test_other_architecture_is_refused(self):
        b = self.box()
        b.add_incoming(arch="aarch64")
        self.ok(b.run("--activate-incoming"), 4)
        self.assertIsNone(b.current())

    def test_other_os_is_refused(self):
        b = self.box()
        b.add_incoming(os_="Darwin")
        self.ok(b.run("--activate-incoming"), 4)

    def test_other_node_major_is_refused(self):
        b = self.box()
        b.add_incoming(nmaj="24")
        self.ok(b.run("--activate-incoming"), 4)
        self.assertIsNone(b.current())

    def test_pushed_node_path_symlink_is_not_written_through(self):
        b = self.box()
        victim = b.root / "victim"
        victim.write_text("TEST-untouched\n")
        push = b.add_incoming()
        (push / "node-path").unlink()
        os.symlink(str(victim), push / "node-path")
        self.ok(b.run("--activate-incoming"))
        self.assertEqual(victim.read_text(), "TEST-untouched\n")
        self.assertEqual((b.lib / "releases" / REL / "node-path").read_text().strip(), str(b.tools / "node"))

    def test_ready_file_is_never_executed(self):
        b = self.box()
        b.add_incoming(ready_extra="X=$(touch pwned)\n`touch pwned2`\n")
        self.ok(b.run("--activate-incoming"))
        for name in ("pwned", "pwned2"):
            self.assertFalse((b.root / name).exists())
            self.assertFalse((Path.cwd() / name).exists())

    def test_busy_lock_keeps_ready_marker(self):
        b = self.box()
        b.add_incoming()
        holder = subprocess.Popen(["sleep", "30"])
        self.addCleanup(holder.kill)
        (b.state / "update.lock").mkdir(parents=True)
        (b.state / "update.lock/pid").write_text(str(holder.pid))
        self.ok(b.run("--activate-incoming", LIVESYNC_LOCK_WAIT="1"), 3)
        self.assertTrue((b.incoming / (REL + ".ready")).exists())

    def test_empty_or_missing_incoming(self):
        b = self.box()
        self.ok(b.run("--activate-incoming"))
        b.incoming.mkdir()
        self.ok(b.run("--activate-incoming"))

    def test_already_active_release_is_not_switched(self):
        b = self.box()
        b.make_release(REL)
        b.link("current", REL)
        b.add_incoming()
        self.ok(b.run("--activate-incoming"))
        self.assertEqual(b.current(), REL)
        self.assertIsNone(b.previous())
        self.assertEqual(list(b.incoming.iterdir()), [])

    def test_orphan_push_of_another_release_is_removed(self):
        b = self.box()
        orphan = b.incoming / "1.0.40-cli-dddddddddddd.push"
        orphan.mkdir(parents=True)
        pinned = b.incoming / (REL + ".push")
        pinned.mkdir()
        b.add_incoming(rel="1.0.54-cli-" + "2" * 12, commit="2" * 40)
        self.ok(b.run("--activate-incoming"), 4)
        self.assertFalse(orphan.exists())
        self.assertTrue(pinned.exists())  # push of the pinned release may still be in flight

    def test_malformed_release_name_refused(self):
        b = self.box()
        b.add_incoming(rel="evil name")
        self.ok(b.run("--activate-incoming"), 4)

    def test_restart_failure_after_activation_rolls_back(self):
        b = self.box(fakes=("systemctl", "agent-alert"))
        b.make_release("1.0.52-cli-aaaaaaaaaaaa")
        b.link("current", "1.0.52-cli-aaaaaaaaaaaa")
        b.add_incoming()
        r = b.run("--activate-incoming", FAKE_UNITS=Restart.UNITS, FAKE_INACTIVE="vaultA")
        self.ok(r, 1)
        self.assertEqual(b.current(), "1.0.52-cli-aaaaaaaaaaaa")


class Migration(Base):
    def test_pr90_layout_is_migrated_and_cleaned(self):
        b = self.box()
        old = b.home / ".local/lib/livesync-cli-1.0.52-cli"
        (old / "dist").mkdir(parents=True)
        os.symlink("livesync-cli-1.0.52-cli", b.home / ".local/lib/livesync-cli")
        (b.home / ".local/bin").mkdir(parents=True)
        (b.home / ".local/bin/livesync-cli").write_text("#!/bin/sh\n# installed by livesync-update\n")
        self.ok(b.run("--install"))
        lib = b.home / ".local/lib"
        self.assertTrue((lib / "livesync-cli").is_dir() and not (lib / "livesync-cli").is_symlink())
        self.assertFalse(old.exists())
        self.assertFalse((b.home / ".local/bin/livesync-cli").exists())
        self.assertEqual(b.current(), REL)

    def test_upstream_install_sh_layout_is_set_aside_then_dropped(self):
        b = self.box()
        (b.lib / "dist").mkdir(parents=True)
        (b.lib / "dist/index.cjs").write_text("old")
        self.ok(b.run("--install"))
        self.assertEqual(b.current(), REL)
        self.assertEqual([p.name for p in b.lib.parent.glob("livesync-cli.legacy-*")], [])
        self.assertFalse((b.lib / "dist").exists())

    def test_cleanup_only_touches_versioned_pr90_dirs_and_legacy_sets(self):
        b = self.box()
        lib = b.home / ".local/lib"
        (lib / "livesync-cli-1.0.40-cli/dist").mkdir(parents=True)
        (lib / "livesync-cli.legacy-20260101000000").mkdir(parents=True)
        (lib / "livesync-cli-backup").mkdir(parents=True)
        (lib / "livesync-cli-notes.txt").write_text("mine")
        (lib / "livesync-cli-2.0.0-cli").write_text("a plain file")
        self.ok(b.run("--install"))
        self.assertFalse((lib / "livesync-cli-1.0.40-cli").exists())
        self.assertFalse((lib / "livesync-cli.legacy-20260101000000").exists())
        self.assertTrue((lib / "livesync-cli-backup").is_dir())
        self.assertEqual((lib / "livesync-cli-notes.txt").read_text(), "mine")
        self.assertTrue((lib / "livesync-cli-2.0.0-cli").is_file())

    def test_foreign_wrapper_and_upstream_service_are_left_alone(self):
        b = self.box()
        (b.home / ".local/bin").mkdir(parents=True)
        (b.home / ".local/bin/livesync-cli").write_text("#!/bin/sh\n# mine\n")
        unit = b.home / ".config/systemd/user/livesync-cli.service"
        unit.parent.mkdir(parents=True)
        unit.write_text("[Service]\n")
        r = b.run("--install")
        self.ok(r)
        self.assertTrue((b.home / ".local/bin/livesync-cli").exists())
        self.assertEqual(unit.read_text(), "[Service]\n")
        self.assertIn("livesync-cli.service", r.stderr)


class NodeChain(Base):
    def node_in_path(self, b):
        return b.tools / "node"

    def test_explicit_node_wins(self):
        b = self.box(node=False)
        n = b.root / "mynode"
        shutil.copy(b.stash / "node", n)
        self.ok(b.run("--install", LIVESYNC_NODE=str(n)))
        self.assertEqual((b.lib / "releases" / REL / "node-path").read_text().strip(), str(n))

    def test_package_manager_at_or_above_min_is_used_without_mise(self):
        b = self.box(node=False)
        b.write_exe(b.tools / "dnf", '#!/bin/bash\necho "dnf $*" >> "$CALLS"\n'
                    'case "$1" in info) printf "Name : nodejs\\nVersion      : 22.23.0\\n" ;;\n'
                    'install) cp "$STASH/node" "$(dirname "$0")/node" ;; esac\n')
        b.write_exe(b.tools / "sudo", OPTIONAL_FAKES["sudo"])
        b.write_exe(b.tools / "mise", OPTIONAL_FAKES["mise"])
        self.ok(b.run("--install", STASH=str(b.stash)))
        log = b.log()
        self.assertIn("dnf info nodejs", log)
        self.assertIn("sudo -n dnf install -y nodejs", log)
        self.assertNotIn("mise", log)
        self.assertEqual((b.lib / "releases" / REL / "node-path").read_text().strip(), str(b.tools / "node"))

    def test_candidate_below_min_installs_nothing_and_falls_back_to_mise(self):
        b = self.box(node=False)
        b.write_exe(b.tools / "apt-cache", '#!/bin/sh\necho "apt-cache $*" >> "$CALLS"\n'
                    'printf "nodejs:\\n  Installed: (none)\\n  Candidate: 18.19.1+dfsg-6\\n"\n')
        b.write_exe(b.tools / "apt-get", '#!/bin/sh\necho "apt-get $*" >> "$CALLS"\n')
        b.write_exe(b.tools / "sudo", OPTIONAL_FAKES["sudo"])
        b.write_exe(b.tools / "mise", OPTIONAL_FAKES["mise"])
        self.ok(b.run("--install"))
        log = b.log()
        self.assertIn("apt-cache policy nodejs", log)
        self.assertNotIn("apt-get", log)
        self.assertNotIn("sudo", log)
        self.assertIn("mise install node@22", log)
        self.assertEqual((b.lib / "releases" / REL / "node-path").read_text().strip(), str(b.miseroot / "bin/node"))

    def test_sudo_refused_falls_back_to_mise(self):
        b = self.box(node=False)
        b.write_exe(b.tools / "pacman", '#!/bin/sh\necho "pacman $*" >> "$CALLS"\n'
                    'case "$1" in -Si) printf "Name : nodejs\\nVersion         : 24.1.0-1\\n" ;; esac\n')
        b.write_exe(b.tools / "sudo", OPTIONAL_FAKES["sudo"])
        b.write_exe(b.tools / "mise", OPTIONAL_FAKES["mise"])
        self.ok(b.run("--install", FAKE_SUDO_FAIL="1"))
        log = b.log()
        self.assertIn("sudo -n pacman -S --needed --noconfirm nodejs", log)
        self.assertIn("mise install node@22", log)
        self.assertEqual((b.lib / "releases" / REL / "node-path").read_text().strip(), str(b.miseroot / "bin/node"))

    def test_macos_uses_brew_candidate(self):
        b = self.box(node=False, fakes=("sysctl",))
        b.write_exe(b.tools / "brew", '#!/bin/bash\necho "brew $*" >> "$CALLS"\n'
                    'case "$1" in info) echo \'{"formulae":[{"versions":{"stable":"25.1.0"}}]}\' ;;\n'
                    'install) cp "$STASH/node" "$(dirname "$0")/node" ;; esac\n')
        self.ok(b.run("--install", FAKE_OS="Darwin", STASH=str(b.stash)))
        log = b.log()
        self.assertIn("brew info --json=v2 node", log)
        self.assertIn("brew install node", log)

    def _mise_assets(self, b, good_hash=True):
        asset = "mise-v2026.1.1-linux-x64.tar.gz"
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            body = OPTIONAL_FAKES["mise"].encode()
            info = tarfile.TarInfo("mise/bin/mise")
            info.size = len(body)
            info.mode = 0o755
            tar.addfile(info, io.BytesIO(body))
        (b.assets / asset).write_bytes(buf.getvalue())
        digest = hashlib.sha256(buf.getvalue()).hexdigest() if good_hash else "0" * 64
        (b.assets / "SHASUMS256.txt").write_text("%s  %s\n" % (digest, asset))

    def test_missing_mise_is_installed_with_verified_hash(self):
        b = self.box(node=False, fakes=("curl",))
        self._mise_assets(b)
        self.ok(b.run("--install"))
        self.assertTrue((b.home / ".local/bin/mise").is_file())
        self.assertIn("mise install node@22", b.log())
        self.assertEqual((b.lib / "releases" / REL / "node-path").read_text().strip(), str(b.miseroot / "bin/node"))

    def test_wrong_mise_hash_refuses_everything(self):
        b = self.box(node=False, fakes=("curl",))
        self._mise_assets(b, good_hash=False)
        self.ok(b.run("--install"), 1)
        self.assertFalse((b.home / ".local/bin/mise").exists())
        self.assertIsNone(b.current())

    def test_no_node_install_only_detects(self):
        b = self.box(node=False)
        self.ok(b.run("--install", "--no-node-install"), 1)
        self.assertNotIn("curl", b.log())


class BuilderNodeMajor(Base):
    """A builder that pushes must build for the receivers' Node major (default 22)."""

    def builder(self, node_major="26.1.0"):
        b = self.box(fakes=("rsync", "ssh"))
        b.write_exe(b.tools / "mise", OPTIONAL_FAKES["mise"])
        b.write_exe(b.tools / "node", FAKES["node"].replace("${FAKE_NODE_VERSION:-22.22.1}", node_major))
        return b

    def node_path(self, b):
        return (b.lib / "releases" / REL / "node-path").read_text().strip()

    def test_builder_with_push_to_prefers_node_22_over_path_node_26(self):
        b = self.builder()
        self.ok(b.run("--install", LIVESYNC_PUSH_TO="recv1"))
        self.assertIn("mise install node@22", b.log())
        self.assertEqual(self.node_path(b), str(b.miseroot / "bin/node"))
        ready = dict(ln.split("=", 1) for ln in (b.assets / "last.ready").read_text().splitlines())
        self.assertEqual(ready["NODE_MAJOR"], "22")

    def test_builder_keeps_path_node_of_the_right_major(self):
        b = self.builder("22.23.5")
        self.ok(b.run("--install", LIVESYNC_PUSH_TO="recv1"))
        self.assertNotIn("mise install", b.log())
        self.assertEqual(self.node_path(b), str(b.tools / "node"))

    def test_build_node_major_is_configurable(self):
        b = self.builder("26.1.0")
        self.ok(b.run("--install", LIVESYNC_PUSH_TO="recv1", LIVESYNC_BUILD_NODE_MAJOR="26"))
        self.assertNotIn("mise install", b.log())
        self.assertEqual(self.node_path(b), str(b.tools / "node"))

    def test_build_node_major_read_from_update_env(self):
        b = self.builder("26.1.0")
        (b.home / ".config/livesync-cli").mkdir(parents=True)
        (b.home / ".config/livesync-cli/update.env").write_text(
            'LIVESYNC_BUILD=1\nLIVESYNC_PUSH_TO="recv1"\nLIVESYNC_BUILD_NODE_MAJOR=26\n')
        self.ok(b.run("--install"))
        self.assertNotIn("mise install", b.log())

    def test_host_without_push_to_is_unchanged(self):
        b = self.builder()
        self.ok(b.run("--install"))
        self.assertNotIn("mise", b.log())
        self.assertEqual(self.node_path(b), str(b.tools / "node"))

    def test_receiver_with_build_off_is_unchanged(self):
        b = self.builder()
        r = b.run("--check", LIVESYNC_BUILD="0", LIVESYNC_PUSH_TO="recv1")
        self.ok(r)
        self.assertNotIn("mise", b.log())

    def test_check_does_not_install(self):
        b = self.builder()
        self.ok(b.run("--check", LIVESYNC_PUSH_TO="recv1"))
        self.assertNotIn("mise install", b.log())
        self.assertNotIn("curl", b.log())

    def test_no_node_install_does_not_install(self):
        b = self.builder()
        self.ok(b.run("--install", "--no-node-install", LIVESYNC_PUSH_TO="recv1"))
        self.assertNotIn("mise install", b.log())
        self.assertIn("mise where node@22", b.log())

    def test_invalid_major_is_ignored_safely(self):
        b = self.builder()
        self.ok(b.run("--install", LIVESYNC_PUSH_TO="recv1", LIVESYNC_BUILD_NODE_MAJOR="x; rm"))
        self.assertIn("mise install node@22", b.log())

    def test_receiver_refusal_message_is_unchanged(self):
        self.assertIn('incoming release built for Node $r_nmaj, receiver has $nmaj; '
                      'run livesync-update --force on the builder', TEXT)


class Refresh(Base):
    def test_refresh_lock_regenerates_without_installing(self):
        b = self.box(fakes=("curl",))
        new_pkg = PKG.replace("1.0.53", "1.0.53-new")
        (b.assets / "package.json").write_text(new_pkg)
        r = b.run("--refresh-lock")
        self.ok(r)
        log = b.log()
        self.assertIn("--package-lock-only", log)
        self.assertNotIn("npm ci", log)
        self.assertEqual((b.share / "runtime/package.json").read_text(), new_pkg)
        self.assertIn("LIVESYNC_RUNTIME_PKG_SHA256=" + hashlib.sha256(new_pkg.encode()).hexdigest(),
                      (b.share / "pin.env").read_text())
        self.assertIsNone(b.current())
        self.assertFalse(b.lib.exists())


class AlertResult(Base):
    TOKEN_URL = "https://api.telegram.org/botTEST-123456:ABCDEF/sendMessage"
    FAILING_ALERT = (
        '#!/bin/sh\necho "agent-alert $*" >> "$CALLS"\n'
        "printf '%s\\n' 'curl: " + TOKEN_URL + " failed' >&2\nexit 1\n"
    )

    def update_log(self, b):
        return (b.state / "update.log").read_text()

    def test_a_failed_send_leaves_a_classified_line_and_no_trace_of_the_token(self):
        b = self.box(fakes=("agent-alert",))
        b.write_exe(b.tools / "agent-alert", self.FAILING_ALERT)
        r = b.run("--install", FAKE_NPM_FAIL="run build")
        self.ok(r, 1)  # the caller's exit status is unaffected
        self.assertRegex(
            self.update_log(b),
            r"(?m)^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ alert result=fail backend=unknown reason=unknown$",
        )
        for path in b.home.rglob("*"):
            if path.is_file():
                self.assertNotIn("TEST-123456", path.read_text(errors="replace"), str(path))
        self.assertNotIn("TEST-123456", r.stdout + r.stderr)
        self.assertNotIn("telegram.org", r.stdout + r.stderr)

    def test_a_delivered_alert_is_logged_as_ok(self):
        b = self.box(fakes=("agent-alert",))
        self.ok(b.run("--install", FAKE_NPM_FAIL="run build"), 1)
        self.assertIn(" alert result=ok backend=telegram reason=-", self.update_log(b))

    def test_without_agent_alert_the_failure_is_visible(self):
        b = self.box()
        self.ok(b.run("--install", FAKE_NPM_FAIL="run build"), 1)
        self.assertIn(" alert result=fail backend=none reason=no-backend", self.update_log(b))

    def test_dry_run_writes_no_state_log(self):
        b = self.box(fakes=("agent-alert",))
        b.run("--install", "--dry-run", FAKE_NPM_FAIL="run build")
        self.assertFalse((b.state / "update.log").exists())

    def test_the_script_never_sends_agent_alert_output_to_dev_null(self):
        code = "\n".join(ln for ln in TEXT.splitlines() if not ln.lstrip().startswith("#"))
        self.assertIsNone(re.search(r"agent-alert[^|]*>/dev/null 2>&1", code))


if __name__ == "__main__":
    unittest.main()
