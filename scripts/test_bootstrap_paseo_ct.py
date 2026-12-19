#!/usr/bin/env python3
"""bootstrap-paseo-ct.sh against PATH stubs (apt-get, sudo, curl, git, tailscale,
chezmoi, op, agent-host-setup, paseo-setup, agents-update) in a temp HOME.

Every stub call is appended to one log (argv only). The Tailscale auth key must
never show in stdout/stderr nor in the log; with a tailscale without `file:` support
the script stops (exit 3) instead of using argv.

Python 3.9 compatible, stdlib only.
"""

import hashlib
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/bootstrap-paseo-ct.sh"
KEY = "FAKE-SECRET-DO-NOT-LEAK"
RESULT_RE = re.compile(
    r"^BOOTSTRAP_RESULT status=(ok|failed) step=\S+ flavor=\S+ host=\S+ "
    r"tailscale=(up|login-needed|skipped) op=(ok|missing) alerts=(ok|pending) tag=(ok|pending|failed|skipped) pw=(ok|pending)$"
)

LOGGER = '#!/bin/sh\necho "$(basename "$0") $*" >> "$FAKE_ROOT/calls.log"\n'

STUBS = {
    "id": """#!/bin/sh
case "$1" in -u) echo "${FAKE_UID:-1000}" ;; -un) echo tester ;; *) echo tester ;; esac
""",
    "dpkg": "#!/bin/sh\necho amd64\n",
    "gpg": LOGGER + "cat >/dev/null\n",
    "tee": LOGGER + "cat >/dev/null\n",
    "sudo": """#!/bin/sh
[ "$1" = "-n" ] && shift
if [ "$1" = true ]; then [ -f "$FAKE_ROOT/no-sudo" ] && exit 1; exit 0; fi
echo "sudo $*" >> "$FAKE_ROOT/calls.log"
exec "$@"
""",
    "apt-get": LOGGER + """case "$*" in *1password-cli*) cp "$FAKE_ROOT/stock/op" "$FAKE_ROOT/bin/op" ;; esac
""",
    "curl": """#!/bin/sh
echo "curl $*" >> "$FAKE_ROOT/calls.log"
for a in "$@"; do url="$a"; done
case "$url" in
  *tailscale.com/install.sh) echo 'cp "$FAKE_ROOT/stock/tailscale" "$FAKE_ROOT/bin/tailscale"' ;;
  *get.chezmoi.io) echo 'cp "$FAKE_ROOT/stock/chezmoi" "$2/chezmoi"' ;;
  *) echo fake-key ;;
esac
""",
    "git": LOGGER + """if [ "$1" = clone ]; then for a in "$@"; do d="$a"; done; mkdir -p "$d/.git"; fi
""",
}

STOCK = {
    "tailscale": """#!/bin/sh
echo "tailscale $*" >> "$FAKE_ROOT/calls.log"
case "$1" in
  ip) [ -f "$FAKE_ROOT/ts-joined" ] && { echo 100.64.0.1; exit 0; }; exit 1 ;;
  status)
    tags=""; [ -f "$FAKE_ROOT/ts-tagged" ] && tags='"tag:paseo-ct"'
    state=Running; [ -f "$FAKE_ROOT/ts-joined" ] || state=NeedsLogin
    printf '{\\n "BackendState": "%s",\\n "Self": {\\n  "HostName": "h",\\n  "Tags": [%s]\\n },\\n "Peer": {"k": {"Tags": ["tag:paseo-ct"]}}\\n}\\n' "$state" "$tags"
    exit 0 ;;
  set)
    if [ "$2" = "--help" ]; then
      [ -f "$FAKE_ROOT/ts-noset" ] && echo "  --accept-dns" || echo "  --advertise-tags string"
      [ -f "$FAKE_ROOT/ts-noauto" ] || echo "  --auto-update"
      exit 0
    fi
    if [ "$2" = "--auto-update" ]; then
      [ -f "$FAKE_ROOT/ts-au-fails" ] && { echo "boom" >&2; exit 1; }
      exit 0
    fi
    [ -f "$FAKE_ROOT/ts-set-fails" ] && { echo "tag not permitted" >&2; exit 1; }
    [ -f "$FAKE_ROOT/ts-set-lag" ] || touch "$FAKE_ROOT/ts-tagged"
    exit 0 ;;
  up)
    if [ "$2" = "--help" ]; then
      [ -f "$FAKE_ROOT/ts-nofile" ] && echo "  --auth-key string" || echo "  --auth-key string  (or file:path)"
      exit 0
    fi
    case "$2" in
      --auth-key=file:*) f="${2#--auth-key=file:}"; [ -s "$f" ] || exit 1
                         echo "keyfile $f" >> "$FAKE_ROOT/calls.log"; touch "$FAKE_ROOT/ts-joined"
                         [ -f "$FAKE_ROOT/key-untagged" ] || touch "$FAKE_ROOT/ts-tagged"; exit 0 ;;
      --auth-key=*) touch "$FAKE_ROOT/ts-joined"; exit 0 ;;
    esac
    printf 'To authenticate, visit:\\n\\n\\thttps://login.tailscale.com/a/abc123\\n'; exit 1 ;;
esac
""",
    "chezmoi": LOGGER,
    "op": LOGGER,
}

# Fake `paseo daemon set-password`: needs a terminal, prompts twice, never echoes secrets.
# Records argv/environment (to prove the password is in neither) and a sha256 of the value.
PASEO_STUB = f"""#!{sys.executable}
import hashlib, json, os, sys
root = os.environ["FAKE_ROOT"]
open(root + "/paseo-argv", "w").write(" ".join(sys.argv[1:]) + "\\n")
open(root + "/paseo-env", "w").write(repr(dict(os.environ)))
if os.path.exists(root + "/paseo-fails") or not (sys.stdin.isatty() and sys.stdout.isatty()):
    sys.exit(13)
def ask(label):
    sys.stdout.write("\\u25c6  " + label + "\\r\\n\\u2502  _\\r\\n")
    sys.stdout.flush()
    return sys.stdin.readline().rstrip("\\r\\n")
first = ask("New daemon password")
second = ask("Confirm daemon password")
if not first or first != second:
    sys.exit(1)
home = sys.argv[sys.argv.index("--home") + 1]
os.makedirs(home, exist_ok=True)
open(root + "/paseo-hash", "w").write(hashlib.sha256(first.encode()).hexdigest() + "\\n")
open(home + "/config.json", "w").write(json.dumps({{"daemon": {{"password": "$2b$12$fakehashfakehash"}}}}, indent=2))
print("Password written")
"""

REAL_TOOLS = ("bash", "sh", "env", "cat", "mktemp", "rm", "mkdir", "mv", "cp", "grep", "head",
              "sed", "dirname", "basename", "hostname", "touch", "chmod", "tr", "base64")
HOME_TOOLS = ("agent-host-setup", "paseo-setup", "agents-update", "agent-alert")


class Bootstrap(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: subprocess.run(["rm", "-r", str(self.tmp)]))
        self.bin = self.tmp / "bin"
        self.stock = self.tmp / "stock"
        self.home = self.tmp / "home"
        for d in (self.bin, self.stock, self.home / ".local/bin"):
            d.mkdir(parents=True)
        # Real tools only from an allow-list: the host may have op/chezmoi/tailscale.
        for tool in REAL_TOOLS:
            real = shutil.which(tool)
            if real:
                (self.bin / tool).symlink_to(real)
        (self.bin / "python3").symlink_to(sys.executable)
        for name, body in STUBS.items():
            self.put(self.bin / name, body)
        for name, body in STOCK.items():
            self.put(self.stock / name, body)
        for name in HOME_TOOLS:
            body = LOGGER + 'case "$FAKE_FAIL" in "$(basename "$0")") exit 1 ;; esac\n'
            self.put(self.home / ".local/bin" / name, body)
        self.osrel = self.tmp / "os-release"
        self.set_os("debian")
        self.tun = self.tmp / "tun"
        self.tun.write_text("")
        self.base_env = {
            "PATH": str(self.bin),
            "HOME": str(self.home),
            "USER": "tester",
            "FAKE_ROOT": str(self.tmp),
            "BOOTSTRAP_OS_RELEASE": str(self.osrel),
            "BOOTSTRAP_TUN_PATH": str(self.tun),
            "BOOTSTRAP_PASEO_PW_DIR": str(self.tmp / "etc-paseo"),
            "LANG": "C",
        }

    @staticmethod
    def put(path, body):
        path.write_text(body)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def set_os(self, ident):
        self.osrel.write_text(f'ID={ident}\nNAME="{ident}"\n')

    def run_script(self, *args, env=None, stdin="", cwd=None):
        e = dict(self.base_env, **(env or {}))
        return subprocess.run(
            ["bash", str(SCRIPT), *args], input=stdin, env=e, capture_output=True, text=True,
            cwd=cwd,
        )

    def calls(self):
        log = self.tmp / "calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def tree(self):
        return sorted(str(p.relative_to(self.home)) for p in self.home.rglob("*"))

    def result(self, r):
        lines = [x for x in r.stdout.splitlines() if x]
        self.assertEqual(len(lines), 1, r.stdout)
        self.assertRegex(lines[0], RESULT_RE)
        return dict(kv.split("=", 1) for kv in lines[0].split()[1:])

    def index(self, prefix, calls=None):
        calls = calls if calls is not None else self.calls()
        for i, c in enumerate(calls):
            if c.startswith(prefix):
                return i
        self.fail(f"no call starting with {prefix!r} in {calls}")

    def ok(self, *args, **kw):
        r = self.run_script("--flavor", "claude", *args, **kw)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def test_chezmoi_init_runs_from_home(self):
        # pct exec + sudo -u starts in /root, unreadable by the admin user.
        self.put(self.bin / "chezmoi", LOGGER + 'pwd -P >> "$FAKE_ROOT/chezmoi-cwd"\n')
        elsewhere = self.tmp / "elsewhere"
        elsewhere.mkdir()
        r = self.run_script("--flavor", "claude", cwd=elsewhere)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cwds = (self.tmp / "chezmoi-cwd").read_text().splitlines()
        self.assertIn(str(self.home.resolve()), cwds)
        self.assertEqual(set(cwds), {str(self.home.resolve())})

    # --- usage ------------------------------------------------------------------
    def test_invalid_flavor_is_usage_error(self):
        r = self.run_script("--flavor", "nope")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.result(r)["status"], "failed")
        self.assertEqual(self.calls(), [])

    def test_missing_flavor_is_usage_error(self):
        self.assertEqual(self.run_script().returncode, 2)

    def test_authkey_stdin_refuses_a_terminal_free_conflict(self):
        r = self.run_script("--flavor", "claude", "--no-tailscale", "--ts-authkey-stdin")
        self.assertEqual(r.returncode, 2)

    # --- prerequisites ----------------------------------------------------------
    def test_root_refused(self):
        r = self.run_script("--flavor", "claude", env={"FAKE_UID": "0"})
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.calls(), [])

    def test_no_passwordless_sudo(self):
        (self.tmp / "no-sudo").write_text("")
        r = self.run_script("--flavor", "claude")
        self.assertEqual(r.returncode, 3)
        self.assertEqual(self.result(r)["status"], "failed")

    def test_unsupported_os(self):
        self.set_os("fedora")
        self.assertEqual(self.run_script("--flavor", "claude").returncode, 3)

    def test_missing_tun_prints_fix_and_changes_nothing(self):
        r = self.run_script("--flavor", "claude", env={"BOOTSTRAP_TUN_PATH": str(self.tmp / "absent")})
        self.assertEqual(r.returncode, 3)
        self.assertIn("lxc.cgroup2.devices.allow: c 10:200 rwm", r.stderr)
        self.assertIn("lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file", r.stderr)
        self.assertEqual(self.result(r)["step"], "tailscale")
        self.assertFalse(any(c.startswith("apt-get") for c in self.calls()))

    def test_no_tailscale_does_not_need_tun(self):
        r = self.ok("--no-tailscale", env={"BOOTSTRAP_TUN_PATH": str(self.tmp / "absent")})
        self.assertEqual(self.result(r)["tailscale"], "skipped")
        self.assertFalse(any("tailscale" in c for c in self.calls()))

    # --- profile + config -------------------------------------------------------
    def test_ubuntu_and_debian_profiles(self):
        for ident, profile in (("ubuntu", "ubuntu-server"), ("debian", "debian-server")):
            with self.subTest(ident):
                self.set_os(ident)
                cfg = self.home / ".config/chezmoi/chezmoi.toml"
                if cfg.exists():
                    cfg.unlink()
                self.ok("--no-tailscale")
                self.assertIn(f'machine_profile = "{profile}"', cfg.read_text())

    def test_generated_toml_has_every_prompted_key_and_is_valid(self):
        self.ok("--no-tailscale", "--connect-url", "https://ct.example.ts.net:8443")
        text = (self.home / ".config/chezmoi/chezmoi.toml").read_text()
        template = (ROOT / ".chezmoi.toml.tmpl").read_text()
        prompted = set(re.findall(r'prompt\w+Once \.\s+"(\w+)"', template))
        self.assertTrue(prompted)
        for key in prompted | {"machine_profile", "package_profile", "op_backend", "op_connect_host",
                               "op_service_account", "fleet_controller", "paseo_flavor"}:
            self.assertRegex(text, rf"(?m)^\s+{key} = ", key)
        self.assertIn('package_profile = "base"', text)
        self.assertIn('op_backend = "connect"', text)
        self.assertIn('op_connect_host = "https://ct.example.ts.net:8443"', text)
        self.assertIn('paseo_flavor = "claude"', text)
        try:
            import tomllib  # Python 3.11+
        except ImportError:
            return
        self.assertEqual(tomllib.loads(text)["data"]["op_service_account"], False)

    # --- tailscale secrets ------------------------------------------------------
    def test_authkey_never_leaks_and_uses_a_removed_0600_file(self):
        r = self.ok(env={"TS_AUTHKEY": KEY})
        self.assertNotIn(KEY, r.stdout + r.stderr + "\n".join(self.calls()))
        up = [c for c in self.calls() if c.startswith("sudo tailscale up")]
        self.assertEqual(len(up), 1)
        self.assertRegex(up[0], r"--auth-key=file:/")
        keyfile = [c for c in self.calls() if c.startswith("keyfile ")][0].split()[1]
        self.assertFalse(os.path.exists(keyfile), "temp key file must be removed")
        self.assertEqual(self.result(r)["tailscale"], "up")

    def test_authkey_refused_when_tailscale_has_no_file_support(self):
        # An old tailscale would need the key in argv (visible in `ps`): the script stops instead.
        (self.tmp / "ts-nofile").write_text("")
        r = self.run_script("--flavor", "claude", env={"TS_AUTHKEY": KEY})
        self.assertEqual(r.returncode, 3, r.stderr)
        self.assertNotIn(KEY, r.stdout + r.stderr)
        self.assertEqual([c for c in self.calls() if KEY in c], [], "key must never reach any argv")
        self.assertEqual([c for c in self.calls() if c.startswith("sudo tailscale up")], [])
        self.assertIn("status=failed", r.stdout)

    def test_authkey_from_stdin(self):
        r = self.ok("--ts-authkey-stdin", stdin=KEY + "\n")
        self.assertNotIn(KEY, r.stdout + r.stderr + "\n".join(self.calls()))
        self.assertEqual(self.result(r)["tailscale"], "up")

    def test_no_authkey_prints_login_url_without_blocking(self):
        r = self.ok()
        self.assertIn("https://login.tailscale.com/a/abc123", r.stderr)
        self.assertEqual(self.result(r)["tailscale"], "login-needed")

    # --- orchestration ----------------------------------------------------------
    def test_commands_called_in_order_with_the_right_arguments(self):
        r = self.run_script("--flavor", "agy", "--ref", "v1.2.3", env={"TS_AUTHKEY": KEY})
        self.assertEqual(r.returncode, 0, r.stderr)
        c = self.calls()
        order = [
            "apt-get update", "curl -fsSL https://tailscale.com/install.sh", "sudo tailscale up",
            "curl -fsSL https://downloads.1password.com/linux/keys/1password.asc",
            "curl -fsLS https://get.chezmoi.io", "git clone", "chezmoi init --no-tty",
            "chezmoi apply", "agent-host-setup", "sudo " + str(self.home) + "/.local/bin/paseo-setup",
            "sudo " + str(self.home) + "/.local/bin/agents-update",
        ]
        idx = [self.index(p, c) for p in order]
        self.assertEqual(idx, sorted(idx), c)
        self.assertIn("agent-host-setup --paseo --agent agy", c)
        self.assertIn(f"sudo {self.home}/.local/bin/paseo-setup --user tester --provider antigravity", c)
        self.assertIn(
            f"sudo {self.home}/.local/bin/agents-update --install-timer --at 05:00 --user tester "
            "--restart-on paseo=paseo.service", c)
        clone = c[self.index("git clone", c)]
        self.assertIn("--branch v1.2.3", clone)
        self.assertIn("https://github.com/jsoyer/dotfiles.git", clone)

    def test_other_flavors_map_to_themselves(self):
        self.ok("--no-tailscale")
        self.assertTrue(any(x.endswith("paseo-setup --user tester --provider claude") for x in self.calls()))

    def test_muse_flavor_installs_and_enables_the_muse_provider(self):
        r = self.run_script("--flavor", "muse", "--no-tailscale")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        self.assertTrue(any(x.endswith("agent-host-setup --paseo --agent muse") for x in calls))
        self.assertTrue(any(x.endswith("paseo-setup --user tester --provider muse") for x in calls))

    def test_selective_apply_targets_only(self):
        self.ok("--no-tailscale")
        apply = [c for c in self.calls() if c.startswith("chezmoi apply")][0]
        self.assertIn("--recursive=false", apply)
        for t in ("secret-read", "agent-host-setup", "paseo-setup", "paseo-version", "agents-update",
                  "agent-alert", "install-ai", "dotfiles-generated-config",
                  ".config/secret-read/config", ".local/share/agent-host/mise-agents.toml"):
            self.assertIn(t, apply)
        self.assertEqual(len([a for a in apply.split() if a.startswith(str(self.home))]), 16)

    def test_main_ref_warns_unpinned(self):
        self.assertIn("not pinned", self.ok("--no-tailscale").stderr)
        self.assertNotIn("not pinned", self.ok("--no-tailscale", "--ref", "v1").stderr)

    # --- result line, dry-run, check, idempotence, resume -----------------------
    def test_result_line_on_success(self):
        r = self.ok(env={"TS_AUTHKEY": KEY})
        res = self.result(r)
        self.assertEqual((res["status"], res["step"], res["flavor"], res["op"]), ("ok", "done", "claude", "ok"))
        self.assertEqual(r.stdout.strip().splitlines()[-1].split()[0], "BOOTSTRAP_RESULT")

    def user_conf(self):
        conf = self.home / ".config/agent-alert.conf"
        conf.parent.mkdir(parents=True, exist_ok=True)
        conf.write_text('ALERT_TELEGRAM_BOT_TOKEN="x"\n')
        conf.chmod(0o600)

    def test_alerts_pending_without_user_conf_prints_follow_up(self):
        r = self.ok("--no-tailscale")
        self.assertEqual(self.result(r)["alerts"], "pending")
        self.assertFalse(any(c.startswith("agent-alert") for c in self.calls()))
        self.assertIn("dotfiles-generated-config alert && agent-alert --install-system", r.stderr)

    def test_alerts_ok_installs_system_conf_last(self):
        self.user_conf()
        r = self.ok("--no-tailscale")
        self.assertEqual(self.result(r)["alerts"], "ok")
        calls = self.calls()
        self.assertEqual(calls[-1], "agent-alert --install-system")
        self.assertLess(self.index("agents-update", calls), self.index("agent-alert", calls))
        self.assertNotIn("dotfiles-generated-config alert &&", r.stderr)

    def test_alerts_failure_is_not_fatal(self):
        self.user_conf()
        r = self.ok("--no-tailscale", env={"FAKE_FAIL": "agent-alert"})
        res = self.result(r)
        self.assertEqual((res["status"], res["alerts"]), ("ok", "pending"))
        self.assertIn("agent-alert --install-system", r.stderr)

    def test_dry_run_changes_nothing(self):
        before = self.tree()
        r = self.run_script("--flavor", "claude", "--dry-run", env={"TS_AUTHKEY": KEY})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.tree(), before)
        self.assertNotIn(KEY, r.stdout + r.stderr)
        mutating = ("apt-get", "curl", "git", "chezmoi", "sudo ", "tailscale", "agent-host-setup", "gpg", "tee")
        self.assertEqual([c for c in self.calls() if c.startswith(mutating)], [])
        self.result(r)

    def test_check_changes_nothing_and_reports_missing(self):
        before = self.tree()
        r = self.run_script("--flavor", "claude", "--check")
        self.assertEqual(r.returncode, 4)
        self.assertEqual(self.result(r)["status"], "failed")
        self.assertEqual(self.tree(), before)
        self.assertEqual(self.calls(), [])

    def test_check_ok_after_a_full_run(self):
        self.ok(env={"TS_AUTHKEY": KEY})
        r = self.run_script("--flavor", "claude", "--check")
        self.assertEqual(r.returncode, 0, r.stderr)
        res = self.result(r)
        self.assertEqual((res["status"], res["tailscale"], res["op"]), ("ok", "up", "ok"))

    def test_second_run_is_idempotent(self):
        self.ok(env={"TS_AUTHKEY": KEY})
        cfg = self.home / ".config/chezmoi/chezmoi.toml"
        first = cfg.read_text()
        (self.tmp / "calls.log").unlink()
        r = self.ok(env={"TS_AUTHKEY": KEY})
        c = self.calls()
        self.assertEqual(cfg.read_text(), first)
        for gone in ("curl", "sudo tailscale up", "git clone"):
            self.assertFalse(any(x.startswith(gone) for x in c), (gone, c))
        self.assertEqual(self.result(r)["status"], "ok")

    def test_failed_step_exit_4_then_rerun_resumes(self):
        r = self.run_script("--flavor", "claude", env={"TS_AUTHKEY": KEY, "FAKE_FAIL": "paseo-setup"})
        self.assertEqual(r.returncode, 4)
        res = self.result(r)
        self.assertEqual((res["status"], res["step"]), ("failed", "paseo"))
        (self.tmp / "calls.log").unlink()
        r2 = self.ok(env={"TS_AUTHKEY": KEY})
        self.assertEqual(self.result(r2)["step"], "done")
        self.assertFalse(any(x.startswith("curl") for x in self.calls()))

    # --- tailscale tag (tag:paseo-ct) -----------------------------------------------
    def joined(self, tagged=False):
        (self.tmp / "ts-joined").write_text("")
        if tagged:
            (self.tmp / "ts-tagged").write_text("")

    def test_joined_untagged_node_is_retagged_with_set_only(self):
        self.joined()
        r = self.ok()
        c = self.calls()
        self.assertEqual(self.result(r)["tag"], "ok")
        self.index("sudo tailscale set --advertise-tags=tag:paseo-ct", c)
        self.assertFalse(any(x.startswith(("sudo tailscale up", "tailscale up")) for x in c), c)
        self.assertFalse(any("--reset" in x or "--auth-key" in x for x in c), c)

    def test_joined_tagged_node_is_left_alone(self):
        self.joined(tagged=True)
        r = self.ok()
        self.assertEqual(self.result(r)["tag"], "ok")
        self.assertFalse(any(x.startswith("sudo tailscale set --advertise-tags") for x in self.calls()))

    def test_peer_tags_do_not_count_as_own_tag(self):
        # the stub's Peer always has the tag: an untagged Self must still be retagged
        self.joined()
        self.ok()
        self.assertTrue(any(x.startswith("sudo tailscale set --advertise-tags") for x in self.calls()))

    def test_tailscale_without_set_advertise_tags_points_to_the_admin_console(self):
        # Even the latest tailscale has no `set --advertise-tags`: upgrading never fixes it.
        self.joined()
        (self.tmp / "ts-noset").write_text("")
        r = self.ok()
        self.assertEqual(self.result(r)["tag"], "pending")
        self.assertIn("admin console", r.stderr)
        self.assertIn("Edit ACL tags", r.stderr)
        self.assertIn("tag:paseo-ct", r.stderr)
        self.assertNotIn("upgrade it", r.stderr)
        self.assertNotIn("tailscale update", r.stderr)
        self.assertFalse(any(x.startswith("sudo tailscale set --advertise-tags") for x in self.calls()))

    def test_refused_retag_is_failed_nonfatal_and_explained(self):
        self.joined()
        (self.tmp / "ts-set-fails").write_text("")
        r = self.ok()
        self.assertEqual(self.result(r)["tag"], "failed")
        self.assertIn("tagOwners", r.stderr)
        self.assertIn("Nothing was broken", r.stderr)
        self.assertIn("admin console", r.stderr)

    def test_retag_not_yet_visible_is_pending(self):
        self.joined()
        (self.tmp / "ts-set-lag").write_text("")
        r = self.ok()
        self.assertEqual(self.result(r)["tag"], "pending")

    def test_fresh_join_with_key_is_verified_not_retagged(self):
        r = self.ok(env={"TS_AUTHKEY": KEY})
        self.assertEqual(self.result(r)["tag"], "ok")
        self.assertFalse(any(x.startswith("sudo tailscale set --advertise-tags") for x in self.calls()))
        self.assertNotIn(KEY, r.stdout + r.stderr)

    def test_login_url_fallback_warns_untagged_and_is_pending(self):
        r = self.ok()
        self.assertEqual(self.result(r)["tag"], "pending")
        self.assertIn("UNTAGGED", r.stderr)
        self.assertIn("re-run", r.stderr)

    def test_no_tailscale_means_tag_skipped(self):
        r = self.ok("--no-tailscale")
        self.assertEqual(self.result(r)["tag"], "skipped")

    def test_dry_run_prints_retag_without_running_it(self):
        self.joined()
        shutil.copy(self.stock / "tailscale", self.bin / "tailscale")
        r = self.run_script("--flavor", "claude", "--dry-run")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("+ sudo tailscale set --advertise-tags=tag:paseo-ct", r.stderr)
        self.assertFalse(any(x.startswith("sudo tailscale set --advertise-tags") for x in self.calls()))

    # --- tailscale auto-update ----------------------------------------------------
    AU = "sudo tailscale set --auto-update"

    def test_auto_update_enabled_when_supported_even_if_already_joined(self):
        self.joined(tagged=True)
        r = self.ok()
        c = self.calls()
        self.assertEqual(c.count(self.AU), 1, c)
        self.assertIn("auto-update", r.stderr)
        self.assertEqual(self.result(r)["tag"], "ok")

    def test_auto_update_after_a_fresh_join(self):
        self.ok(env={"TS_AUTHKEY": KEY})
        c = self.calls()
        self.assertLess(self.index("sudo tailscale up", c), self.index(self.AU, c))

    def test_auto_update_skipped_when_flag_missing_from_help(self):
        self.joined(tagged=True)
        (self.tmp / "ts-noauto").write_text("")
        r = self.ok()
        self.assertNotIn(self.AU, self.calls())
        self.assertEqual(self.result(r)["status"], "ok")

    def test_auto_update_skipped_with_no_tailscale(self):
        self.ok("--no-tailscale")
        self.assertFalse(any("auto-update" in c for c in self.calls()))

    def test_auto_update_failure_is_nonfatal(self):
        self.joined(tagged=True)
        (self.tmp / "ts-au-fails").write_text("")
        r = self.ok()
        self.assertIn("WARNING", r.stderr)
        self.assertEqual(self.result(r)["status"], "ok")

    def test_auto_update_dry_run_prints_without_running(self):
        self.joined(tagged=True)
        shutil.copy(self.stock / "tailscale", self.bin / "tailscale")
        r = self.run_script("--flavor", "claude", "--dry-run")
        self.assertIn("+ " + self.AU, r.stderr)
        self.assertNotIn(self.AU, self.calls())

    # --- daemon password: bcrypt hash set through a pty, plaintext only in a root-only copy ----
    @property
    def copy(self):
        return self.tmp / "etc-paseo" / "daemon.password"

    @property
    def cfg(self):
        return self.home / ".paseo" / "config.json"

    def install_paseo(self, fail=False):
        self.put(self.bin / "paseo", PASEO_STUB)
        if fail:
            (self.tmp / "paseo-fails").write_text("")

    def secret(self):
        return self.copy.read_text().strip()

    def assert_secret_hidden(self, r, secret):
        everything = r.stdout + r.stderr + "\n".join(self.calls())
        self.assertNotIn(secret, everything)
        env_dump = self.tmp / "paseo-env"
        if env_dump.exists():
            self.assertNotIn(secret, env_dump.read_text())
        argv = self.tmp / "paseo-argv"
        if argv.exists():
            self.assertNotIn(secret, argv.read_text())

    def test_password_set_via_pty_hash_in_config_copy_0600(self):
        self.install_paseo()
        r = self.ok("--no-tailscale")
        pw = self.secret()
        self.assertGreaterEqual(len(pw), 43)  # >= 32 random bytes, base64
        self.assertEqual(stat.S_IMODE(self.copy.stat().st_mode), 0o600)
        cfg = self.cfg.read_text()
        self.assertIn('"password": "$2b$12$', cfg)
        self.assertNotIn(pw, cfg)  # a hash, not the plaintext
        # the stub saw both prompts answered with the same value
        self.assertEqual((self.tmp / "paseo-hash").read_text().strip(), hashlib.sha256(pw.encode()).hexdigest())
        self.assertEqual((self.tmp / "paseo-argv").read_text().strip(), f"daemon set-password --home {self.home}/.paseo")
        self.assert_secret_hidden(r, pw)
        self.assertEqual(self.result(r)["status"], "ok")

    def test_no_drop_in_and_no_environment_file(self):
        self.install_paseo()
        self.ok("--no-tailscale")
        self.assertFalse((self.tmp / "etc-paseo" / "daemon.env").exists())
        self.assertFalse((self.tmp / "paseo.service.d").exists())
        self.assertNotIn("PASEO_PASSWORD", (self.tmp / "paseo-env").read_text())

    def test_password_not_rotated_on_rerun(self):
        self.install_paseo()
        self.ok("--no-tailscale")
        first, cfg = self.copy.read_text(), self.cfg.read_text()
        (self.tmp / "paseo-argv").unlink()
        self.ok("--no-tailscale")
        self.assertEqual(self.copy.read_text(), first)
        self.assertEqual(self.cfg.read_text(), cfg)
        self.assertFalse((self.tmp / "paseo-argv").exists(), "set-password must not run again")

    def test_existing_config_password_means_nothing_is_generated(self):
        self.install_paseo()
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text('{"daemon": {"password": "$2b$12$manual"}}')
        self.ok("--no-tailscale")
        self.assertFalse(self.copy.exists())
        self.assertFalse((self.tmp / "paseo-argv").exists())

    def test_interrupted_run_sets_the_hash_from_the_existing_copy(self):
        self.install_paseo()
        self.copy.parent.mkdir()
        self.copy.write_text("already-generated-secret-0123456789abcdef\n")
        self.copy.chmod(0o600)
        r = self.ok("--no-tailscale")
        self.assertEqual(self.copy.read_text(), "already-generated-secret-0123456789abcdef\n")
        self.assertEqual((self.tmp / "paseo-hash").read_text().strip(),
                         hashlib.sha256(b"already-generated-secret-0123456789abcdef").hexdigest())
        self.assert_secret_hidden(r, "already-generated-secret-0123456789abcdef")

    def test_password_is_ready_before_paseo_setup_runs(self):
        self.install_paseo()
        r = self.ok("--no-tailscale")
        c = self.calls()
        self.assertLess(self.index("sudo sh -c", c), self.index("sudo " + str(self.home) + "/.local/bin/paseo-setup", c))
        self.assertIn("--store-password", r.stderr)
        self.assertIn("--purge-password-copy", r.stderr)

    def test_helper_failure_is_nonfatal_and_explained(self):
        self.install_paseo(fail=True)
        r = self.ok("--no-tailscale")
        self.assertIn("paseo daemon set-password", r.stderr)
        self.assertEqual(self.result(r)["status"], "ok")
        self.assertNotIn('"password"', self.cfg.read_text() if self.cfg.exists() else "")
        self.assert_secret_hidden(r, self.secret())  # the copy stays for the resume

    def test_missing_python3_is_nonfatal(self):
        self.install_paseo()
        (self.bin / "python3").unlink()
        r = self.ok("--no-tailscale")
        self.assertIn("python3 is missing", r.stderr)
        self.assertFalse(self.copy.exists())

    def test_missing_paseo_cli_is_nonfatal(self):
        r = self.ok("--no-tailscale")
        self.assertIn("paseo CLI not found", r.stderr)
        self.assertEqual(self.result(r)["status"], "ok")

    # --- the CLI under the sudo-started minimal PATH: mise shims only ---------------------------
    def install_mise_shims(self, with_shim=True):
        """paseo/npm/node only as mise launchers under $HOME, never on the sandbox PATH."""
        mise = self.home / ".local/share/mise"
        real = mise / "installs/node/26.15.0/bin"
        (mise / "shims").mkdir(parents=True)
        real.mkdir(parents=True)
        self.put(real / "paseo", PASEO_STUB)
        launcher = '#!/bin/sh\ncase ":$PATH:" in *":%s:"*) ;; *) echo "shim: node not on PATH" >&2; exit 127 ;; esac\nexec "%s" "$@"\n'
        for tool in ("node", "npm"):
            self.put(mise / "shims" / tool, "#!/bin/sh\nexit 0\n")
        if with_shim:
            self.put(mise / "shims" / "paseo", launcher % (mise / "shims", real / "paseo"))

    def test_cli_found_through_mise_shims_off_the_sandbox_path(self):
        self.install_mise_shims()
        r = self.ok("--no-tailscale")
        pw = self.secret()
        self.assertIn('"password": "$2b$12$', self.cfg.read_text())
        self.assertEqual((self.tmp / "paseo-hash").read_text().strip(), hashlib.sha256(pw.encode()).hexdigest())
        self.assert_secret_hidden(r, pw)
        self.assertEqual(self.result(r)["pw"], "ok")
        c = self.calls()
        self.assertLess(self.index("sudo sh -c", c), self.index("sudo " + str(self.home) + "/.local/bin/paseo-setup", c))
        self.assertNotIn("not found", r.stderr)

    def test_cli_found_in_node_installs_without_a_shim(self):
        self.install_mise_shims(with_shim=False)
        r = self.ok("--no-tailscale")
        self.assertEqual(self.result(r)["pw"], "ok")
        self.assertTrue(self.cfg.exists())

    def test_no_cli_anywhere_is_pending_and_says_what_to_run(self):
        r = self.ok("--no-tailscale")
        res = self.result(r)
        self.assertEqual((res["status"], res["pw"]), ("ok", "pending"))
        self.assertIn("paseo daemon set-password", r.stderr.split("Next steps:")[1])

    def test_helper_failure_is_pending_too(self):
        self.install_paseo(fail=True)
        r = self.ok("--no-tailscale")
        self.assertEqual(self.result(r)["pw"], "pending")

    def test_password_ok_in_result_when_config_already_has_one(self):
        self.cfg.parent.mkdir(parents=True)
        self.cfg.write_text('{"daemon": {"password": "$2b$12$manual"}}')
        r = self.ok("--no-tailscale")
        res = self.result(r)
        self.assertEqual(res["pw"], "ok")
        self.assertNotIn("daemon set-password", r.stderr.split("Next steps:")[1])

    def test_generation_failure_is_nonfatal(self):
        self.install_paseo()
        (self.bin / "base64").unlink()
        self.put(self.bin / "base64", "#!/bin/sh\nexit 1\n")
        r = self.ok("--no-tailscale")
        self.assertIn("could not generate", r.stderr)
        self.assertFalse(self.copy.exists())

    def test_python3_is_an_apt_prerequisite(self):
        self.ok("--no-tailscale")
        self.assertTrue(any("apt-get install -y -qq curl git ca-certificates gnupg sudo python3" in c for c in self.calls()))

    def test_dry_run_creates_no_password(self):
        self.install_paseo()
        r = self.run_script("--flavor", "claude", "--no-tailscale", "--dry-run")
        self.assertFalse(self.copy.exists())
        self.assertFalse((self.tmp / "paseo-argv").exists())
        self.assertIn("daemon password", r.stderr)

    def test_invalid_ts_tag_is_usage_error(self):
        r = self.run_script("--flavor", "claude", "--ts-tag", "paseo ct")
        self.assertEqual(r.returncode, 2)


if __name__ == "__main__":
    unittest.main()
