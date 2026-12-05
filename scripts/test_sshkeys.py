#!/usr/bin/env python3
"""sshkeys: authorized_keys manager (local and --host through a fake ssh).

Everything runs against temp HOME dirs with fake fzf/ssh/curl/op executables on
PATH and ssh-keygen-generated throwaway keys. Python 3.9-compatible, stdlib only.
"""

import glob
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_sshkeys"

FAKE_FZF = """#!/bin/sh
# Output the stdin lines containing any pattern of $FAKE_FZF_PICK (one per line).
cat > "$FAKE_FZF_SEEN"
[ -n "${FAKE_FZF_PICK:-}" ] || exit 130
printf '%s\\n' "$FAKE_FZF_PICK" | while IFS= read -r pat; do
  grep -F -- "$pat" "$FAKE_FZF_SEEN"
done
exit 0
"""

FAKE_SSH = """#!/bin/sh
# Log argv, then run the last argument as the remote command with HOME=$REMOTE_HOME.
echo "$*" >> "$SSH_LOG"
for a; do last=$a; done
HOME="$REMOTE_HOME" exec sh -c "$last"
"""

FAKE_CURL = """#!/bin/sh
echo "$*" >> "$CURL_LOG"
cat "$FAKE_GH_KEYS"
"""

FAKE_OP = """#!/bin/sh
echo "$*" >> "$OP_LOG"
cat "$FAKE_OP_VALUE"
"""

CORE_TOOLS = (
    "bash sh sed awk grep cat cut tr wc tail dirname mktemp mkdir chmod cp mv rm date "
    "ssh-keygen head sort uniq"
).split()


def write_exec(path, body):
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class Key:
    """A throwaway ed25519 key pair."""

    def __init__(self, directory, name, comment):
        base = Path(directory) / name
        subprocess.run(
            [
                "ssh-keygen",
                "-q",
                "-t",
                "ed25519",
                "-N",
                "",
                "-C",
                comment,
                "-f",
                str(base),
            ],
            check=True,
        )
        self.pub_path = Path(str(base) + ".pub")
        self.private_path = base
        self.line = self.pub_path.read_text().strip()
        self.blob = self.line.split()[1]
        self.comment = comment


class SshkeysCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="sshkeys-"))
        self.addCleanup(shutil.rmtree, str(self.tmp), True)
        self.home = self.tmp / "home"
        self.remote = self.tmp / "remote"
        self.keys = self.tmp / "keys"
        self.stubs = self.tmp / "stubs"
        for d in (self.home, self.remote, self.keys, self.stubs):
            d.mkdir()
        self.ssh_dir = self.home / ".ssh"
        self.ak = self.ssh_dir / "authorized_keys"
        self.remote_ak = self.remote / ".ssh" / "authorized_keys"
        write_exec(self.stubs / "fzf", FAKE_FZF)
        write_exec(self.stubs / "ssh", FAKE_SSH)
        write_exec(self.stubs / "curl", FAKE_CURL)
        write_exec(self.stubs / "op", FAKE_OP)
        self.logs = {n: self.tmp / (n + ".log") for n in ("ssh", "curl", "op")}
        for p in self.logs.values():
            p.write_text("")
        self.fzf_seen = self.tmp / "fzf.seen"
        self.gh_keys = self.tmp / "gh.keys"
        self.op_value = self.tmp / "op.value"

    # -- helpers
    def key(self, name, comment):
        return Key(self.keys, name, comment)

    def env(self, **extra):
        env = {
            k: v
            for k, v in os.environ.items()
            if k not in ("SSH_AUTH_SOCK", "SSH_USER_AUTH", "SSHKEYS_FZF")
        }
        env.update(
            HOME=str(self.home),
            PATH=str(self.stubs) + os.pathsep + os.environ["PATH"],
            SSHKEYS_FZF=str(self.stubs / "fzf"),
            FAKE_FZF_SEEN=str(self.fzf_seen),
            SSH_LOG=str(self.logs["ssh"]),
            CURL_LOG=str(self.logs["curl"]),
            OP_LOG=str(self.logs["op"]),
            REMOTE_HOME=str(self.remote),
            FAKE_GH_KEYS=str(self.gh_keys),
            FAKE_OP_VALUE=str(self.op_value),
        )
        env.update(extra)
        return env

    def run_cmd(self, *args, stdin="", **env):
        return subprocess.run(
            ["bash", str(SCRIPT)] + list(args),
            input=stdin,
            capture_output=True,
            text=True,
            env=self.env(**env),
            timeout=60,
        )

    def put(self, path, *lines):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(line + "\n" for line in lines))

    def fps(self, path):
        out = subprocess.run(
            ["ssh-keygen", "-lf", str(path)], capture_output=True, text=True
        ).stdout
        return [line.split()[1] for line in out.splitlines()]

    # -- ls
    def test_ls_markers(self):
        a = self.key("a", "alice@laptop")
        f = self.key("f", "fleet-master-box")
        self.put(
            self.ak,
            "# a comment",
            "",
            a.line,
            'restrict,command="/bin/true" ' + self.key("r", "robot").line,
            f.line,
        )
        r = self.run_cmd("ls")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = r.stdout.splitlines()
        self.assertIn("SHA256:", r.stdout)
        self.assertIn("[restricted]", [x for x in rows if "robot" in x][0])
        self.assertIn("[managed]", [x for x in rows if "fleet-master-box" in x][0])
        self.assertNotIn("[", [x for x in rows if "alice@laptop" in x][0])

    def test_ls_empty(self):
        r = self.run_cmd("ls")
        self.assertEqual(r.returncode, 0)
        self.assertIn("no keys", r.stdout)

    def test_ls_session_key_managed(self):
        a = self.key("a", "session-key")
        b = self.key("b", "other-key")
        self.put(self.ak, a.line, b.line)
        auth = self.tmp / "ssh_user_auth"
        auth.write_text("publickey " + " ".join(a.line.split()[:2]) + "\n")
        r = self.run_cmd("ls", SSH_USER_AUTH=str(auth))
        rows = r.stdout.splitlines()
        self.assertIn("[managed]", [x for x in rows if "session-key" in x][0])
        self.assertNotIn("[managed]", [x for x in rows if "other-key" in x][0])

    # -- add
    def test_add_from_file_creates_file_with_modes(self):
        k = self.key("k", "new@host")
        r = self.run_cmd("add", "--yes", str(k.pub_path))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 key(s) to add", r.stdout)
        self.assertEqual(self.ak.read_text().strip(), k.line)
        self.assertEqual(stat.S_IMODE(self.ak.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.ssh_dir.stat().st_mode), 0o700)

    def test_add_from_stdin_with_backup(self):
        old = self.key("o", "old")
        new = self.key("n", "new")
        self.put(self.ak, old.line)
        r = self.run_cmd("add", "--yes", stdin=new.line + "\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            self.fps(self.ak), self.fps(old.pub_path) + self.fps(new.pub_path)
        )
        baks = glob.glob(str(self.ak) + ".bak-*")
        self.assertEqual(len(baks), 1)
        self.assertEqual(Path(baks[0]).read_text().strip(), old.line)
        self.assertEqual(stat.S_IMODE(self.ak.stat().st_mode), 0o600)

    def test_add_appends_after_missing_trailing_newline(self):
        old = self.key("o", "old")
        new = self.key("n", "new")
        self.ssh_dir.mkdir()
        self.ak.write_text(old.line)
        r = self.run_cmd("add", "--yes", str(new.pub_path))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.ak.read_text().splitlines()), 2)

    def test_add_gh_source(self):
        k = self.key("k", "ghkey")
        self.gh_keys.write_text(k.line + "\n")
        r = self.run_cmd("add", "--yes", "gh:someuser")
        self.assertEqual(r.returncode, 0, r.stderr)
        curl_log = self.logs["curl"].read_text()
        self.assertIn("https://github.com/someuser.keys", curl_log)
        self.assertIn("-fsSL", curl_log)
        self.assertIn(k.blob, self.ak.read_text())

    def test_add_gh_rejects_bad_user(self):
        r = self.run_cmd("add", "--yes", "gh:bad/user")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(self.logs["curl"].read_text(), "")

    def test_add_op_source(self):
        k = self.key("k", "opkey")
        self.op_value.write_text(k.line + "\n")
        r = self.run_cmd("add", "--yes", "op://vault/item/pub")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("read op://vault/item/pub", self.logs["op"].read_text())
        self.assertIn(k.blob, self.ak.read_text())

    def test_add_op_falls_back_to_secret_read(self):
        k = self.key("k", "srkey")
        self.op_value.write_text(k.line + "\n")
        write_exec(self.stubs / "secret-read", "#!/bin/sh\ncat '%s'\n" % self.op_value)
        (self.stubs / "op").unlink()
        # The host may have a real `op`: restrict PATH to stubs + core tools.
        core = self.tmp / "core"
        core.mkdir()
        for tool in CORE_TOOLS:
            found = shutil.which(tool)
            if found:
                os.symlink(found, str(core / tool))
        path = str(self.stubs) + os.pathsep + str(core)
        r = self.run_cmd("add", "--yes", "op://v/i/f", PATH=path)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(k.blob, self.ak.read_text())

    def test_add_rejects_invalid_line_but_keeps_valid(self):
        k = self.key("k", "good")
        r = self.run_cmd("add", "--yes", stdin="this is not a key\n" + k.line + "\n")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("1 invalid line(s) rejected", r.stderr)
        self.assertEqual(self.ak.read_text().strip(), k.line)

    def test_add_only_invalid_is_validation_error(self):
        r = self.run_cmd("add", "--yes", stdin="garbage\n")
        self.assertEqual(r.returncode, 2)
        self.assertFalse(self.ak.exists())

    def test_add_rejects_private_key(self):
        k = self.key("k", "priv")
        r = self.run_cmd("add", "--yes", str(k.private_path))
        self.assertEqual(r.returncode, 2)
        self.assertIn("private key", r.stderr)
        self.assertFalse(self.ak.exists())

    def test_add_duplicate_by_fingerprint_skipped(self):
        k = self.key("k", "orig")
        self.put(self.ak, k.line)
        renamed = " ".join(k.line.split()[:2]) + " other-comment"
        r = self.run_cmd("add", "--yes", stdin=renamed + "\n")
        self.assertEqual(r.returncode, 1)
        self.assertIn("duplicate", r.stderr)
        self.assertEqual(self.ak.read_text().strip(), k.line)
        self.assertEqual(glob.glob(str(self.ak) + ".bak-*"), [])

    def test_add_requires_yes_without_tty(self):
        k = self.key("k", "x")
        r = self.run_cmd("add", str(k.pub_path))
        self.assertEqual(r.returncode, 2)
        self.assertIn("--yes", r.stderr)
        self.assertFalse(self.ak.exists())

    # -- rm
    def test_rm_selected_key(self):
        a, b = self.key("a", "keep-me"), self.key("b", "drop-me")
        self.put(self.ak, "# header", a.line, b.line)
        r = self.run_cmd("rm", "--yes", FAKE_FZF_PICK="drop-me")
        self.assertEqual(r.returncode, 0, r.stderr)
        content = self.ak.read_text()
        self.assertIn(a.blob, content)
        self.assertNotIn(b.blob, content)
        self.assertIn("# header", content)
        self.assertEqual(len(glob.glob(str(self.ak) + ".bak-*")), 1)
        self.assertEqual(stat.S_IMODE(self.ak.stat().st_mode), 0o600)

    def test_rm_fleet_master_never_offered_nor_removed(self):
        a = self.key("a", "mine")
        f = self.key("f", "fleet-master-x")
        self.put(self.ak, a.line, f.line)
        r = self.run_cmd("rm", "--yes", FAKE_FZF_PICK="fleet-master")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("fleet-master", self.fzf_seen.read_text())
        self.assertIn("mine", self.fzf_seen.read_text())
        self.assertIn(f.blob, self.ak.read_text())

    def test_rm_refuses_to_remove_last_keys(self):
        a = self.key("a", "only")
        self.put(self.ak, a.line)
        r = self.run_cmd("rm", "--yes", FAKE_FZF_PICK="only")
        self.assertEqual(r.returncode, 2)
        self.assertIn("without any key", r.stderr)
        self.assertIn(a.blob, self.ak.read_text())

    def test_rm_all_nonmanaged_ok_when_managed_remains(self):
        a = self.key("a", "mine")
        f = self.key("f", "fleet-master-x")
        self.put(self.ak, a.line, f.line)
        r = self.run_cmd("rm", "--yes", FAKE_FZF_PICK="mine")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.ak.read_text().strip(), f.line)

    def test_rm_nothing_selected(self):
        a, b = self.key("a", "a1"), self.key("b", "b1")
        self.put(self.ak, a.line, b.line)
        r = self.run_cmd("rm", "--yes")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(self.ak.read_text().splitlines()), 2)

    def test_rm_numbered_fallback_without_fzf(self):
        a, b = self.key("a", "first"), self.key("b", "second")
        self.put(self.ak, a.line, b.line)
        r = self.run_cmd("rm", "--yes", stdin="2\n", SSHKEYS_FZF="no-such-fzf-binary")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("numbers to remove", r.stderr)
        self.assertEqual(self.ak.read_text().strip(), a.line)

    def test_rm_without_yes_nontty_refused(self):
        a, b = self.key("a", "a1"), self.key("b", "b1")
        self.put(self.ak, a.line, b.line)
        r = self.run_cmd("rm", FAKE_FZF_PICK="a1")
        self.assertEqual(r.returncode, 2)
        self.assertEqual(len(self.ak.read_text().splitlines()), 2)

    def test_file_override(self):
        a, b = self.key("a", "a1"), self.key("b", "b1")
        alt = self.tmp / "alt_keys"
        self.put(alt, a.line, b.line)
        r = self.run_cmd("rm", "--yes", "--file", str(alt), FAKE_FZF_PICK="a1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(alt.read_text().strip(), b.line)

    # -- remote
    def test_remote_ls(self):
        a = self.key("a", "remote-one")
        self.put(self.remote_ak, a.line)
        r = self.run_cmd("ls", "--host", "me@box")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("remote-one", r.stdout)
        self.assertIn("BatchMode=yes me@box", self.logs["ssh"].read_text())

    def test_remote_add_no_key_material_in_argv(self):
        k = self.key("k", "remote-new")
        r = self.run_cmd("add", "--yes", "--host", "me@box", str(k.pub_path))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(k.blob, self.remote_ak.read_text())
        self.assertNotIn(k.blob, self.logs["ssh"].read_text())
        self.assertEqual(stat.S_IMODE(self.remote_ak.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.remote_ak.parent.stat().st_mode), 0o700)

    def test_remote_add_makes_remote_backup(self):
        old, new = self.key("o", "old"), self.key("n", "new")
        self.put(self.remote_ak, old.line)
        r = self.run_cmd("add", "--yes", "--host", "h", str(new.pub_path))
        self.assertEqual(r.returncode, 0, r.stderr)
        baks = glob.glob(str(self.remote_ak) + ".bak-*")
        self.assertEqual(len(baks), 1)
        self.assertEqual(Path(baks[0]).read_text().strip(), old.line)
        self.assertEqual(glob.glob(str(self.remote_ak) + ".tmp.*"), [])

    def test_remote_rm_and_host_lockout_protection(self):
        mine = self.key("id_ed25519", "my-laptop")
        other = self.key("o", "someone-else")
        self.ssh_dir.mkdir()
        shutil.copy(str(mine.pub_path), str(self.ssh_dir / "id_ed25519.pub"))
        self.put(self.remote_ak, mine.line, other.line)
        # My own key is protected: not offered, pick ignored.
        r = self.run_cmd("rm", "--yes", "--host", "h", FAKE_FZF_PICK="my-laptop")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn("my-laptop", self.fzf_seen.read_text())
        self.assertIn(mine.blob, self.remote_ak.read_text())
        # Another key can be removed.
        r = self.run_cmd("rm", "--yes", "--host", "h", FAKE_FZF_PICK="someone-else")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn(other.blob, self.remote_ak.read_text())
        self.assertNotIn(other.blob, self.logs["ssh"].read_text())

    def test_remote_force_lifts_lockout_but_not_fleet_master(self):
        mine = self.key("id_ed25519", "my-laptop")
        fleet = self.key("f", "fleet-master-z")
        other = self.key("o", "someone-else")
        self.ssh_dir.mkdir()
        shutil.copy(str(mine.pub_path), str(self.ssh_dir / "id_ed25519.pub"))
        self.put(self.remote_ak, mine.line, fleet.line, other.line)
        r = self.run_cmd(
            "rm", "--yes", "--force", "--host", "h", FAKE_FZF_PICK="my-laptop"
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        seen = self.fzf_seen.read_text()
        self.assertIn("my-laptop", seen)
        self.assertNotIn("fleet-master", seen)
        content = self.remote_ak.read_text()
        self.assertNotIn(mine.blob, content)
        self.assertIn(fleet.blob, content)
        self.assertIn(other.blob, content)

    # -- misc
    def test_unknown_command_and_help(self):
        self.assertEqual(self.run_cmd("bogus").returncode, 2)
        self.assertEqual(self.run_cmd("--nope").returncode, 2)
        h = self.run_cmd("--help")
        self.assertEqual(h.returncode, 0)
        self.assertIn("Usage:", h.stdout)

    def test_menu_without_tty_is_usage_error(self):
        self.assertEqual(self.run_cmd().returncode, 2)

    def test_host_option_injection_rejected(self):
        self.assertEqual(self.run_cmd("ls", "--host", "-oProxyCommand=x").returncode, 2)


if __name__ == "__main__":
    unittest.main()
