#!/usr/bin/env python3
"""vault-git-backup: commit-only backup of a LiveSync vault to its own GitHub repo.

Real `git` against local bare repositories used as `origin`; `git` itself is wrapped
(argv + GIT_SSH_COMMAND logged, optional race hook before `push`), `agent-alert`,
`systemctl` and `ssh` are fakes in a sandbox PATH. Nothing here touches the network.
Python 3.9 compatible.
"""

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dot_local/bin/executable_vault-git-backup"
SHARE_SRC = ROOT / "dot_local/share/livesync-cli"
REAL_GIT = shutil.which("git") or "/usr/bin/git"

PASS = "TEST-couch-password-4711"
PHRASE = "TEST-passphrase-0815"

FAKE_GIT = r"""#!/bin/bash
printf '%s ||| SSH=%s\n' "$*" "${GIT_SSH_COMMAND:-}" >> "$VBT_GITLOG"
case " $* " in
  *" push "*)
    if [ -n "${VBT_RACE:-}" ] && [ -f "$VBT_RACE" ]; then bash "$VBT_RACE"; rm -f "$VBT_RACE"; fi ;;
esac
if [ -n "${VBT_FAIL:-}" ]; then
  case " $* " in *"$VBT_FAIL"*) echo "fatal: forced failure" >&2; exit 128 ;; esac
fi
exec "$VBT_REALGIT" "$@"
"""

FAKE_ALERT = r"""#!/bin/bash
for a in "$@"; do printf '%s\x1f' "$a" >> "$VBT_ALERTLOG"; done
printf '\n' >> "$VBT_ALERTLOG"
"""

FAKE_SSH = r"""#!/bin/bash
echo "$*" >> "$VBT_SSHLOG"
exit 255
"""

FAKE_SYSTEMCTL = r"""#!/bin/bash
echo "$*" >> "$VBT_SYSLOG"
wants="$HOME/.config/systemd/user/timers.target.wants"
case " $* " in
  *" enable "*)  mkdir -p "$wants"; ln -sf "$HOME/.config/systemd/user/vault-git-backup@.timer" "$wants/${@: -1}" ;;
  *" disable "*) rm -f "$wants/${@: -1}" ;;
esac
exit 0
"""

SYSTEM_TOOLS = ("bash sh env cat grep sed awk date mkdir rm cp mv ln ls touch tr sort head tail cut wc "
                "sleep dirname basename mktemp python3 kill chmod cmp readlink tar install uname "
                "rmdir tee uniq expr true false test find comm xargs flock od hostname").split()


def sh_which(name):
    return shutil.which(name)


class Box:
    """One sandbox: HOME, fake bin dir, origins, vaults."""

    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="vbt-"))
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.logs = self.tmp / "logs"
        for d in (self.home, self.bin, self.logs, self.tmp / "origins", self.tmp / "vaults"):
            d.mkdir(parents=True)
        self.gitlog = self.logs / "git.log"
        self.alertlog = self.logs / "alert.log"
        self.syslog = self.logs / "systemctl.log"
        self.sshlog = self.logs / "ssh.log"
        for p in (self.gitlog, self.alertlog, self.syslog, self.sshlog):
            p.write_text("")
        self.gitconfig = self.tmp / "gitconfig"
        self.gitconfig.write_text(
            "[init]\n\tdefaultBranch = main\n"
            '[url "/nonexistent-vbt/"]\n\tinsteadOf = https://h/\n\tinsteadOf = git@h:\n')
        for name, body in (("git", FAKE_GIT), ("agent-alert", FAKE_ALERT), ("ssh", FAKE_SSH),
                           ("systemctl", FAKE_SYSTEMCTL)):
            f = self.bin / name
            f.write_text(body)
            f.chmod(0o755)
        for tool in SYSTEM_TOOLS:
            real = sh_which(tool)
            if real and not (self.bin / tool).exists():
                (self.bin / tool).symlink_to(real)
        self.share = self.home / ".local/share/livesync-cli"
        self.share.mkdir(parents=True)
        for f in ("vault-gitignore", "vault-git-backup@.service", "vault-git-backup@.timer"):
            if (SHARE_SRC / f).exists():
                shutil.copy(SHARE_SRC / f, self.share / f)
        self.state = self.home / ".local/state/livesync-cli"
        self.conf = self.home / ".config/livesync-cli"

    def cleanup(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    # --- environments -----------------------------------------------------------
    def env(self, **extra):
        e = {
            "HOME": str(self.home), "PATH": str(self.bin), "LC_ALL": "C.UTF-8",
            "GIT_CONFIG_GLOBAL": str(self.gitconfig), "GIT_CONFIG_NOSYSTEM": "1",
            "VBT_GITLOG": str(self.gitlog), "VBT_ALERTLOG": str(self.alertlog),
            "VBT_SYSLOG": str(self.syslog), "VBT_SSHLOG": str(self.sshlog),
            "VBT_REALGIT": REAL_GIT, "VAULT_BACKUP_ALLOW_LOCAL": "1",
        }
        e.update(extra)
        return e

    def genv(self):
        e = dict(os.environ)
        e.update({
            "HOME": str(self.home), "GIT_CONFIG_GLOBAL": str(self.gitconfig), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Human", "GIT_AUTHOR_EMAIL": "human@example.invalid",
            "GIT_COMMITTER_NAME": "Human", "GIT_COMMITTER_EMAIL": "human@example.invalid",
        })
        return e

    def git(self, *args, cwd=None, check=True, env=None):
        r = subprocess.run([REAL_GIT] + list(args), cwd=str(cwd) if cwd else None,
                           env=env or self.genv(), capture_output=True, text=True)
        if check and r.returncode != 0:
            raise AssertionError("git %s failed: %s" % (" ".join(args), r.stderr))
        return r

    # --- fixtures ---------------------------------------------------------------
    def origin(self, name, files, authors=None):
        bare = self.tmp / "origins" / (name + ".git")
        self.git("init", "-q", "--bare", "-b", "main", str(bare))
        work = self.tmp / ("seed-" + name)
        self.git("clone", "-q", str(bare), str(work))
        self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=work)
        self.write_tree(work, files)
        self.git("add", "-A", cwd=work)
        self.git("commit", "-q", "-m", "seed", cwd=work)
        self.git("push", "-q", "origin", "HEAD:main", cwd=work)
        return bare

    def write_tree(self, base, files):
        for rel, content in files.items():
            p = Path(base) / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content)

    def instance(self, name, vault_files, mode="daemon", passphrase=PHRASE, password=PASS):
        vault = self.tmp / "vaults" / name
        vault.mkdir(parents=True, exist_ok=True)
        self.write_tree(vault, vault_files)
        d = self.conf / name
        d.mkdir(parents=True, exist_ok=True)
        (d / "instance.env").write_text("LIVESYNC_MODE=%s\nLIVESYNC_VAULT=%s\nLIVESYNC_DB=%s\nLIVESYNC_INTERVAL=300\n"
                                        % (mode, vault, name))
        s = d / "settings.json"
        s.write_text(json.dumps({"couchDB_PASSWORD": password, "passphrase": passphrase, "couchDB_USER": "TEST-user"}))
        s.chmod(0o600)
        return vault

    def key(self, name, mode=0o600, under=None):
        base = Path(under) if under else self.home / ".ssh"
        base.mkdir(parents=True, exist_ok=True)
        k = base / ("vault-backup-%s_ed25519" % name)
        k.write_text("TEST-not-a-real-key\n")
        k.chmod(mode)
        return k

    def run(self, *args, **extra):
        return subprocess.run([str(SCRIPT)] + list(args), env=self.env(**extra), capture_output=True,
                              text=True, cwd=str(self.tmp))

    def init(self, name, origin, *more):
        return self.run("init", "--instance", name, "--remote", str(origin), *more)

    def alerts(self):
        out = []
        for line in self.alertlog.read_text().splitlines():
            out.append([a for a in line.split("\x1f") if a != ""])
        return out

    def gitcalls(self):
        return self.gitlog.read_text().splitlines()

    def head(self, bare, rev="main"):
        return self.git("rev-parse", rev, cwd=bare).stdout.strip()

    def show(self, bare, path, rev="main"):
        r = self.git("show", "%s:%s" % (rev, path), cwd=bare, check=False)
        return r.stdout if r.returncode == 0 else None

    def tracked(self, bare, rev="main"):
        return set(self.git("ls-tree", "-r", "--name-only", rev, cwd=bare).stdout.splitlines())

    def fingerprint(self, vault):
        out = {}
        for p in sorted(Path(vault).rglob("*")):
            rel = p.relative_to(vault)
            if rel.parts and rel.parts[0] == ".git":
                continue
            if p.is_file():
                out[str(rel)] = (hashlib.sha256(p.read_bytes()).hexdigest(), p.stat().st_mtime_ns)
            else:
                out[str(rel)] = ("dir", 0)
        return out

    def all_output(self, *results):
        chunks = []
        for r in results:
            chunks += [r.stdout, r.stderr]
        for f in self.logs.glob("*"):
            if f.name != "git.log":
                chunks.append(f.read_text())
        for f in self.state.glob("backup-*.log") if self.state.exists() else []:
            chunks.append(f.read_text())
        return "\n".join(chunks)


class T(unittest.TestCase):
    def setUp(self):
        self.b = Box()
        self.addCleanup(self.b.cleanup)

    def setup_pair(self, name="noxys", origin_files=None, vault_files=None, key=True):
        origin_files = origin_files if origin_files is not None else {"a.md": "one\n", ".obsidian/app.json": "{}\n"}
        vault_files = vault_files if vault_files is not None else {"a.md": "one\n"}
        o = self.b.origin(name, origin_files)
        v = self.b.instance(name, vault_files)
        if key:
            self.b.key(name)
        r = self.b.init(name, o)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        return o, v

    # --- init -------------------------------------------------------------------
    def test_init_nominal_does_not_touch_vault(self):
        o = self.b.origin("noxys", {"a.md": "one\n", ".obsidian/app.json": "{}\n"})
        v = self.b.instance("noxys", {"a.md": "one changed\n", "b.md": "new\n"})
        self.b.key("noxys")
        before = self.b.fingerprint(v)
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.b.fingerprint(v), before)
        self.assertFalse((v / ".obsidian").exists())
        self.assertIn(".obsidian/app.json", self.b.git("ls-files", cwd=v).stdout.split())
        st = self.b.git("status", "--porcelain", cwd=v).stdout
        self.assertIn(" M a.md", st)
        self.assertIn("?? b.md", st)
        self.assertIn(".livesync/", (v / ".git/info/exclude").read_text())
        env = self.b.conf / "noxys/backup.env"
        self.assertEqual(oct(env.stat().st_mode & 0o777), "0o600")
        txt = env.read_text()
        self.assertIn("BACKUP_BRANCH=main", txt)
        self.assertIn("VAULT_BACKUP_SSH_KEY=", txt)

    def test_init_refusals_other_origin_non_daemon(self):
        o = self.b.origin("noxys", {"a.md": "one\n"})
        other = self.b.origin("other", {"a.md": "one\n"})
        v = self.b.instance("noxys", {"a.md": "one\n"})
        self.b.git("init", "-q", cwd=v)
        self.b.git("remote", "add", "origin", str(other), cwd=v)
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 4)
        self.assertFalse((self.b.conf / "noxys/backup.env").exists())
        self.assertEqual(self.b.git("remote", "get-url", "origin", cwd=v).stdout.strip(), str(other))
        self.b.instance("cli", {"a.md": "x\n"}, mode="cli")
        r = self.b.init("cli", o)
        self.assertEqual(r.returncode, 4)
        self.assertFalse((self.b.conf / "cli/backup.env").exists())
        self.assertFalse((self.b.tmp / "vaults/cli/.git").exists())

    def test_init_refuses_credentials_in_url(self):
        o = self.b.origin("noxys", {"a.md": "one\n"})
        v = self.b.instance("noxys", {"a.md": "one\n"})
        for url in ("https://u:TEST-p@h/r.git", "https://TEST-tok@h/r.git"):
            r = self.b.run("init", "--instance", "noxys", "--remote", url)
            self.assertEqual(r.returncode, 4, url)
            self.assertNotIn("TEST-", r.stdout + r.stderr)
            self.assertNotIn("h/r.git", r.stdout + r.stderr)
            self.assertFalse((v / ".git").exists())
            self.assertFalse((self.b.conf / "noxys/backup.env").exists())
        # accepted formats get past validation (fetch then fails locally: exit 1, not 4)
        self.b.key("noxys")
        for url in ("git@h:r.git", "https://h/r.git"):
            r = self.b.run("init", "--instance", "noxys", "--remote", url)
            self.assertEqual(r.returncode, 1, (url, r.stderr))
            self.assertFalse((v / ".git").exists(), "failed init must clean up the .git it created")
            self.assertFalse((self.b.conf / "noxys/backup.env").exists())
        del o

    def test_ssh_key_checks_and_use(self):
        o = self.b.origin("noxys", {"a.md": "one\n"})
        v = self.b.instance("noxys", {"a.md": "one\n"})
        k = self.b.key("noxys", mode=0o644)
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 4)
        k.chmod(0o600)
        under = self.b.key("noxys", under=v / "keys")
        r = self.b.init("noxys", o, "--ssh-key", str(under))
        self.assertEqual(r.returncode, 4)
        self.assertFalse((self.b.conf / "noxys/backup.env").exists())
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("VAULT_BACKUP_SSH_KEY=%s" % k, (self.b.conf / "noxys/backup.env").read_text())
        (v / "a.md").write_text("two\n")
        self.b.gitlog.write_text("")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        calls = [c for c in self.b.gitcalls() if " fetch " in c or " push " in c]
        self.assertTrue(any(" push " in c for c in calls))
        for c in calls:
            self.assertIn("ssh -i %s" % k, c)
            self.assertIn("IdentitiesOnly=yes", c)
            self.assertIn("ControlMaster=no", c)
            self.assertIn("ControlPath=none", c)

    # --- run: happy path, hidden entries, policy -------------------------------
    def test_run_nominal_and_idempotent(self):
        o, v = self.setup_pair(vault_files={"a.md": "one\n", "n/b.md": "bee\n"})
        (v / "a.md").write_text("two\n")
        before = self.b.fingerprint(v)
        base = self.b.head(o)
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.b.fingerprint(v), before, "run must never write into the vault")
        self.assertNotEqual(self.b.head(o), base)
        msg = self.b.git("log", "-1", "--format=%s", cwd=o).stdout.strip()
        self.assertRegex(msg, r"^vault: backup \S+ \d{4}-\d\d-\d\dT\d\d:\d\dZ$")
        self.assertEqual(self.b.show(o, "a.md"), "two\n")
        self.assertEqual(self.b.show(o, "n/b.md"), "bee\n")
        head = self.b.head(o)
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.b.head(o), head, "second run must not commit")
        self.assertEqual(self.b.fingerprint(v), before)
        self.assertEqual(self.b.alerts(), [])

    def test_hidden_entries_stay_tracked_never_deleted_never_added(self):
        o, v = self.setup_pair()
        (v / ".trash").mkdir()
        (v / ".trash/x.md").write_text("trashed\n")
        (v / "c.md").write_text("c\n")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        files = self.b.tracked(o)
        self.assertIn(".obsidian/app.json", files)
        self.assertIn("c.md", files)
        self.assertNotIn(".trash/x.md", files)
        self.assertFalse((v / ".obsidian").exists(), "tracked hidden entry must not be restored on disk")

    def test_policy_untracks_secret_bearing_obsidian_files(self):
        origin_files = {
            "a.md": "one\n", ".gitignore": "custom-line\n*.tmp",
            ".obsidian/app.json": "{}\n",
            ".obsidian/plugins/obsidian-livesync/data.json": '{"x": 1}\n',
            ".obsidian/workspace.json": "{}\n",
        }
        o, v = self.setup_pair(origin_files=origin_files)
        before = self.b.fingerprint(v)
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        files = self.b.tracked(o)
        self.assertNotIn(".obsidian/plugins/obsidian-livesync/data.json", files)
        self.assertNotIn(".obsidian/workspace.json", files)
        self.assertIn(".obsidian/app.json", files)
        gi = self.b.show(o, ".gitignore").splitlines()
        for want in ("custom-line", "*.tmp", ".obsidian/plugins/*/data.json", ".obsidian/workspace*.json",
                     ".livesync/", "*-livesync-v2*/"):
            self.assertIn(want, gi)
        self.assertEqual(self.b.fingerprint(v), before)
        head = self.b.head(o)
        self.assertEqual(self.b.run("run", "--instance", "noxys").returncode, 0)
        self.assertEqual(self.b.head(o), head)

    # --- canary -----------------------------------------------------------------
    def test_init_canary_blocks_secret_outside_policy(self):
        o = self.b.origin("noxys", {"notes/x.md": "my phrase %s\n" % PHRASE, "a.md": "one\n"})
        v = self.b.instance("noxys", {"a.md": "one\n"})
        self.b.key("noxys")
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 4)
        self.assertFalse((self.b.conf / "noxys/backup.env").exists())
        self.assertIn("notes/x.md", r.stdout + r.stderr)
        self.assertRegex((r.stdout + r.stderr).lower(), r"change|rotate")
        self.assertNotIn(PHRASE, self.b.all_output(r))
        self.assertTrue(any("notes/x.md" in " ".join(a) for a in self.b.alerts()))
        for a in self.b.alerts():
            self.assertNotIn(PHRASE, " ".join(a))
            self.assertEqual(a[:2], ["--category", "livesync"])
        self.assertFalse((v / ".git").exists())

    def test_init_canary_only_inside_policy_warns(self):
        o = self.b.origin("noxys", {".obsidian/plugins/obsidian-livesync/data.json": '{"p": "%s"}\n' % PHRASE,
                                    "a.md": "one\n"})
        self.b.instance("noxys", {"a.md": "one\n"})
        self.b.key("noxys")
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout + r.stderr
        self.assertIn(".obsidian/plugins/obsidian-livesync/data.json", out)
        self.assertRegex(out.lower(), r"history|purge")
        self.assertNotIn(PHRASE, self.b.all_output(r))
        self.assertTrue((self.b.conf / "noxys/backup.env").exists())

    def test_run_canary_blocks_and_livesync_paths_never_indexed(self):
        o, v = self.setup_pair()
        base = self.b.head(o)
        (v / "notes").mkdir()
        (v / "notes/leak.md").write_text("pw %s\n" % PASS)
        (v / ".livesync").mkdir()
        (v / ".livesync/state.json").write_text("{}\n")
        (v / "x-livesync-v2").mkdir()
        (v / "x-livesync-v2/y.md").write_text("db\n")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 4)
        self.assertEqual(self.b.head(o), base)
        self.assertIn("notes/leak.md", r.stdout + r.stderr)
        self.assertTrue(self.b.alerts())
        out = self.b.all_output(r)
        self.assertNotIn(PASS, out)
        for a in self.b.alerts():
            self.assertNotIn(PASS, " ".join(a))
        idx = self.b.git("ls-files", cwd=v).stdout
        self.assertNotIn("leak.md", idx, "index must be reset to origin after a guard failure")
        # secret removed: next run commits notes but never the LiveSync internals
        (v / "notes/leak.md").unlink()
        (v / "notes/ok.md").write_text("fine\n")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        files = self.b.tracked(o)
        self.assertIn("notes/ok.md", files)
        self.assertFalse([f for f in files if ".livesync/" in f or "-livesync-v2" in f])

    def test_safety_net_blocks_livesync_path_when_policy_is_missing(self):
        o, v = self.setup_pair()
        base = self.b.head(o)
        (self.b.share / "vault-gitignore").unlink()
        (v / ".git/info/exclude").write_text("")
        (v / "x-livesync-v2").mkdir()
        (v / "x-livesync-v2/y.md").write_text("db\n")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 4)
        self.assertEqual(self.b.head(o), base)
        self.assertTrue(self.b.alerts())

    # --- foreign commits, refused push, no force --------------------------------
    def test_foreign_commit_alerted_kept_in_history_and_vault_wins(self):
        o, v = self.setup_pair(origin_files={"a.md": "x\n"}, vault_files={"a.md": "y\n"})
        clone = self.b.tmp / "bot"
        self.b.git("clone", "-q", str(o), str(clone))
        (clone / "a.md").write_text("z\n")
        env = self.b.genv()
        env.update({"GIT_AUTHOR_NAME": "cursor[bot]", "GIT_AUTHOR_EMAIL": "bot@example.invalid"})
        self.b.git("commit", "-q", "-am", "bot edit", cwd=clone, env=env)
        self.b.git("push", "-q", "origin", "HEAD:main", cwd=clone)
        foreign = self.b.head(o)
        self.b.gitlog.write_text("")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        alerts = self.b.alerts()
        self.assertEqual(len(alerts), 1)
        text = " ".join(alerts[0])
        self.assertIn(foreign[:7], text)
        self.assertIn("cursor[bot]", text)
        self.assertNotIn("bot edit", text)
        self.assertEqual(self.b.show(o, "a.md"), "y\n")
        revs = self.b.git("rev-list", "main", cwd=o).stdout.split()
        self.assertIn(foreign, revs)
        for call in self.b.gitcalls():
            words = call.split(" ||| ")[0].split()
            for bad in ("pull", "rebase", "merge", "checkout"):
                self.assertNotIn(bad, words)

    def test_push_refused_exits_1_without_forcing_then_next_run_pushes(self):
        files = dict(("n%02d.md" % i, "n\n") for i in range(14))
        files["a.md"] = "one\n"
        o, v = self.setup_pair(origin_files=files, vault_files=files)
        (v / "a.md").write_text("mine\n")
        race = self.b.tmp / "race.sh"
        race.write_text(
            "#!/bin/bash\nset -e\nexport GIT_AUTHOR_NAME=racer GIT_AUTHOR_EMAIL=r@example.invalid GIT_COMMITTER_NAME=racer GIT_COMMITTER_EMAIL=r@example.invalid\nc=%s/racer\nrm -rf $c\n%s clone -q %s $c\ncd $c\n"
            "echo racer > r.md\n%s add r.md\n%s commit -q -m racer\n%s push -q origin HEAD:main\n"
            % (self.b.tmp, REAL_GIT, o, REAL_GIT, REAL_GIT, REAL_GIT))
        env_extra = {"VBT_RACE": str(race), "GIT_AUTHOR_NAME": "racer", "GIT_AUTHOR_EMAIL": "r@example.invalid",
                     "GIT_COMMITTER_NAME": "racer", "GIT_COMMITTER_EMAIL": "r@example.invalid"}
        # the race hook runs with its own identity; the script sets its own explicitly
        r = self.b.run("run", "--instance", "noxys", **env_extra)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertTrue(self.b.alerts())
        self.assertEqual(self.b.show(o, "a.md"), "one\n")
        self.assertIn("r.md", self.b.tracked(o))
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.b.show(o, "a.md"), "mine\n")
        self.assertNotIn("r.md", self.b.tracked(o), "the vault is the source of truth (1 of 16 files)")
        self.assertIn("racer", self.b.git("log", "--format=%an", cwd=o).stdout)

    def test_script_text_has_no_force_and_no_history_rewriting(self):
        text = SCRIPT.read_text()
        self.assertIsNone(re.search(r"push[^|;]*(--force|--force-with-lease| -f( |$)|\+HEAD|\+refs)", text, re.M))
        for needle in ("--force", "--force-with-lease", "+HEAD", "+refs"):
            self.assertNotIn(needle, text)
        code = "\n".join(ln for ln in text.splitlines() if not ln.lstrip().startswith("#"))
        self.assertIsNone(re.search(r"git[^|;]* (pull|rebase|merge|checkout|filter-repo|filter-branch)( |$)", code, re.M))
        self.assertIn('WORK_ONLY_DIRS="Varonis"', text)

    # --- gating -----------------------------------------------------------------
    def test_run_without_backup_env_refuses_without_network_git(self):
        self.b.instance("jsoyer", {"a.md": "one\n"})
        r = self.b.run("run", "--instance", "jsoyer")
        self.assertEqual(r.returncode, 4)
        calls = " ".join(self.b.gitcalls())
        for net in (" fetch ", " push ", "ls-remote", " clone "):
            self.assertNotIn(net, calls + " ")

    def test_varonis_guard_vault_and_origin(self):
        o = self.b.origin("noxys", {"a.md": "one\n"})
        v = self.b.instance("noxys", {"a.md": "one\n", "Varonis/a.md": "work\n"})
        self.b.key("noxys")
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 4)
        self.assertFalse((self.b.conf / "noxys/backup.env").exists())
        self.assertIn("Varonis", r.stdout + r.stderr)
        shutil.rmtree(v / "Varonis")
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 0, r.stderr)
        base = self.b.head(o)
        (v / "Varonis").mkdir()
        (v / "Varonis/a.md").write_text("work\n")
        (v / "new.md").write_text("n\n")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 4)
        self.assertEqual(self.b.head(o), base)
        shutil.rmtree(v / "Varonis")
        # Varonis only on origin
        o2 = self.b.origin("jsoyer", {"a.md": "one\n", "Varonis/w.md": "work\n"})
        v2 = self.b.instance("jsoyer", {"a.md": "one\n"})
        self.b.key("jsoyer")
        r = self.b.init("jsoyer", o2)
        self.assertEqual(r.returncode, 4)
        self.assertFalse((v2 / ".git").exists())
        self.assertFalse((self.b.conf / "jsoyer/backup.env").exists())
        # Varonis appearing on origin after init blocks run, nothing pushed
        o3 = self.b.origin("third", {"a.md": "one\n"})
        v3 = self.b.instance("third", {"a.md": "one\n"})
        self.b.key("third")
        self.assertEqual(self.b.init("third", o3).returncode, 0)
        clone = self.b.tmp / "c3"
        self.b.git("clone", "-q", str(o3), str(clone))
        (clone / "Varonis").mkdir()
        (clone / "Varonis/w.md").write_text("w\n")
        self.b.git("add", "-A", cwd=clone)
        self.b.git("commit", "-q", "-m", "w", cwd=clone)
        self.b.git("push", "-q", "origin", "HEAD:main", cwd=clone)
        base3 = self.b.head(o3)
        (v3 / "n.md").write_text("n\n")
        r = self.b.run("run", "--instance", "third")
        self.assertEqual(r.returncode, 4)
        self.assertEqual(self.b.head(o3), base3)
        self.assertIn("work-only", " ".join(self.b.alerts()[-1]))

    def test_opt_out_markers_make_run_silent(self):
        o, v = self.setup_pair()
        (v / "new.md").write_text("n\n")
        base = self.b.head(o)
        self.b.state.mkdir(parents=True, exist_ok=True)
        (self.b.state / "opt-out").write_text("")
        self.b.gitlog.write_text("")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual((r.returncode, r.stdout.strip(), r.stderr.strip()), (0, "", ""))
        self.assertEqual(self.b.gitcalls(), [])
        (self.b.state / "opt-out").unlink()
        (self.b.state / "opt-out.d").mkdir()
        (self.b.state / "opt-out.d/noxys").write_text("")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, ""))
        self.assertEqual(self.b.head(o), base)

    def test_build_in_progress_defers_silently(self):
        o, v = self.setup_pair()
        (v / "new.md").write_text("n\n")
        base = self.b.head(o)
        lock = self.b.state / "update.lock"
        lock.mkdir(parents=True, exist_ok=True)
        (lock / "pid").write_text(str(os.getpid()) + "\n")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(self.b.head(o), base)
        self.assertEqual(self.b.alerts(), [])
        self.assertRegex((r.stdout + r.stderr).lower(), r"build")
        (lock / "pid").write_text("999999999\n")  # dead pid: not a running build
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.b.head(o), base)

    def test_concurrent_run_exits_0(self):
        o, v = self.setup_pair()
        (v / "new.md").write_text("n\n")
        base = self.b.head(o)
        lockfile = self.b.state / "backup-noxys.lock"
        self.b.state.mkdir(parents=True, exist_ok=True)
        with open(str(lockfile), "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0)
        self.assertRegex((r.stdout + r.stderr).lower(), r"already running")
        self.assertEqual(self.b.head(o), base)

    # --- mass deletion ----------------------------------------------------------
    def _mass(self, origin_files, vault_files, expect):
        o, v = self.setup_pair(origin_files=origin_files, vault_files=vault_files)
        base = self.b.head(o)
        r = self.b.run("run", "--instance", "noxys")
        if expect == "block":
            self.assertEqual(r.returncode, 4, r.stderr)
            self.assertEqual(self.b.head(o), base)
            self.assertTrue(self.b.alerts())
            self.assertEqual(self.b.git("diff", "--cached", "--name-only", cwd=v).stdout.strip(), "",
                             "index must be reset to origin")
            self.assertNotRegex(" ".join(" ".join(a) for a in self.b.alerts()), r"n\d\d\.md|f\d+\.md")
        else:
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertNotEqual(self.b.head(o), base)

    def test_mass_deletion_a_more_than_20_files(self):
        origin = dict(("d%d/f%d.md" % (d, i), "%d-%d\n" % (d, i)) for d in range(10) for i in range(30))
        vault = dict(origin)
        gone = [("d%d/f%d.md" % (d, i)) for d in range(8) for i in range(3)] + ["d8/f0.md"]
        for g in gone:
            del vault[g]
        self.assertEqual(len(gone), 25)
        self._mass(origin, vault, "block")

    def test_mass_deletion_b_more_than_10_percent(self):
        origin = dict(("d%d/f%d.md" % (d, i), "%d-%d\n" % (d, i)) for d in range(4) for i in range(5))
        vault = dict(origin)
        for g in ("d0/f0.md", "d1/f0.md", "d2/f0.md"):  # 3 of 20 = 15 %, every dir keeps files, < 20
            del vault[g]
        self._mass(origin, vault, "block")

    def test_mass_deletion_c_whole_top_level_dir_even_if_tiny(self):
        origin = dict(("keep/f%d.md" % i, "k%d\n" % i) for i in range(60))
        origin.update({"Archives/n01.md": "a\n", "Archives/n02.md": "b\n"})
        vault = dict((k, v) for k, v in origin.items() if not k.startswith("Archives/"))
        self._mass(origin, vault, "block")

    def test_mass_deletion_c_whole_big_dir_25(self):
        origin = dict(("keep/f%d.md" % i, "k%d\n" % i) for i in range(300))
        origin.update(dict(("Archives/n%02d.md" % i, "a%d\n" % i) for i in range(25)))
        vault = dict((k, v) for k, v in origin.items() if not k.startswith("Archives/"))
        self._mass(origin, vault, "block")

    # --- mass deletion: pause, then auto-accept after 24 h ------------------------
    T0 = 1_800_000_000

    def _paused_pair(self):
        origin = dict(("d%d/f%d.md" % (d, i), "%d-%d\n" % (d, i)) for d in range(10) for i in range(30))
        vault = dict(origin)
        self.gone = ["d%d/f%d.md" % (d, i) for d in range(8) for i in range(3)] + ["d8/f0.md"]
        for g in self.gone:
            del vault[g]
        o, v = self.setup_pair(origin_files=origin, vault_files=vault)
        self.origin_files = origin
        return o, v

    def _run_at(self, offset):
        return self.b.run("run", "--instance", "noxys", VAULT_BACKUP_TESTING="1",
                          VAULT_BACKUP_NOW=str(self.T0 + offset))

    def _alert_texts(self):
        return [" ".join(a) for a in self.b.alerts()]

    def test_mass_deletion_first_detection_pauses_with_marker_and_one_alert(self):
        o, v = self._paused_pair()
        base = self.b.head(o)
        r = self._run_at(0)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.b.head(o), base)
        self.assertEqual(len(self.b.alerts()), 1)
        text = self._alert_texts()[0]
        self.assertIn("Backup paused", text)
        self.assertIn("24 h", text)
        self.assertIn(str(self.b.conf / "noxys" / "allow-deletions"), text)
        self.assertEqual(len(list(self.b.state.glob("*noxys*pending*"))), 1)
        self.assertNotRegex(text, r"f\d+\.md")

    def test_mass_deletion_same_set_within_24h_stays_paused_without_new_alert(self):
        o, v = self._paused_pair()
        self._run_at(0)
        base = self.b.head(o)
        for off in range(3600, 24 * 3600, 3600):
            r = self._run_at(off)
            self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.b.head(o), base)
        self.assertEqual(len(self.b.alerts()), 1)

    def test_mass_deletion_same_set_after_24h_is_accepted_and_pushed(self):
        o, v = self._paused_pair()
        for h in range(0, 24):
            self._run_at(h * 3600)
        base = self.b.head(o)
        r = self._run_at(24 * 3600)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.b.head(o), base)
        files = self.b.tracked(o)
        for g in self.gone:
            self.assertNotIn(g, files)
        texts = self._alert_texts()
        self.assertEqual(len(texts), 2)
        self.assertIn("accepted", texts[1])
        self.assertEqual(list(self.b.state.glob("*noxys*pending*")), [])

    def test_mass_deletion_files_restored_clears_marker_and_runs_normally(self):
        o, v = self._paused_pair()
        self._run_at(0)
        self.b.write_tree(v, dict((g, self.origin_files[g]) for g in self.gone))
        r = self._run_at(3600)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(list(self.b.state.glob("*noxys*pending*")), [])
        self.assertEqual(len(self.b.alerts()), 1)

    def test_mass_deletion_different_set_resets_timer_and_alerts_again(self):
        o, v = self._paused_pair()
        self._run_at(0)
        (v / "d9" / "f0.md").unlink()  # one more deletion: a different set
        base = self.b.head(o)
        r = self._run_at(3600)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.b.head(o), base)
        self.assertEqual(len(self.b.alerts()), 2)
        self.assertIn("Backup paused", self._alert_texts()[1])
        for h in range(2, 25):  # only 23 h since the reset
            r = self._run_at(h * 3600)
            self.assertEqual(r.returncode, 4, (h, r.stderr))
        self.assertEqual(len(self.b.alerts()), 2)
        r = self._run_at(25 * 3600)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("d9/f0.md", self.b.tracked(o))

    def _allow(self):
        allow = self.b.conf / "noxys" / "allow-deletions"
        allow.write_text("")
        return allow

    def test_mass_deletion_allow_file_accepts_now_alerts_and_is_consumed(self):
        o, v = self._paused_pair()
        self._run_at(0)  # pause: marker bound to this deleted set
        allow = self._allow()
        base = self.b.head(o)
        r = self._run_at(60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotEqual(self.b.head(o), base)
        self.assertFalse(allow.exists())
        self.assertEqual(len(self.b.alerts()), 2)
        self.assertIn("accepted", self._alert_texts()[1])
        self.assertEqual(list(self.b.state.glob("*noxys*pending*")), [])

    def test_mass_deletion_allow_file_without_pending_is_not_accepted_and_removed(self):
        o, v = self._paused_pair()
        allow = self._allow()
        base = self.b.head(o)
        r = self._run_at(0)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.b.head(o), base)
        self.assertFalse(allow.exists())
        self.assertIn("Backup paused", self._alert_texts()[0])

    def test_mass_deletion_allow_file_with_mismatched_hash_is_not_accepted(self):
        o, v = self._paused_pair()
        self._run_at(0)
        (v / "d9" / "f0.md").unlink()  # the set changed after the pause
        allow = self._allow()
        base = self.b.head(o)
        r = self._run_at(60)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.b.head(o), base)
        self.assertFalse(allow.exists())

    def test_mass_deletion_stale_allow_file_removed_when_no_mass_deletion(self):
        o, v = self._paused_pair()
        self._run_at(0)
        self.b.write_tree(v, dict((g, self.origin_files[g]) for g in self.gone))
        allow = self._allow()
        r = self._run_at(60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(allow.exists())

    def test_mass_deletion_allow_file_consumed_even_if_push_fails(self):
        o, v = self._paused_pair()
        self._run_at(0)
        allow = self._allow()
        hook = Path(o) / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        r = self._run_at(60)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertFalse(allow.exists())
        hook.unlink()
        r = self._run_at(120)  # the authorization is gone: paused again, not accepted
        self.assertEqual(r.returncode, 4, r.stderr)

    def test_mass_deletion_stale_marker_does_not_auto_accept(self):
        o, v = self._paused_pair()
        self._run_at(0)
        base = self.b.head(o)
        # the guard was not observed for a long time: last_seen is stale, the timer restarts
        r = self._run_at(30 * 3600)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.b.head(o), base)
        self.assertEqual(len(self.b.alerts()), 2)
        r = self._run_at(30 * 3600 + 3600)
        self.assertEqual(r.returncode, 4, r.stderr)

    def test_mass_deletion_continuous_observation_accepts_after_24h(self):
        o, v = self._paused_pair()
        for h in range(0, 25):
            r = self._run_at(h * 3600)
            self.assertEqual(r.returncode, 4 if h < 24 else 0, (h, r.stderr))
        self.assertEqual(len(self.b.alerts()), 2)

    def test_mass_deletion_early_guard_exit_clears_the_marker(self):
        o, v = self._paused_pair()
        self._run_at(0)
        self.assertEqual(len(list(self.b.state.glob("*noxys*pending*"))), 1)
        (v / "Varonis").mkdir()
        (v / "Varonis" / "x.md").write_text("w\n")
        r = self._run_at(3600)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(list(self.b.state.glob("*noxys*pending*")), [])

    def test_mass_deletion_clock_override_ignored_without_testing_flag(self):
        o, v = self._paused_pair()
        r = self.b.run("run", "--instance", "noxys", VAULT_BACKUP_NOW="1000")
        self.assertEqual(r.returncode, 4, r.stderr)
        marker = list(self.b.state.glob("*noxys*pending*"))[0]
        self.assertNotIn("1000\n", marker.read_text().split("\n")[0] + "\n")

    def test_mass_deletion_dry_run_never_writes_marker_or_alert(self):
        o, v = self._paused_pair()
        r = self.b.run("run", "--instance", "noxys", "--dry-run", VAULT_BACKUP_TESTING="1",
                       VAULT_BACKUP_NOW=str(self.T0))
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.b.alerts(), [])
        self.assertEqual(list(self.b.state.glob("*noxys*pending*")), [])

    def test_small_deletions_commit_normally(self):
        origin = dict(("d%d/f%d.md" % (d, i), "%d-%d\n" % (d, i)) for d in range(10) for i in range(10))
        vault = dict(origin)
        for g in ("d0/f0.md", "d3/f1.md", "d7/f2.md"):
            del vault[g]
        o, v = self.setup_pair(origin_files=origin, vault_files=vault)
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        files = self.b.tracked(o)
        self.assertNotIn("d0/f0.md", files)
        self.assertEqual(len(files), 97 + 1)  # + .gitignore completed by the policy

    # --- readonly clone, timers, multi-vault ------------------------------------
    def test_readonly_clone_disables_push_and_is_idempotent(self):
        o = self.b.origin("noxys", {"a.md": "one\n"})
        c = self.b.tmp / "laptop"
        self.b.git("clone", "-q", str(o), str(c))
        for _ in range(2):
            r = self.b.run("--readonly-clone", str(c))
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("DISABLED", r.stdout)
        self.assertEqual(self.b.git("remote", "get-url", "--push", "origin", cwd=c).stdout.strip(), "DISABLED")
        (c / "a.md").write_text("two\n")
        self.b.git("commit", "-q", "-am", "x", cwd=c)
        self.assertNotEqual(self.b.git("push", "origin", "HEAD:main", cwd=c, check=False).returncode, 0)
        self.assertEqual(self.b.git("remote", "get-url", "origin", cwd=c).stdout.strip(), str(o))

    def test_install_and_uninstall_timer(self):
        for n in ("noxys", "jsoyer"):
            self.b.instance(n, {"a.md": "x\n"})
            (self.b.conf / n / "backup.env").write_text("BACKUP_REMOTE=x\nBACKUP_BRANCH=main\n")
        ud = self.b.home / ".config/systemd/user"
        r = self.b.run("--install-timer", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.b.run("--install-timer", "--instance", "jsoyer").returncode, 0)
        svc = (ud / "vault-git-backup@.service").read_text()
        self.assertIn("ExecStart=%h/.local/bin/vault-git-backup run --instance %i", svc)
        self.assertTrue((ud / "vault-git-backup@.timer").exists())
        self.assertFalse(list(ud.glob("*.d")))
        log = self.b.syslog.read_text()
        self.assertIn("--user enable --now vault-git-backup@noxys.timer", log)
        self.assertIn("--user enable --now vault-git-backup@jsoyer.timer", log)
        self.b.syslog.write_text("")
        self.assertEqual(self.b.run("--uninstall-timer", "--instance", "noxys").returncode, 0)
        log = self.b.syslog.read_text()
        self.assertIn("disable --now vault-git-backup@noxys.timer", log)
        self.assertNotIn("jsoyer", log)
        self.assertTrue((ud / "vault-git-backup@.service").exists(), "templates stay while jsoyer is active")
        self.assertEqual(self.b.run("--uninstall-timer", "--instance", "jsoyer").returncode, 0)
        self.assertFalse((ud / "vault-git-backup@.service").exists())
        self.assertFalse((ud / "vault-git-backup@.timer").exists())

    def test_unit_templates_content(self):
        svc = (SHARE_SRC / "vault-git-backup@.service").read_text()
        tim = (SHARE_SRC / "vault-git-backup@.timer").read_text()
        self.assertIn("Type=oneshot", svc)
        self.assertIn("ExecStart=%h/.local/bin/vault-git-backup run --instance %i", svc)
        for k in ("OnCalendar=hourly", "RandomizedDelaySec=5m", "Persistent=true", "WantedBy=timers.target"):
            self.assertIn(k, tim)
        pol = (SHARE_SRC / "vault-gitignore").read_text().splitlines()
        for p in (".obsidian/plugins/*/data.json", ".obsidian/workspace*.json", ".livesync/", "*-livesync-v2*/"):
            self.assertIn(p, pol)

    def test_two_vaults_are_independent(self):
        oa = self.b.origin("noxys", {"a.md": "one\n"})
        ob = self.b.origin("jsoyer", {"a.md": "one\n"})
        va = self.b.instance("noxys", {"a.md": "A\n"})
        vb = self.b.instance("jsoyer", {"a.md": "B\n"})
        ka, kb = self.b.key("noxys"), self.b.key("jsoyer")
        self.assertEqual(self.b.init("noxys", oa).returncode, 0)
        self.assertEqual(self.b.init("jsoyer", ob).returncode, 0)
        self.assertIn(str(ka), (self.b.conf / "noxys/backup.env").read_text())
        self.assertIn(str(kb), (self.b.conf / "jsoyer/backup.env").read_text())
        self.assertNotIn(str(kb), (self.b.conf / "noxys/backup.env").read_text())
        base_b = self.b.head(ob)
        # init now takes backup-<instance>.lock: the noxys run must leave jsoyer's untouched.
        lock_b = self.b.state / "backup-jsoyer.lock"
        stat_b = (lock_b.stat().st_mtime_ns, lock_b.stat().st_ino) if lock_b.exists() else None
        self.b.gitlog.write_text("")
        r = self.b.run("run", "--instance", "noxys")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.b.show(oa, "a.md"), "A\n")
        self.assertEqual(self.b.head(ob), base_b)
        self.assertNotIn(str(vb), self.b.gitlog.read_text())
        self.assertNotIn(str(kb), self.b.gitlog.read_text())
        self.assertEqual(
            (lock_b.stat().st_mtime_ns, lock_b.stat().st_ino) if lock_b.exists() else None, stat_b)
        self.assertTrue((self.b.state / "backup-noxys.lock").exists())
        del va

    # --- static -----------------------------------------------------------------
    def test_no_fleet_host_names(self):
        names = ["pene" + "lope", "loop" + "ing", "dia" + "bolo", "sata" + "nas", "gha-" + "runner",
                 "vps-" + "noxys-ovh", "fedora-" + "pve", "open" + "bot", "orca" + "dev",
                 "noxys" + "devbot", "vmi" + "3622893", "bbh-" + "network"]
        files = [SCRIPT] + sorted(SHARE_SRC.glob("vault-git-backup@.*")) + [SHARE_SRC / "vault-gitignore"]
        for f in files:
            text = f.read_text()
            for n in names:
                self.assertNotIn(n, text, "%s contains %s" % (f.name, n))

    def test_help_syntax_and_bash3_style(self):
        r = self.b.run("--help")
        self.assertEqual(r.returncode, 0)
        self.assertIn("vault-git-backup", r.stdout)
        self.assertIn("--readonly-clone", r.stdout)
        self.assertEqual(self.b.run().returncode, 2)
        self.assertEqual(self.b.run("run", "--bogus").returncode, 2)
        self.assertEqual(subprocess.run(["bash", "-n", str(SCRIPT)]).returncode, 0)
        text = SCRIPT.read_text()
        self.assertTrue(text.startswith("#!/usr/bin/env bash"))
        # Same pattern as the INVARIANTS "Portabilite bash 3.2" Verify grep.
        bash4 = re.compile(
            r"declare -A|mapfile|readarray|[$][{][A-Za-z_]+(,,|\^\^)[}]"
            r"|&>>|[|]&|\[\[ -v|mv -T|sort -V|readlink -f")
        for n, line in enumerate(text.splitlines(), 1):
            self.assertIsNone(bash4.search(line), "line %d: %s" % (n, line))
        self.assertTrue(os.access(str(SCRIPT), os.X_OK))

    def test_no_secret_in_any_output_after_failures(self):
        o, v = self.setup_pair()
        (v / "leak.md").write_text("%s and %s\n" % (PASS, PHRASE))
        r1 = self.b.run("run", "--instance", "noxys")
        r2 = self.b.run("run", "--instance", "noxys", "--dry-run")
        self.assertEqual((r1.returncode, r2.returncode), (4, 4))
        self.assertNotIn(PASS, self.b.all_output(r1, r2))
        self.assertNotIn(PHRASE, self.b.all_output(r1, r2))
        for a in self.b.alerts():
            self.assertEqual(a[:6], ["--category", "livesync", "--title", "vault-git-backup " + os.uname()[1], "--priority", "high"])
            self.assertNotIn(PASS, " ".join(a))
            self.assertNotIn(PHRASE, " ".join(a))
        self.assertTrue((self.b.state / "backup-noxys.log").exists())

    # --- review fix round 1 -----------------------------------------------------
    def test_unknown_argument_value_never_echoed(self):
        o, v = self.setup_pair()
        secret = "https://user:TEST-tok@h/r.git"
        rs = [
            self.b.run("init", "--instance", "noxys", "--remote=" + secret),
            self.b.run("init", "--instance", "noxys", secret),
            self.b.run("run", "--instance", "noxys", "--remote=" + secret),
            self.b.run("run", "TEST-tok"),
            self.b.run("--install-timer", "--instance", "noxys", "--x=TEST-tok"),
            self.b.run("--uninstall-timer", "--instance", "noxys", "TEST-tok"),
        ]
        for r in rs:
            self.assertEqual(r.returncode, 2, r.stderr)
        out = self.b.all_output(*rs)
        self.assertNotIn("TEST-tok", out)
        self.assertNotIn("user:", out)
        self.assertIn("--remote", rs[0].stderr)

    def _fail_closed(self, fail, label):
        o, v = self.setup_pair()
        (v / "a.md").write_text("two\n")
        base = self.b.head(o)
        r = self.b.run("run", "--instance", "noxys", VBT_FAIL=fail)
        self.assertEqual(r.returncode, 4, "%s: %s" % (label, r.stderr))
        self.assertEqual(self.b.head(o), base, label)
        self.assertTrue(self.b.alerts(), label)
        self.assertEqual(self.b.git("diff", "--cached", "--name-only", cwd=v).stdout.strip(), "",
                         "index must be reset to origin")
        self.assertFalse(any(" push " in c for c in self.b.gitcalls()), label)

    def test_canary_diff_failure_fails_closed(self):
        self._fail_closed("--diff-filter=AM", "canary diff")

    def test_mass_deletion_diff_failure_fails_closed(self):
        self._fail_closed("--diff-filter=D", "mass deletion diff")

    def test_mass_deletion_ls_tree_failure_fails_closed(self):
        self._fail_closed("ls-tree -r --name-only -z HEAD", "mass deletion ls-tree")

    def test_cached_quiet_error_is_not_a_change(self):
        o, v = self.setup_pair()
        (v / "a.md").write_text("two\n")
        base = self.b.head(o)
        r = self.b.run("run", "--instance", "noxys", VBT_FAIL="diff --cached --quiet")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertEqual(self.b.head(o), base)
        self.assertTrue(self.b.alerts())
        self.assertFalse(any(" commit " in c for c in self.b.gitcalls()))

    def _fake_failing(self, tool, marker):
        link = self.b.bin / tool
        real = sh_which(tool)
        link.unlink()
        link.write_text('#!/bin/bash\ncase "$*" in *%s*) exit 1 ;; esac\nexec %s "$@"\n' % (marker, real))
        link.chmod(0o755)

    def test_init_fails_when_backup_env_cannot_be_secured(self):
        for tool in ("chmod", "mv"):
            self.setUp()
            self._fake_failing(tool, "backup.env")
            o = self.b.origin("noxys", {"a.md": "one\n"})
            v = self.b.instance("noxys", {"a.md": "one\n"})
            self.b.key("noxys")
            r = self.b.init("noxys", o)
            self.assertEqual(r.returncode, 1, tool + r.stderr)
            self.assertFalse((self.b.conf / "noxys/backup.env").exists(), tool)
            self.assertFalse((v / ".git").exists(), tool)
            self.b.cleanup()

    def test_ssh_url_with_leading_dash_refused(self):
        o = self.b.origin("noxys", {"a.md": "one\n"})
        v = self.b.instance("noxys", {"a.md": "one\n"})
        self.b.key("noxys")
        for url in ("-oProxyCommand=x@h:p", "-oFoo@host:path", "git@-oFoo:path", "ssh://-oFoo@h/p",
                    "ssh://git@-h/p", "ssh://-h/p"):
            r = self.b.run("init", "--instance", "noxys", "--remote", url)
            self.assertEqual(r.returncode, 4, url)
            self.assertIn("refusing the remote", r.stderr)
            self.assertFalse((v / ".git").exists())
        self.assertFalse(any(" fetch " in c for c in self.b.gitcalls()))
        del o

    def test_empty_canary_fails_closed(self):
        o = self.b.origin("noxys", {"a.md": "one\n"})
        v = self.b.instance("noxys", {"a.md": "one\n"}, passphrase="", password="")
        self.b.key("noxys")
        r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertIn("canary", r.stderr)
        self.assertFalse((v / ".git").exists())
        # run with a good init, then the secrets vanish from settings.json
        o2, v2 = self.setup_pair(name="other")
        (self.b.conf / "other/settings.json").write_text(json.dumps({"couchDB_USER": "u"}))
        (v2 / "a.md").write_text("two\n")
        base = self.b.head(o2)
        r = self.b.run("run", "--instance", "other")
        self.assertEqual(r.returncode, 4, r.stderr)
        self.assertEqual(self.b.head(o2), base)
        self.assertTrue(self.b.alerts())

    def test_init_busy_lock_exits_1(self):
        o = self.b.origin("noxys", {"a.md": "one\n"})
        v = self.b.instance("noxys", {"a.md": "one\n"})
        self.b.key("noxys")
        self.b.state.mkdir(parents=True, exist_ok=True)
        with open(str(self.b.state / "backup-noxys.lock"), "w") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            r = self.b.init("noxys", o)
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertRegex(r.stderr.lower(), r"busy")
        self.assertFalse((v / ".git").exists())
        self.assertEqual(self.b.init("noxys", o).returncode, 0)


if __name__ == "__main__":
    unittest.main()
