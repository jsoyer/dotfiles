#!/usr/bin/env python3
"""Exercise the real history recovery with isolated Git repositories."""

import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
HELPER = ROOT / "dot_local/bin/chezmoi_history_recovery.py"
UPDATER = ROOT / "dot_local/bin/executable_chezmoi-autoupdate"


@unittest.skipUnless(shutil.which("git"), "needs Git")
class HistoryRecovery(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="chezmoi-history-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.home = self.root / "home"
        self.state = self.home / ".local/state/chezmoi-autoupdate"
        self.source = self.home / ".local/share/chezmoi"
        self.source.parent.mkdir(parents=True)
        self.remote = self.root / "origin.git"
        self.writer = self.root / "writer"
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1",
                        GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="test@example.invalid",
                        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="test@example.invalid")
        self.git("init", "--bare", "--initial-branch=main", self.remote)
        self.git("clone", self.remote, self.writer)
        self.commit(self.writer, 1, "original")
        self.git("push", "origin", "main", cwd=self.writer)
        self.git("clone", self.remote, self.source)
        self.before = self.head(self.source)

    def git(self, *args, cwd=None):
        return subprocess.check_output(["git", *map(str, args)], cwd=cwd or self.root, env=self.env,
                                       stderr=subprocess.PIPE, text=True, timeout=15).strip()

    def commit(self, repo, epoch, text):
        (repo / ".history-epoch").write_text(f"{epoch}\n")
        (repo / "dot_example").write_text(text)
        self.git("add", ".", cwd=repo)
        self.git("commit", "-m", text, cwd=repo)

    def head(self, repo, ref="HEAD"):
        return self.git("rev-parse", ref, cwd=repo)

    def rewrite(self, epoch=2):
        new = self.root / "rewrite"
        self.git("init", "--initial-branch=main", new)
        self.commit(new, epoch, "new history")
        (new / "run_before_bad.sh").write_text("#!/bin/sh\ntouch SHOULD_NOT_RUN\n")
        self.git("add", ".", cwd=new)
        self.git("commit", "-m", "script fixture", cwd=new)
        self.git("push", "--force", self.remote, "main", cwd=new)
        return self.head(new)

    def helper(self, action="prepare", env=None):
        return subprocess.run([sys.executable, str(HELPER), action, "--source", str(self.source),
                               "--state", str(self.state), "--timeout", "15"],
                              env=env or self.env, capture_output=True, text=True, timeout=25)

    def backup(self, epoch=1):
        return self.source.with_name(f"chezmoi.pre-epoch-{epoch}")

    def test_same_epoch_keeps_normal_fast_forward(self):
        self.commit(self.writer, 1, "linear change")
        self.git("push", "origin", "main", cwd=self.writer)
        result = self.helper()
        self.assertEqual((result.returncode, result.stdout), (0, "fast-forward\n"))
        self.assertEqual(self.head(self.source, "origin/main"), self.before)
        result = self.helper("advance")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.head(self.source), self.head(self.writer))
        self.assertEqual(self.head(self.source, "origin/main"), self.head(self.writer))
        self.assertFalse(self.backup().exists())

    def test_force_push_between_preflight_and_fast_forward_keeps_anchor(self):
        self.assertEqual(self.helper().stdout, "fast-forward\n")
        rewritten = self.rewrite()
        result = self.helper("advance")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.head(self.source, "origin/main"), self.before)
        self.assertEqual(self.head(self.source), self.before)
        result = self.helper()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.head(self.source), rewritten)

    def test_clean_rewrite_swaps_and_retains_backup(self):
        expected = self.rewrite()
        result = self.helper()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("epoch 1 to 2", result.stdout)
        self.assertEqual(self.head(self.source), expected)
        self.assertEqual(self.head(self.backup()), self.before)
        self.assertEqual((self.backup() / "dot_example").read_text(), "original")
        self.assertFalse((self.source / "SHOULD_NOT_RUN").exists())
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.backup().stat().st_mode), 0o700)
        self.assertEqual(self.helper("record").returncode, 0)
        self.assertEqual((self.state / "history-epoch").read_text(), "2\n")

    def test_dirty_source_is_left_unchanged_across_retries(self):
        self.rewrite()
        changed = self.source / "dot_example"
        changed.write_text("local changes")
        for _ in range(2):
            result = self.helper()
            self.assertEqual(result.returncode, 1)
            self.assertIn("dot_example", result.stdout)
            self.assertIn("Next: run chezmoi git -- status --short --branch", result.stdout)
            self.assertEqual(self.head(self.source), self.before)
            self.assertEqual(self.head(self.source, "origin/main"), self.before)
            self.assertEqual(changed.read_text(), "local changes")
            self.assertFalse(self.backup().exists())

    def test_local_commits_are_left_unchanged(self):
        self.rewrite()
        self.commit(self.source, 1, "local commit")
        local = self.head(self.source)
        result = self.helper()
        self.assertEqual(result.returncode, 1)
        self.assertIn("local commits", result.stdout)
        self.assertEqual(self.head(self.source), local)
        self.assertEqual(self.head(self.source, "origin/main"), self.before)
        self.assertFalse(self.backup().exists())

    def test_same_epoch_rewrite_never_swaps(self):
        self.rewrite(epoch=1)
        result = self.helper()
        self.assertEqual(result.returncode, 1)
        self.assertIn("without increasing .history-epoch", result.stdout)
        self.assertEqual(self.head(self.source), self.before)
        self.assertFalse(self.backup().exists())

    def test_only_owned_expired_backups_are_pruned(self):
        self.rewrite()
        result = self.helper()
        self.assertEqual(result.returncode, 0, result.stdout)
        read_only = self.backup() / ".git/objects/read-only-fixture"
        read_only.write_text("test data")
        read_only.chmod(stat.S_IREAD)
        marker = self.backup() / ".git/chezmoi-history-backup"
        old = time.time() - 15 * 24 * 60 * 60
        os.utime(marker, (old, old))
        other = self.backup(3)
        other.mkdir()
        os.utime(other, (old, old))
        result = self.helper("record")
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.backup().exists())
        self.assertTrue(other.is_dir())

    def test_interrupted_swap_restores_checkout_before_retrying(self):
        new = self.rewrite()
        backup = self.backup()
        mode = stat.S_IMODE(self.source.stat().st_mode) & 0o777
        self.state.mkdir(parents=True)
        journal = self.state / "history-recovery.json"
        journal.write_text(json.dumps({"source": str(self.source), "epoch": 1, "mode": mode}))
        (self.source / ".git/chezmoi-history-backup").write_text("1\n")
        self.source.rename(backup)
        stage = self.source.with_name("chezmoi.new")
        stage.mkdir()
        (stage / "unfinished").touch()
        result = self.helper()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.head(self.source), new)
        self.assertEqual(self.head(backup), self.before)
        self.assertFalse(journal.exists())
        self.assertFalse(stage.exists())

    @unittest.skipUnless(os.name == "posix", "uses a shell Git shim")
    def test_clone_failure_preserves_source_refs_and_data(self):
        self.rewrite()
        git = shutil.which("git")
        fake = self.root / "bin"
        fake.mkdir()
        wrapper = fake / "git"
        wrapper.write_text('#!/bin/sh\nfor arg in "$@"; do [ "$arg" != clone ] || exit 99; done\n'
                           f'exec "{git}" "$@"\n')
        wrapper.chmod(0o700)
        env = dict(self.env, PATH=str(fake) + os.pathsep + os.environ["PATH"])
        result = self.helper(env=env)
        self.assertEqual(result.returncode, 1)
        self.assertIn("git clone failed", result.stdout)
        self.assertEqual(self.head(self.source), self.before)
        self.assertEqual(self.head(self.source, "origin/main"), self.before)
        self.assertFalse(self.backup().exists())
        self.assertFalse(self.source.with_name("chezmoi.new").exists())

    @unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("timeout"),
                         "needs Bash and timeout")
    def test_unattended_entrypoint_applies_before_other_chezmoi_commands(self):
        self.rewrite()
        helpers = self.home / ".local/bin"
        helpers.mkdir()
        shutil.copyfile(HELPER, helpers / HELPER.name)
        log = self.root / "commands"
        for name, body in (
            ("chezmoi", 'printf "chezmoi %s\n" "$*" >>"$COMMAND_LOG"'),
            ("agent-alert", 'printf "alert %s\n" "$*" >>"$COMMAND_LOG"'),
        ):
            executable = helpers / name
            executable.write_text("#!/bin/sh\n" + body + "\n")
            executable.chmod(0o700)
        env = dict(self.env, HOME=str(self.home), XDG_STATE_HOME=str(self.state.parent),
                   PATH=f"{helpers}:/usr/bin:/bin", COMMAND_LOG=str(log))
        result = subprocess.run(["bash", str(UPDATER)], env=env, capture_output=True, text=True, timeout=40)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        commands = log.read_text().splitlines()
        self.assertTrue(commands[0].startswith("chezmoi apply "), commands)
        self.assertIn("history recovered", "\n".join(commands))
        self.assertEqual((self.state / "history-epoch").read_text(), "2\n")


if __name__ == "__main__":
    unittest.main()
