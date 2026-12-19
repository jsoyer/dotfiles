#!/usr/bin/env python3
"""paseo-ct-new against PATH stubs (pct, pveam, pvesh, ssh, curl, secret-read, sudo).

No real host is touched. Every stub call is appended (argv only) to calls.log; whatever a
command receives on stdin is stored separately. The Tailscale key and the OAuth credentials
must reach the CT / curl on stdin only: they must never be in calls.log, stdout or stderr.

Python 3.9 compatible, stdlib only.
"""

import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_paseo-ct-new"
KEY = "FAKE-AUTHKEY-ONE-SECRET"
CID = "FAKEclientID"
CSEC = "FAKE-CLIENT-SECRET"
TOK = "FAKE-ACCESS-TOKEN"
OKEY = "FAKE-AUTHKEY-OAUTH-MADE"
RESULT_RE = re.compile(
    r"^PASEO_CT_RESULT status=(ok|failed) step=\d+ ctid=\S+ name=\S+ flavor=\S+ pve=\S+ "
    r"tailscale=\S+ alerts=\S+ tag=(ok|pending|failed|unknown) pw=(ok|pending|unknown)$"
)
TPL = "local:vztmpl/debian-13-standard_13.1-2_amd64.tar.zst"

LOGGER = '#!/bin/sh\necho "$(basename "$0") $*" >> "$FAKE_ROOT/calls.log"\n'

PCT = r"""#!/usr/bin/env bash
echo "pct $*" >> "$FAKE_ROOT/calls.log"
cts="$FAKE_ROOT/cts"; touch "$cts"
case "$1" in
  list) echo "VMID       Status     Lock         Name"; cat "$cts" ;;
  status) grep -E "^$2 " "$cts" | awk '{print "status: " $2}'; true ;;
  create)
    id="$2"; shift 2; name=""
    while [ $# -gt 0 ]; do [ "$1" = --hostname ] && name="$2"; shift; done
    echo "$id stopped $name" >> "$cts" ;;
  start) sed -i "s/^$2 stopped/$2 running/" "$cts" ;;
  reboot) ;;
  config)
    if [ -f "$FAKE_ROOT/features" ]; then cat "$FAKE_ROOT/features"; else echo "features: nesting=1"; fi ;;
  set) echo "$4" > "$FAKE_ROOT/features-set"; echo "features: $4" > "$FAKE_ROOT/features" ;;
  exec)
    shift 2; [ "$1" = -- ] && shift
    case "$*" in
      *"getent passwd"*) cat "$FAKE_ROOT/passwd" 2>/dev/null ;;
      *"id -nG"*)
        u="${!#}"; cat "$FAKE_ROOT/groups.$u" 2>/dev/null || echo users
        [ -f "$FAKE_ROOT/nopasswd.$u" ] && echo "    (ALL) NOPASSWD: ALL"; true ;;
      *"bash /var/tmp/paseo-bs."*)
        cat > "$FAKE_ROOT/ct-stdin"
        echo "log line on stdout of the CT"
        echo "BOOTSTRAP_RESULT status=ok step=done flavor=claude host=h tailscale=${FAKE_TS:-up} op=ok alerts=pending tag=${FAKE_TAG:-ok} pw=${FAKE_PW:-ok}"
        exit "${FAKE_BS_RC:-0}" ;;
      *"mktemp -d /var/tmp/paseo-bs."*)
        cat > "$FAKE_ROOT/pushed"; printf %s "${FAKE_STAGE_PATH:-/var/tmp/paseo-bs.Ab12Cd/bootstrap-paseo-ct.sh}" ;;
      *"cat /etc/paseo/daemon.password"*)
        [ -f "$FAKE_ROOT/no-env" ] && exit 1; echo "$FAKE_PW" ;;
      *"rm -f -- /etc/paseo/daemon.password"*) touch "$FAKE_ROOT/copy-purged" ;;
      *"cat >"*) cat > "$FAKE_ROOT/pushed" ;;
    esac ;;
  *) exit 3 ;;
esac
"""

STUBS = {
    "pveam": '#!/bin/sh\ncat "$FAKE_ROOT/templates" 2>/dev/null\n',
    "pvesh": LOGGER + 'echo \'"105"\'\n',
    "sudo": '#!/bin/sh\n[ "$1" = "-n" ] && shift\necho "sudo $*" >> "$FAKE_ROOT/calls.log"\nexec "$@"\n',
    "ssh": """#!/bin/bash
echo "ssh $*" >> "$FAKE_ROOT/calls.log"
while [[ "$1" == -o ]]; do shift 2; done
shift
PATH="$FAKE_ROOT/pvebin:$PATH" exec bash -c "$1"
""",
    "op": """#!/bin/bash
echo "op $*" >> "$FAKE_ROOT/calls.log"
case "$1 $2" in
  "whoami "*) exit 0 ;;
  "item get")
    [ -f "$FAKE_ROOT/op-exists" ] || exit 1
    case "$*" in
      *--fields*) [ -f "$FAKE_ROOT/op-mismatch" ] && echo "something-else" || cat "$FAKE_ROOT/op-exists" ;;
    esac
    exit 0 ;;
  "item create")
    cat > "$FAKE_ROOT/op-stdin"; [ "${FAKE_OP_RC:-0}" = 0 ] || exit "$FAKE_OP_RC"
    sed -n 's/.*"value":"\\([^"]*\\)".*/\\1/p' "$FAKE_ROOT/op-stdin" > "$FAKE_ROOT/op-exists"; exit 0 ;;
esac
exit 9
""",
    "secret-read": """#!/bin/sh
echo "secret-read $*" >> "$FAKE_ROOT/calls.log"
[ -f "$FAKE_ROOT/no-secrets" ] && exit 1
case "$1" in
  */client-id) echo "%s" ;;
  */client-secret) echo "%s" ;;
  *) exit 4 ;;
esac
""" % (CID, CSEC),
    "curl": """#!/bin/bash
echo "curl $*" >> "$FAKE_ROOT/calls.log"
case " $* " in
  *" --config "*)
    cfg="$(cat)"; echo "$cfg" >> "$FAKE_ROOT/curl-stdin"; echo "----" >> "$FAKE_ROOT/curl-stdin"
    case "$cfg" in
      *oauth/token*) echo '{"access_token":"%s","token_type":"Bearer","expires_in":3600}' ;;
      *tailnet/-/keys*) echo '{"id":"k1","key":"%s","created":"x"}' ;;
    esac ;;
  *)
    out=""; prev=""; url=""
    for a in "$@"; do [ "$prev" = -o ] && out="$a"; prev="$a"; url="$a"; done
    case "$url" in
      *pct-bootstrap) printf '#!/bin/bash\\necho day0 "$@" >> "$FAKE_ROOT/day0.log"\\n' > "$out" ;;
      *) echo '#!/bin/bash' > "$out" ;;
    esac ;;
esac
""" % (TOK, OKEY),
}


class PaseoCtNew(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin = self.tmp / "bin"
        self.pvebin = self.tmp / "pvebin"
        for d in (self.bin, self.pvebin):
            d.mkdir()
        for name, body in STUBS.items():
            (self.pvebin if name in ("pveam", "pvesh") else self.bin).joinpath(name).write_text(body)
        (self.pvebin / "pct").write_text(PCT)
        for f in list(self.bin.iterdir()) + list(self.pvebin.iterdir()):
            f.chmod(f.stat().st_mode | stat.S_IEXEC)
        # pveam/pvesh/pct are visible locally unless a test moves them to ssh-only
        for n in ("pveam", "pvesh"):
            (self.bin / n).symlink_to(self.pvebin / n)
        self.conf = self.tmp / "lxc"
        self.conf.mkdir()
        (self.tmp / "templates").write_text(
            "NAME                                                         SIZE\n"
            "local:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst        120MB\n"
            f"{TPL}        125MB\n"
        )
        self.local_pct()
        self.pb = self.pvebin / "pct-bootstrap"  # installed on the host by default
        self.pb.write_text(LOGGER)
        self.pb.chmod(0o755)
        (self.bin / "pct-bootstrap").symlink_to(self.pb)
        self.home = self.tmp / "home"
        self.home.mkdir()

    def local_pct(self):
        link = self.bin / "pct"
        if not link.exists():
            link.symlink_to(self.pvebin / "pct")

    def ssh_only(self):
        (self.bin / "pct").unlink()

    def run_script(self, *args, stdin="", env=None):
        e = dict(
            os.environ,
            PATH=f"{self.bin}:/usr/bin:/bin",
            FAKE_ROOT=str(self.tmp),
            HOME=str(self.home),
            PASEO_CT_NEW_CONF_DIR=str(self.conf),
            PASEO_CT_NEW_SLEEP="0",
        )
        e.pop("TS_AUTHKEY", None)
        e.pop("PASEO_PVE_HOST", None)
        e.update(env or {})
        r = subprocess.run(
            ["bash", str(SCRIPT), *args],
            env=e, input=stdin, capture_output=True, text=True, check=False,
        )
        return r

    def calls(self):
        p = self.tmp / "calls.log"
        return p.read_text() if p.exists() else ""

    def result(self, r):
        lines = r.stdout.strip().splitlines()
        self.assertEqual(len(lines), 1, r.stdout)
        self.assertRegex(lines[0], RESULT_RE)
        return dict(kv.split("=", 1) for kv in lines[0].split()[1:])

    def assert_no_leak(self, r, *secrets):
        blob = self.calls() + r.stdout + r.stderr
        for s in secrets:
            self.assertNotIn(s, blob)

    # --- preflight ---------------------------------------------------------------
    def test_usage_errors_exit_2(self):
        for args in (["web1"], ["web1", "--flavor", "nope"],
                     ["Bad_Name", "--flavor", "claude"], ["web1", "--flavor", "claude", "--ctid", "7"]):
            r = self.run_script(*args)
            self.assertEqual(r.returncode, 2, (args, r.stderr))
            self.assertEqual(self.result(r)["status"], "failed")

    def test_no_pct_and_no_pve_is_prerequisite_error(self):
        self.ssh_only()
        r = self.run_script("web1", "--flavor", "claude")
        self.assertEqual(r.returncode, 3)
        self.assertIn("--pve", r.stderr)

    def test_template_missing_gives_download_hint(self):
        (self.tmp / "templates").write_text("NAME SIZE\n")
        r = self.run_script("web1", "--flavor", "claude")
        self.assertEqual(r.returncode, 3)
        self.assertIn("pveam download", r.stderr)
        self.assertNotIn("pct create", self.calls())

    # --- local mode create ---------------------------------------------------------
    def test_local_create_options_and_result(self):
        r = self.run_script("web1", "--flavor", "claude", "--cores", "4", env={"FAKE_TS": "login-needed"})
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        self.assertIn(
            f"pct create 105 {TPL} --hostname web1 --unprivileged 1 --features nesting=1 "
            "--cores 4 --memory 2048 --rootfs local-lvm:16 --net0 name=eth0,bridge=vmbr0,ip=dhcp "
            "--onboot 1 --start 0", calls)
        self.assertIn("pct start 105", calls)
        self.assertIn("sudo ", calls)  # not root: sudo -n prefix
        res = self.result(r)
        self.assertEqual((res["status"], res["ctid"], res["name"], res["pve"], res["tailscale"]),
                         ("ok", "105", "web1", "local", "login-needed"))
        self.assertEqual(res["alerts"], "pending")
        self.assertIn("connect-enroll --server pi-connect --url https://satanas.tail79ff1.ts.net:8443 web1", r.stderr)
        self.assertNotIn("--server satanas", r.stderr)
        self.assertNotIn("register-hosts.sh", r.stderr)
        self.assertIn('paseo host add --label <routing-id> "tcp://<ct-tailscale-ip>:6767?password=', r.stderr)
        self.assertNotIn("--host", r.stderr.split("paseo host add", 1)[1].splitlines()[0])

    def snippet_validation_errors(self, r):
        import sys
        sys.path.insert(0, str(ROOT / "dot_local/share/fleet/lib"))
        try:
            import inventory
        finally:
            sys.path.pop(0)
        lines = r.stderr.splitlines()
        start = next(i for i, l in enumerate(lines) if "fleet inventory" in l) + 1
        entry = []
        for l in lines[start:]:
            if not l.startswith("       "):
                break
            entry.append(l[5:])  # 2-space indent: an entry under hosts:
        doc = "hosts:\n  other:\n    tailnet_name: other\n    site: dijon\n    kind: chezmoi-linux\n" \
              "    critical: false\n" + "\n".join(entry) + "\n"
        self.assertGreaterEqual(len(entry), 6, r.stderr)
        return inventory.validate(inventory.parse_yaml_subset(doc)), entry

    def test_inventory_snippet_validates_against_inventory_py(self):
        r = self.run_script("web1", "--flavor", "claude", "--ctid", "122")
        self.assertEqual(r.returncode, 0, r.stderr)
        errors, entry = self.snippet_validation_errors(r)
        self.assertEqual(errors, [])
        self.assertIn("    site: dijon", entry)
        self.assertIn("    critical: false", entry)

    def test_site_option(self):
        r = self.run_script("web1", "--flavor", "claude", "--ctid", "123", "--site", "nice")
        errors, entry = self.snippet_validation_errors(r)
        self.assertEqual(errors, [])
        self.assertIn("    site: nice", entry)
        r = self.run_script("web1", "--flavor", "claude", "--ctid", "123", "--site", "Nice City")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_connect_server_option_and_env(self):
        r = self.run_script("web1", "--flavor", "claude", "--ctid", "121", "--connect-server", "other-srv")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("connect-enroll --server other-srv --url", r.stderr)
        r = self.run_script("web1", "--flavor", "claude", "--ctid", "121", env={"CONNECT_SERVER": "env-srv"})
        self.assertIn("connect-enroll --server env-srv --url", r.stderr)
        r = self.run_script("web1", "--flavor", "claude", "--ctid", "121", "--connect-server", "bad name;x")
        self.assertEqual(r.returncode, 2, r.stderr)

    def test_tun_lines_appended_once_across_rerun(self):
        self.run_script("web1", "--flavor", "claude", "--ctid", "120")
        r = self.run_script("web1", "--flavor", "claude", "--ctid", "120")
        self.assertEqual(r.returncode, 0, r.stderr)
        text = (self.conf / "120.conf").read_text()
        self.assertEqual(text.count("lxc.cgroup2.devices.allow: c 10:200 rwm"), 1)
        self.assertEqual(text.count("lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file"), 1)

    def test_existing_hostname_resumes_without_second_create(self):
        (self.tmp / "cts").write_text("111 running  web1\n")
        r = self.run_script("web1", "--flavor", "claude")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("pct create", self.calls())
        self.assertEqual(self.result(r)["ctid"], "111")
        self.assertIn("resuming", r.stderr)

    def test_ctid_conflicting_with_existing_name_fails(self):
        (self.tmp / "cts").write_text("111 running  web1\n")
        r = self.run_script("web1", "--flavor", "claude", "--ctid", "112")
        self.assertEqual(r.returncode, 3)

    # --- ssh mode ----------------------------------------------------------------------
    def test_ssh_mode_drives_pve_host(self):
        self.ssh_only()
        r = self.run_script("web1", "--flavor", "claude", "--pve", "pve1")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        self.assertIn("ssh -o BatchMode=yes -o ConnectTimeout=10 root@pve1 ", calls)
        self.assertNotIn("root@pve1 sudo", calls)  # root: no sudo
        self.assertEqual(self.result(r)["pve"], "pve1")
        self.assertIn("pct create 105", calls)

    def test_ssh_mode_non_root_uses_sudo_and_env_host(self):
        self.ssh_only()
        r = self.run_script("web1", "--flavor", "claude", "--pve-user", "ops", env={"PASEO_PVE_HOST": "pve2"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("ops@pve2", self.calls())
        self.assertIn("sudo -n pct", self.calls().replace("\\ ", " "))

    # --- day 0 ---------------------------------------------------------------------------
    def test_day0_uses_installed_pct_bootstrap(self):
        key = self.tmp / "k.pub"
        key.write_text("ssh-ed25519 AAAAFAKE test\n")
        r = self.run_script("web1", "--flavor", "claude", "--user", "bob", "--ssh-key", str(key))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertRegex(self.calls(), r"pct-bootstrap 105 --user bob --no-postfix --ssh-key /tmp/\S+")

    def test_day0_falls_back_to_repo_copy_at_ref(self):
        (self.bin / "pct-bootstrap").unlink()
        self.pb.unlink()
        r = self.run_script("web1", "--flavor", "claude", "--ref", "v1.2.3")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("raw.githubusercontent.com/jsoyer/dotfiles/v1.2.3/dot_local/bin/executable_pct-bootstrap", self.calls())
        self.assertIn("105 --user agent --no-postfix", (self.tmp / "day0.log").read_text())
        self.assertIn("--ref v1.2.3", self.calls())

    # --- Tailscale key -----------------------------------------------------------------------
    def test_key_from_stdin_travels_on_stdin_only(self):
        r = self.run_script("web1", "--flavor", "claude", "--ts-authkey-stdin", stdin=KEY + "\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.tmp / "ct-stdin").read_text(), KEY + "\n")
        self.assertIn("--ts-authkey-stdin", self.calls())
        self.assert_no_leak(r, KEY)
        self.assertFalse((self.tmp / "curl-stdin").exists())  # (a) wins: OAuth not called

    def test_key_from_env_never_in_argv(self):
        r = self.run_script("web1", "--flavor", "claude", env={"TS_AUTHKEY": KEY})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.tmp / "ct-stdin").read_text(), KEY + "\n")
        self.assert_no_leak(r, KEY)

    def test_oauth_token_and_one_time_key_calls(self):
        r = self.run_script("web1", "--flavor", "claude", "--ts-tag", "tag:paseo-x")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        self.assertIn("secret-read op://Infra/Tailscale OAuth/client-id", calls)
        self.assertIn("secret-read op://Infra/Tailscale OAuth/client-secret", calls)
        sent = (self.tmp / "curl-stdin").read_text()
        self.assertIn('url = "https://api.tailscale.com/api/v2/oauth/token"', sent)
        self.assertIn(f'data = "client_id={CID}"', sent)
        self.assertIn(f'data = "client_secret={CSEC}"', sent)
        self.assertIn('data = "grant_type=client_credentials"', sent)
        self.assertIn('url = "https://api.tailscale.com/api/v2/tailnet/-/keys"', sent)
        self.assertIn(f'header = "Authorization: Bearer {TOK}"', sent)
        for frag in ('\\"reusable\\":false', '\\"ephemeral\\":false', '\\"preauthorized\\":true',
                     '\\"tags\\":[\\"tag:paseo-x\\"]', '\\"expirySeconds\\":3600'):
            self.assertIn(frag, sent)
        self.assertEqual((self.tmp / "ct-stdin").read_text(), OKEY + "\n")
        self.assertIn("--ts-authkey-stdin", calls)
        self.assert_no_leak(r, CSEC, TOK, OKEY)

    def test_no_key_available_means_login_needed(self):
        (self.tmp / "no-secrets").write_text("")
        r = self.run_script("web1", "--flavor", "claude", env={"FAKE_TS": "login-needed"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--ts-authkey-stdin", self.calls())
        self.assertEqual((self.tmp / "ct-stdin").read_text(), "")
        self.assertEqual(self.result(r)["tailscale"], "login-needed")
        self.assertIn("tailscale up", r.stderr)

    def test_result_carries_the_tag_state_from_the_bootstrap(self):
        for tag in ("ok", "pending", "failed"):
            r = self.run_script("web1", "--flavor", "claude", env={"FAKE_TAG": tag})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(self.result(r)["tag"], tag)
        self.assertIn("--ts-tag tag:paseo-ct", self.calls())

    def test_pending_tag_prints_a_next_step(self):
        r = self.run_script("web1", "--flavor", "claude", env={"FAKE_TAG": "pending"})
        self.assertIn("admin console", r.stderr)
        self.assertIn("Edit ACL tags", r.stderr)
        self.assertIn("tag:paseo-ct", r.stderr)
        self.assertNotIn("advertise-tags", r.stderr)
        self.assertNotIn("upgrade", r.stderr)

    def test_pending_password_is_carried_and_printed(self):
        r = self.run_script("web1", "--flavor", "claude", env={"FAKE_PW": "pending"})
        self.assertEqual(self.result(r)["pw"], "pending")
        self.assertIn("paseo daemon set-password", r.stderr)
        ok = self.run_script("web1", "--flavor", "claude")
        self.assertEqual(self.result(ok)["pw"], "ok")
        self.assertNotIn("0c.", ok.stderr)

    def test_bootstrap_staged_in_private_dir_and_cleaned(self):
        r = self.run_script("web1", "--flavor", "claude", "--ts-authkey-stdin", stdin=KEY + "\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = [ln for ln in self.calls().splitlines() if ln.startswith("pct exec")]
        stage = [ln for ln in lines if "mktemp -d /var/tmp/paseo-bs.XXXXXX" in ln]
        self.assertEqual(len(stage), 1)
        for frag in ('chown root:"$g" "$d"', "chmod 0750", "chmod 0640", 'cat > "$f"'):
            self.assertIn(frag, stage[0])
        self.assertNotIn("/tmp/bootstrap-paseo-ct.sh", self.calls())
        path = "/var/tmp/paseo-bs.Ab12Cd/bootstrap-paseo-ct.sh"
        self.assertTrue(any(f"-u agent bash {path}" in ln for ln in lines))
        self.assertTrue(any(ln.endswith(f"rm -f -- {path}") for ln in lines))
        self.assertTrue(any(ln.endswith("rmdir -- /var/tmp/paseo-bs.Ab12Cd") for ln in lines))
        self.assertNotIn("rm" + " -rf", self.calls())
        self.assert_no_leak(r, KEY)

    def test_unexpected_staged_path_fails(self):
        r = self.run_script("web1", "--flavor", "claude", env={"FAKE_STAGE_PATH": "/tmp/evil.sh"})
        self.assertEqual(r.returncode, 4)

    # --- existing CT: nesting, --adopt, duplicates, user detection ------------------
    def existing(self, *extra):
        (self.tmp / "cts").write_text("111 running  web1\n" + "".join(extra))

    def test_existing_ct_without_nesting_gets_it_merged_and_rebooted_once(self):
        self.existing()
        (self.tmp / "features").write_text("features: keyctl=1,fuse=1\n")
        r = self.run_script("web1", "--flavor", "claude")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual((self.tmp / "features-set").read_text().strip(), "keyctl=1,fuse=1,nesting=1")
        self.assertEqual(self.calls().splitlines().count("pct reboot 111"), 1)

    def test_existing_ct_with_nesting_and_tun_is_left_alone(self):
        self.existing()
        (self.conf / "111.conf").write_text(
            "lxc.cgroup2.devices.allow: c 10:200 rwm\n"
            "lxc.mount.entry: /dev/net/tun dev/net/tun none bind,create=file\n")
        r = self.run_script("web1", "--flavor", "claude")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("pct set", self.calls())
        self.assertNotIn("pct reboot", self.calls())

    def test_adopt_missing_ct_lists_closest_names(self):
        self.existing("112 stopped  web2\n", "113 stopped  db\n")
        r = self.run_script("web9", "--flavor", "claude", "--adopt")
        self.assertEqual(r.returncode, 3)
        self.assertIn("no CT named web9", r.stderr)
        self.assertIn("web1(111)", r.stderr)
        self.assertIn("without --adopt", r.stderr)
        self.assertNotIn("pct create", self.calls())

    def test_without_adopt_creating_a_new_ct_is_logged_loudly(self):
        r = self.run_script("web1", "--flavor", "claude")
        self.assertIn("no CT named web1: creating a NEW one (id 105)", r.stderr)

    def test_duplicate_hostname_always_exit_3(self):
        self.existing("112 stopped  web1\n")
        for extra in ([], ["--adopt"]):
            r = self.run_script("web1", "--flavor", "claude", *extra)
            self.assertEqual(r.returncode, 3)
            self.assertIn("111", r.stderr)
            self.assertIn("112", r.stderr)
            self.assertIn("--ctid", r.stderr)
        self.assertNotIn("pct create", self.calls())

    def test_adopt_detects_the_single_admin_user(self):
        self.existing()
        (self.tmp / "passwd").write_text(
            "root:x:0:0::/root:/bin/bash\nalice:x:1000:1000::/home/alice:/bin/bash\n"
            "bob:x:1001:1001::/home/bob:/bin/bash\nnobody:x:65534:65534::/:/usr/sbin/nologin\n")
        (self.tmp / "groups.alice").write_text("alice sudo\n")
        r = self.run_script("web1", "--flavor", "claude", "--adopt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("using the existing admin user 'alice'", r.stderr)
        self.assertIn("pct-bootstrap 111 --user alice", self.calls())
        self.assertIn("-u alice bash /var/tmp/paseo-bs.", self.calls())
        self.assertNotIn("--user agent", self.calls())

    def test_adopt_detects_nopasswd_sudo_user(self):
        self.existing()
        (self.tmp / "passwd").write_text("carol:x:1000:1000::/home/carol:/bin/bash\n")
        (self.tmp / "nopasswd.carol").write_text("")
        r = self.run_script("web1", "--flavor", "claude", "--adopt")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("pct-bootstrap 111 --user carol", self.calls())

    def test_adopt_with_several_or_no_admin_exits_2(self):
        self.existing()
        (self.tmp / "passwd").write_text("a:x:1000:1000::/h:/bin/bash\nb:x:1001:1001::/h:/bin/bash\n")
        (self.tmp / "groups.a").write_text("a sudo\n")
        (self.tmp / "groups.b").write_text("b wheel\n")
        r = self.run_script("web1", "--flavor", "claude", "--adopt")
        self.assertEqual(r.returncode, 2)
        self.assertIn("2 candidates: a b", r.stderr)
        self.assertIn("--user", r.stderr)
        (self.tmp / "passwd").write_text("a:x:1000:1000::/h:/bin/bash\n")
        (self.tmp / "groups.a").write_text("a users\n")
        r = self.run_script("web1", "--flavor", "claude", "--adopt")
        self.assertEqual(r.returncode, 2)
        self.assertIn("0 candidates", r.stderr)
        self.assertNotIn("pct-bootstrap", self.calls())

    def test_adopt_with_explicit_user_skips_detection(self):
        self.existing()
        r = self.run_script("web1", "--flavor", "claude", "--adopt", "--user", "dave")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("getent passwd", self.calls())
        self.assertIn("pct-bootstrap 111 --user dave", self.calls())

    def test_without_adopt_default_user_stays_agent(self):
        self.existing()
        r = self.run_script("web1", "--flavor", "claude")
        self.assertIn("pct-bootstrap 111 --user agent", self.calls())

    # --- bootstrap exit codes --------------------------------------------------------------------
    def test_bootstrap_exit_3_maps_to_prerequisite(self):
        r = self.run_script("web1", "--flavor", "claude", env={"FAKE_BS_RC": "3"})
        self.assertEqual(r.returncode, 3)
        self.assertIn("prerequisite", r.stderr)
        self.assertIn("SAME command", r.stderr)
        res = self.result(r)
        self.assertEqual((res["status"], res["step"], res["ctid"]), ("failed", "5", "105"))

    def test_bootstrap_exit_4_maps_to_step_failed(self):
        r = self.run_script("web1", "--flavor", "claude", env={"FAKE_BS_RC": "4"})
        self.assertEqual(r.returncode, 4)
        self.assertIn("Re-run the SAME command", r.stderr)
        self.assertEqual(self.result(r)["status"], "failed")

    # --- post-enroll / dry-run ---------------------------------------------------------------------
    def test_post_enroll_runs_alert_steps_in_ct(self):
        r = self.run_script("web1", "--flavor", "claude", "--post-enroll")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("agent-alert --install-system && agent-alert --test", self.calls())
        self.assertEqual(self.result(r)["alerts"], "ok")
        self.assertNotIn("connect-enroll --server", r.stderr)

    def test_dry_run_changes_nothing_and_masks_secrets(self):
        r = self.run_script("web1", "--flavor", "claude", "--ts-authkey-stdin", "--dry-run", stdin=KEY + "\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        for forbidden in ("pct create", "pct start", "pct exec", "pct-bootstrap 105", "curl"):
            self.assertNotIn(forbidden, calls)
        self.assertFalse((self.tmp / "cts").read_text().strip() if (self.tmp / "cts").exists() else "")
        self.assertEqual(list(self.conf.iterdir()), [])
        self.assertIn("+ [local] pct create 105", r.stderr)
        self.assertIn("key: not shown", r.stderr)
        self.assert_no_leak(r, KEY)
        self.assertRegex(r.stdout, RESULT_RE)

    # --- store the daemon password in 1Password (admin workstation, opt-in) ------------
    PW = "FAKE-DAEMON-PW-0123456789abcdefghijklmnop"

    def store(self, *extra, env=None):
        (self.tmp / "cts").write_text("111 running  web1\n")
        e = {"FAKE_PW": self.PW}
        e.update(env or {})
        return self.run_script("web1", "--flavor", "claude", "--store-password", *extra, env=e)

    def test_store_password_reads_the_root_copy_and_creates_item_from_stdin(self):
        r = self.store()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.result(r)["step"], "7")
        calls = self.calls()
        self.assertIn("pct exec 111 -- cat /etc/paseo/daemon.password", calls)
        self.assertIn("op item create --vault Infra -", calls)
        tpl = (self.tmp / "op-stdin").read_text()
        self.assertIn('"title":"Paseo daemon web1"', tpl)
        self.assertIn('"label":"password"', tpl)
        self.assertIn(self.PW, tpl)
        self.assert_no_leak(r, self.PW)
        self.assertNotIn("pct create", calls)
        self.assertNotIn("bootstrap-paseo-ct", calls)
        self.assertFalse((self.tmp / "copy-purged").exists(), "no purge without the flag")

    def test_store_password_is_idempotent(self):
        (self.tmp / "op-exists").write_text(self.PW + "\n")
        r = self.store()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("op item create", self.calls())
        self.assertIn("already", r.stderr)
        self.assertFalse((self.tmp / "copy-purged").exists())

    def test_purge_deletes_the_copy_only_after_the_vault_value_matches(self):
        r = self.store("--purge-password-copy")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("op item get Paseo daemon web1 --vault Infra --fields label=password --reveal", self.calls())
        self.assertIn("pct exec 111 -- rm -f -- /etc/paseo/daemon.password", self.calls())
        self.assertTrue((self.tmp / "copy-purged").exists())
        self.assert_no_leak(r, self.PW)

    def test_purge_after_an_earlier_store_when_the_value_matches(self):
        (self.tmp / "op-exists").write_text(self.PW + "\n")
        r = self.store("--purge-password-copy")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("op item create", self.calls())
        self.assertTrue((self.tmp / "copy-purged").exists())

    def test_purge_refused_when_the_vault_value_differs(self):
        (self.tmp / "op-exists").write_text(self.PW + "\n")
        (self.tmp / "op-mismatch").write_text("")
        r = self.store("--purge-password-copy")
        self.assertEqual(r.returncode, 4)
        self.assertFalse((self.tmp / "copy-purged").exists())
        self.assert_no_leak(r, self.PW, "something-else")

    def test_purge_needs_store_password(self):
        r = self.run_script("web1", "--flavor", "claude", "--purge-password-copy")
        self.assertEqual(r.returncode, 2)

    def test_store_password_dry_run_calls_nothing(self):
        r = self.store("--dry-run", "--purge-password-copy")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = self.calls()
        self.assertNotIn("op ", calls)
        self.assertNotIn("daemon.password", calls)
        self.assert_no_leak(r, self.PW)

    def test_store_password_refused_with_connect_or_service_token(self):
        for var in ("OP_CONNECT_TOKEN", "OP_SERVICE_ACCOUNT_TOKEN"):
            r = self.store(env={var: "x"})
            self.assertEqual(r.returncode, 3, r.stderr)
            self.assertNotIn("op item create", self.calls())

    def test_store_password_needs_an_existing_ct(self):
        r = self.run_script("web1", "--flavor", "claude", "--store-password")
        self.assertEqual(r.returncode, 3)
        self.assertNotIn("pct create", self.calls())

    def test_store_password_without_the_copy_fails_cleanly(self):
        (self.tmp / "no-env").write_text("")
        r = self.store()
        self.assertEqual(r.returncode, 4)
        self.assertNotIn("op item create", self.calls())

    def test_op_failure_is_reported_without_the_value_and_keeps_the_copy(self):
        r = self.store("--purge-password-copy", env={"FAKE_OP_RC": "1"})
        self.assertEqual(r.returncode, 4)
        self.assert_no_leak(r, self.PW)
        self.assertFalse((self.tmp / "copy-purged").exists())

    def test_next_steps_list_the_store_password_step(self):
        r = self.run_script("web1", "--flavor", "claude")
        self.assertIn("--store-password --purge-password-copy", r.stderr)


if __name__ == "__main__":
    unittest.main()
